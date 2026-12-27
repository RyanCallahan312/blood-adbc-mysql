"""Collect driver-side allocation requests separately from the timing trials."""

import ctypes
import os
import struct
import sys
import tempfile
from contextlib import contextmanager, redirect_stdout


@contextmanager
def trace():
    # Probe builds write a u64 per direct Arrow C malloc to fd 1. Keep Python
    # diagnostics off that descriptor, even in the preflight comparison.
    sys.stdout.flush()
    saved = os.dup(1)
    with tempfile.TemporaryFile() as log, redirect_stdout(sys.stderr):
        try:
            os.dup2(log.fileno(), 1)
            yield log
        finally:
            os.dup2(saved, 1)
            os.close(saved)


class Counters:
    def __init__(self, driver, go, log):
        self.log = log
        self.lib = lib = ctypes.CDLL(driver)
        self.go = go
        if go:
            lib.AdbcBenchStats.restype = None
            lib.AdbcBenchStats.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
        else:
            for fn in (lib.adbc_blood_bench_count, lib.adbc_blood_bench_bytes):
                fn.argtypes = []
                fn.restype = ctypes.c_uint64

    def snapshot(self):
        if self.go:
            values = (ctypes.c_uint64 * 4)()
            self.lib.AdbcBenchStats(values)
            return tuple(values)
        return (
            self.lib.adbc_blood_bench_count(),
            self.lib.adbc_blood_bench_bytes(),
            self.log.tell(),
        )

    def worker(self, read, *args):
        # Blood counts locally on the thread calling into the library. Go
        # already counts its whole runtime, including background goroutines.
        if self.go:
            return read(*args)
        a, b, _ = self.snapshot()
        result = read(*args)
        c, d, _ = self.snapshot()
        if c <= a or d <= b:
            raise RuntimeError("missing driver heap counters on a scan worker")
        return (*result, c - a, d - b)

    def totals(self, before, results=(), prefix=""):
        after = self.snapshot()
        if self.go:
            heap, size, native, amount = [x - y for x, y in zip(after, before, strict=True)]
        else:
            if results:
                heap = sum(r[2] for r in results)
                size = sum(r[3] for r in results)
            else:
                heap = after[0] - before[0]
                size = after[1] - before[1]
            raw = os.pread(self.log.fileno(), after[2] - before[2], before[2])
            if len(raw) != after[2] - before[2]:
                raise RuntimeError("truncated Arrow allocation trace")
            native = len(raw) // 8
            amount = sum(n for (n,) in struct.iter_unpack("=Q", raw))
        if heap <= 0 or size <= 0 or native < 0 or amount < 0 or (not prefix and not native):
            raise RuntimeError("missing allocation data")
        return {
            prefix + "allocations": heap + native,
            prefix + "allocated_bytes": size + amount,
            prefix + "heap_allocations": heap,
            prefix + "heap_bytes": size,
            prefix + "native_allocations": native,
            prefix + "native_bytes": amount,
        }
