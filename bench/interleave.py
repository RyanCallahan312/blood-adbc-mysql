"""Compare lookup tails on the same keys, interleaving drivers within one process."""

import argparse
import json
import statistics
import time
from contextlib import ExitStack

from adbc import LIB, SELECT, configure, connect, order_for, prepare_fixture, verify


def lookup(cur, key):
    start = time.perf_counter_ns()
    cur.execute(SELECT + " WHERE id = ?", (key,))
    table = cur.fetch_arrow_table()
    elapsed = (time.perf_counter_ns() - start) / 1000
    assert table.num_rows == 1 and table.column(0)[0].as_py() == key
    return elapsed


def compare(args):
    drivers = dict(blood=LIB, go=args.go, base=args.tree, base2=args.old_standalone, base3=args.old_tree)
    prepare_fixture(2_000_000)
    verify(drivers, 2_000_000)
    with ExitStack() as stack:
        cursors = {}
        for name, lib in drivers.items():
            conn = stack.enter_context(connect(lib, name == "go"))
            cursors[name] = stack.enter_context(conn.cursor())
            configure(cursors[name], name == "go")
        for trial in range(20):
            samples = {name: [] for name in drivers}
            for i in range(1020):
                # Each driver occupies every position twice per ten keys.
                for name in order_for(drivers, i + 2 * trial):
                    us = lookup(cursors[name], i + 1)
                    if i >= 20:
                        samples[name].append(us)
            for name, values in samples.items():
                values.sort()
                result = dict(
                    trial=trial, client=name, lookups=len(values),
                    p50_us=statistics.median(values), p95_us=values[949], p99_us=values[989],
                )
                print(json.dumps(result), file=args.output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("go", "tree", "old-standalone", "old-tree"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--output", type=argparse.FileType("x"), required=True)
    compare(parser.parse_args())
