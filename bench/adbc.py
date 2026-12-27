"""Compare MySQL ADBC drivers with equal Arrow values in alternating fresh processes."""

import argparse
import json
import pathlib
import resource
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext

import pyarrow as pa

from bench import KEY, LIB, MIB, PORT, PW, dbapi, official, seed

BATCH = 10_000
# Both drivers return the same Arrow types for this projection. In particular a
# MySQL FLOAT and a DECIMAL(18,6) have different default mappings in each driver.
SELECT = (
    "SELECT id,CAST(k1 AS SIGNED) k1,CAST(k2 AS SIGNED) k2,CAST(flag AS SIGNED) flag,"
    "CAST(f1 AS DOUBLE) f1,CAST(f2 AS DOUBLE) f2,d1,d2,CAST(n1 AS DECIMAL(20,6)) n1,"
    "name,code,day,CAST(at AS DATETIME(6)) at FROM bench"
)


def connect(driver, go):
    transport = "tls=false" if go else f"tls=disabled&server_public_key_file={KEY}"
    uri = f"mysql://root:{PW}@127.0.0.1:{PORT}/fixture?{transport}"
    return dbapi.connect(driver=driver, db_kwargs={"uri": uri}, autocommit=True)


def configure(cur, go):
    options = (
        {"adbc.statement.batch_size": BATCH}
        if go
        else {"adbc.mysql.batch_rows": BATCH, "adbc.mysql.decimals": "decimal128"}
    )
    cur.adbc_statement.set_options(**options)


def scan_sql(lo, hi):
    return f"{SELECT} WHERE id > {lo} AND id <= {hi} ORDER BY id"


def verify(drivers, rows):
    """Compare every column, including nulls, outside the timed processes."""
    with ExitStack() as stack:
        readers = []
        for name, driver in drivers.items():
            go = name == "go"
            conn = stack.enter_context(connect(driver, go))
            identity = conn.adbc_get_info()["driver_name"]
            assert ("Foundry" if go else "Blood") in identity, identity
            print(name, identity, pathlib.Path(driver).stat().st_size, "bytes", flush=True)
            cur = stack.enter_context(conn.cursor())
            configure(cur, go)
            cur.execute(scan_sql(0, rows))
            readers.append(stack.enter_context(cur.fetch_record_batch()))
        count = 0
        for batch, *others in zip(*readers, strict=True):
            assert batch.num_columns == 13 and batch.num_rows == min(BATCH, rows - count)
            for other in others:
                assert batch.schema.names == other.schema.names
                for i, column in enumerate(batch.columns):
                    assert column.equals(other.column(i)), (count, batch.schema.names[i])
            count += batch.num_rows
        assert count == rows
        print(f"Verified {count:,} rows × 13 columns", flush=True)


def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / MIB


def read(driver, go, mode, lo, hi):
    with connect(driver, go) as conn, conn.cursor() as cur:
        configure(cur, go)
        cur.execute(scan_sql(lo, hi))
        total = 0
        batches = []
        with cur.fetch_record_batch() as reader:
            for batch in reader:
                if not total:
                    first = time.perf_counter()
                assert batch.num_columns == 13 and batch.num_rows == min(BATCH, hi - lo - total)
                total += batch.num_rows
                if mode == "table":
                    batches.append(batch)
        assert total == hi - lo
        return first, pa.Table.from_batches(batches) if batches else None


def scan(driver, go, mode, conns, rows, counters=None):
    if counters:
        before = counters.snapshot()
    cpu = time.process_time()
    start = time.perf_counter()
    with ThreadPoolExecutor(conns) as pool:
        worker = (counters.worker, read) if counters else (read,)
        parts = [
            pool.submit(*worker, driver, go, mode, i * rows // conns, (i + 1) * rows // conns) for i in range(conns)
        ]
        results = [part.result() for part in parts]
    if mode == "table":
        table = pa.concat_tables([r[1] for r in results])
        assert table.num_rows == rows
    elapsed = time.perf_counter() - start
    if counters:
        return counters.totals(before, results)
    return {
        "wall": elapsed,
        "cpu": time.process_time() - cpu,
        "mib": peak(),
        "first_ms": 1000 * (min(r[0] for r in results) - start),
    }


def points(driver, go, counters=None):
    if counters:
        opening = counters.snapshot()
    start = time.perf_counter()
    with connect(driver, go) as conn:
        open_ms = (time.perf_counter() - start) * 1000
        if counters:
            opened = counters.totals(opening, prefix="open_")
        with conn.cursor() as cur:
            configure(cur, go)
            timings = []
            for i in range(220):
                if i == 20:
                    if counters:
                        before = counters.snapshot()
                    cpu = time.process_time()
                start = time.perf_counter_ns()
                cur.execute(SELECT + " WHERE id = ?", (i + 1,))
                table = cur.fetch_arrow_table()
                elapsed = (time.perf_counter_ns() - start) / 1000
                assert table.num_rows == 1 and table.column(0)[0].as_py() == i + 1
                if i >= 20:
                    timings.append(elapsed)
            cpu = time.process_time() - cpu
            if counters:
                return opened | counters.totals(before)
            timings.sort()
            return {
                "open_ms": open_ms,
                "p50_us": statistics.median(timings),
                "p95_us": timings[189],
                "p99_us": timings[197],
                "cpu": cpu,
                "mib": peak(),
            }


def order_for(drivers, trial):
    order = list(drivers)
    if len(order) > 2:
        shift = (trial // 2) % len(order)
        order = order[shift:] + order[:shift]
    if trial % 2:
        order.reverse()
    return order


def prepare_fixture(rows):
    seed(PORT, rows)
    with official(PORT) as conn, conn.cursor() as cur:
        cur.execute("SHOW STATUS LIKE 'Caching_sha2_password_rsa_public_key'")
        KEY.write_text(cur.fetchone()[1])
        cur.execute("SELECT VERSION()")
        print("MySQL", cur.fetchone()[0], "PyArrow", pa.__version__)


def compare(args):
    prepare_fixture(args.rows)
    drivers = {"blood": LIB, "go": args.go}
    for i, path in enumerate(args.baseline, start=1):
        drivers["base" if i == 1 else f"base{i}"] = path
    if args.allocations:
        import counters
    with counters.trace() if args.allocations else nullcontext():
        verify(drivers, args.rows)
    for mode in args.modes:
        for n in [1] if mode == "point" else args.connections:
            samples = {k: [] for k in drivers}
            for trial in range(args.runs):
                for label in order_for(drivers, trial):
                    task = "--count" if args.allocations else "--one"
                    cmd = [sys.executable, __file__, task, label, drivers[label], mode, str(n), str(args.rows)]
                    x = json.loads(subprocess.check_output(cmd))
                    samples[label].append(x)
                    if args.output:
                        record = dict(mode=mode, connections=n, client=label, trial=trial, rows=args.rows, **x)
                        print(json.dumps(record), file=args.output, flush=True)
            for label, runs in samples.items():
                med = {k: statistics.median(x[k] for x in runs) for k in runs[0]}
                if "wall" in med:
                    med["rows_s"] = args.rows / med["wall"]
                print(f"{mode:6} {n:2} {label:5}", " ".join(f"{k}={v:.4f}" for k, v in med.items()), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] in (["--one"], ["--count"]):
        name, path, mode, count, size = sys.argv[2:]
        go = name == "go"
        counting = sys.argv[1] == "--count"
        if counting:
            import counters
        with counters.trace() if counting else nullcontext() as log:
            probe = counters.Counters(path, go, log) if counting else None
            result = points(path, go, probe) if mode == "point" else scan(path, go, mode, int(count), int(size), probe)
        print(json.dumps(result))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--go", required=True)
        parser.add_argument(
            "--allocations", action="store_true", help="count allocations with probe libraries; no timings"
        )
        parser.add_argument("--baseline", action="append", default=[], help="additional Blood library (repeatable)")
        parser.add_argument("--rows", type=int, default=2_000_000)
        parser.add_argument("--runs", type=int, default=6)
        parser.add_argument(
            "--modes", nargs="+", choices=["stream", "table", "point"], default=["point", "stream", "table"]
        )
        parser.add_argument("--connections", type=int, nargs="+", default=[1, 8, 32])
        parser.add_argument("--output", type=argparse.FileType("x"))
        args = parser.parse_args()
        if args.runs <= 0 or min(args.connections) <= 0 or args.rows < max(220, *args.connections):
            parser.error("need positive runs and connections, at least 220 rows and at least one per connection")
        compare(args)
