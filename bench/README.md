# MySQL ADBC comparison

From the repository root, with Blood 0.0.24, Docker Compose, Git, Go 1.27.5, a C toolchain,
OpenSSL (for test certificates) and uv:

```sh
bench/run.sh adbc --runs 10 --output results.jsonl
```

The runner builds both shared libraries, starts a disposable MySQL 8.4.10 fixture on loopback
and removes it on exit. The Go comparator is the [ADBC Driver Foundry MySQL driver, go/v0.9.0](https://github.com/adbc-drivers/mysql/tree/daa1ac20d1708b24d892051a032671e3d379fb39/go).
The run checks the checkout and builds its driver entry point with `-tags driverlib -buildmode=c-shared`.
Go is needed only for this comparison. `bench/run.sh` without the `adbc` argument runs the separate
ConnectorX comparison.

- Both use the same ADBC driver manager, PyArrow, plain TCP, autocommit, SQL and 10,000-row
  batches. The fixture has two million synthetic rows. The query widens the narrow integers and
  FLOATs on the server, and selects DECIMAL(20,6) and DATETIME(6). Blood uses its exact decimal
  option. This makes the Arrow types match; default mappings differ.
- Before timing, the runner checks each driver name, then compares every column of every ordered
  batch for type, value and null equality. Field metadata and declared nullability can differ.
- Each trial starts a fresh Python process per driver, reversing the order each round. Timing starts
  after imports. The printed summaries are medians. JSON Lines output contains one row per process
  and must be a new file. Use `--baseline PATH` to include another Blood library in rotating order.
- `point`: time the first connection separately (`open_ms`), then use one cursor for 20 warmups
  and 200 parameterized primary-key lookups. Report per-process p50/p95/p99 from execute through
  fetching the Arrow table, in microseconds. CPU seconds cover all 200 lookups and ID checks.
- `stream` consumes batches as they arrive. `table` retains them and joins the partitions. Each
  splits the same total rows across 1, 8 and 32 connections by primary-key range. Wall and
  client CPU seconds include thread and connection setup, consumption and close. Throughput is
  rows divided by median wall time. `first_ms` is time from start until the first worker receives
  a batch. `mib` is peak RSS of the whole client process, including Python and PyArrow.
- Use `--modes point stream`, `--connections 1 8` or `--rows 200000` for a shorter run. Treat
  parallel timings as end-to-end results: all clients share the database and the host.

See [decisions and measurements](../pkg/mysql_adbc/DECISIONS.md#speed) and [the 140 raw observations](mysql-8.4.10-arm64.jsonl).
