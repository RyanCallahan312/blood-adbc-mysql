"""Build disposable allocation probes. Never install these libraries or time them."""

import argparse
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PIN = "daa1ac20d1708b24d892051a032671e3d379fb39"
ARROW = "github.com/apache/arrow-go/v18"
LIB = "libadbc_driver_mysql." + ("dylib" if sys.platform == "darwin" else "so")

# Read the driver's own runtime on each synchronous caller thread, not Python's
# heap. The Arrow C interface's direct mallocs bypass std.perf; record their
# sizes on redirected stdout without allocating another Blood object.
BLOOD = """
@export("adbc_blood_bench_count")
pub fn bench_count() -> u64 { std.perf.heap_allocs() }

@export("adbc_blood_bench_bytes")
pub fn bench_bytes() -> u64 { std.perf.heap_bytes() }
"""
RECORD = """{
    let size: [u64; 1] = [n]
    assert Heap.record(1, size, 8) == 8
    Heap.malloc(std.ffi.CSize.from_u64(n)).raw()
}"""

# Count explicit native storage in the driver, Arrow buffers and C Data
# exports. These calls never show up in runtime.MemStats. Retain cgo's
# two-result calloc form where the Arrow allocator checks errno.
NATIVE = """
package PACKAGE

// #include <stdlib.h>
import "C"

import (
    "sync/atomic"
    "unsafe"
)

var BenchCount, BenchBytes atomic.Uint64

func chargeNative(n C.size_t) {
    BenchCount.Add(1)
    BenchBytes.Add(uint64(n))
}

func countedMalloc(n C.size_t) unsafe.Pointer {
    chargeNative(n)
    return C.malloc(n)
}

func countedCalloc(n, size C.size_t) unsafe.Pointer {
    chargeNative(n*size)
    return C.calloc(n, size)
}

func countedCallocErr(n, size C.size_t) (unsafe.Pointer, error) {
    chargeNative(n*size)
    ptr, err := C.calloc(n, size)
    return ptr, err
}

func countedCString(s string) *C.char {
    chargeNative(C.size_t(len(s)+1))
    return C.CString(s)
}

func countedCBytes(b []byte) unsafe.Pointer {
    chargeNative(C.size_t(len(b)))
    return C.CBytes(b)
}
"""
GO = """
//export AdbcBenchStats
func AdbcBenchStats(out *C.uint64_t) {
    var m runtime.MemStats
    runtime.ReadMemStats(&m)
    counts := unsafe.Slice(out, 4)
    counts[0] = C.uint64_t(m.Mallocs)
    counts[1] = C.uint64_t(m.TotalAlloc)
    counts[2] = C.uint64_t(BenchCount.Load()+cdata.BenchCount.Load()+mallocator.BenchCount.Load())
    counts[3] = C.uint64_t(BenchBytes.Load()+cdata.BenchBytes.Load()+mallocator.BenchBytes.Load())
}
"""


def edit(path, old, new):
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"expected one {old!r} in {path}")
    path.write_text(source.replace(old, new))


def archive(repo, dest):
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    print("Profiling", rev, flush=True)
    with subprocess.Popen(["git", "archive", rev], cwd=repo, stdout=subprocess.PIPE) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
            tar.extractall(dest, filter="data")
        if process.wait():
            raise RuntimeError("git archive failed")
    return rev


def blood_probe(repo, root, out):
    archive(repo, root)
    arrow = root / "pkg/arrow/cabi"
    if not arrow.exists():
        arrow = root / "pkg/arrow_cabi"
        subprocess.run(["blood", "pkg", "fetch"], cwd=root, check=True)
    edit(arrow / "package.blood", '"malloc",', '"write", "malloc",')
    edit(
        arrow / "memory.blood",
        "    fn malloc(",
        '    fn record(fd: i32, @ptr sizes: [u64], n: u64) -> i64 = "write";\n    fn malloc(',
    )
    edit(
        arrow / "memory.blood",
        "{ Heap.malloc(std.ffi.CSize.from_u64(n)).raw() }",
        RECORD,
    )
    with (root / "pkg/adbc/cabi/driver.blood").open("a") as f:
        f.write("\n" + BLOOD)
    subprocess.run(
        ["blood", "build", "adbc.cabi", "--emit", "cdylib", "-o", out],
        cwd=root,
        check=True,
    )


def go_probe(repo, root, out):
    if archive(repo, root) != PIN:
        raise ValueError("expected Driver Foundry MySQL go/v0.9.0")
    module = root / "go"
    subprocess.run(["go", "mod", "download", ARROW], cwd=module, check=True)
    cached = subprocess.check_output(["go", "list", "-m", "-f", "{{.Dir}}", ARROW], cwd=module, text=True)
    arrow = root / "arrow-go"
    shutil.copytree(cached.strip(), arrow, copy_function=shutil.copyfile)
    for directory in [arrow, *arrow.rglob("*")]:
        if directory.is_dir():
            directory.chmod(0o755)
    subprocess.run(["go", "mod", "edit", f"-replace={ARROW}={arrow}"], cwd=module, check=True)
    for folder, package in [
        (module / "pkg", "main"),
        (arrow / "arrow/cdata", "cdata"),
        (arrow / "arrow/memory/mallocator", "mallocator"),
    ]:
        for source in folder.glob("*.go"):
            if source.name.endswith("_test.go"):
                continue
            text = source.read_text()
            for func in ("malloc", "calloc", "CString", "CBytes"):
                text = text.replace(f"C.{func}(", f"counted{func[0].upper()}{func[1:]}(")
            source.write_text(text)
        (folder / "bench_counts.go").write_text(NATIVE.replace("PACKAGE", package))
    edit(
        arrow / "arrow/memory/mallocator/mallocator.go",
        "ptr, err := countedCalloc(",
        "ptr, err := countedCallocErr(",
    )
    with (module / "pkg/driver.go").open("a") as f:
        f.write("\n" + GO)
    subprocess.run(
        [
            "go",
            "build",
            "-mod=readonly",
            "-tags",
            "driverlib",
            "-buildmode=c-shared",
            "-trimpath",
            "-ldflags=-s -w",
            "-o",
            out,
            "./pkg",
        ],
        cwd=module,
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=["blood", "go"])
    parser.add_argument("checkout", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        build = go_probe if args.language == "go" else blood_probe
        build(args.checkout.resolve(), Path(tmp), args.output_dir.resolve() / LIB)
