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

See [decisions and measurements](../pkg/mysql_adbc/DECISIONS.md#speed) and [the 140 standalone observations](mysql-8.4.10-arm64.jsonl).

## Other measurements

The logs here all use the same fixture and harness. The word `base` identifies the third
library passed to `--baseline`. Each file starts its own trial numbering at zero.

| Observations | Blood | Third library | Rounds |
| --- | --- | --- | --- |
| [Standalone](mysql-8.4.10-arm64.jsonl) | [optimized](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/aed267c2b85e359cc964e9ce9c7a09e560612adb) | — | 10 per case |
| [Lookup before and after](lookup-before-after.jsonl) | optimized | [before](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/17168b7ccfdaee5785dc0f82d2788d63c4cbcf53) | 6 |
| [In-tree](in-tree-8.4.10.jsonl) | [PR build](https://github.com/RyanCallahan312/blood/tree/edc157dfd8e30fb1e3f30ae7f7f300b4a26472d4) | — | 6 per case |
| [Eight-connection control](in-tree-8-control.jsonl) | PR build | optimized standalone | 24 |

For the lookup comparison, build the earlier checkout as a separate library and pass
`--modes point --runs 6 --baseline "$BEFORE"` to `bench/run.sh adbc`.
To time the in-tree build, first run the standalone comparison to build the Go library and
set up the Python environment. With absolute library paths in `PR_LIB`, `GO_LIB` and `STANDALONE_LIB`, run:

```sh
(cd tests/live && docker compose up -d --wait)
export ADBC_DRIVER="$PR_LIB"
tests/live/.cache/venv/bin/python bench/adbc.py --go "$GO_LIB" --runs 6
tests/live/.cache/venv/bin/python bench/adbc.py --go "$GO_LIB" --runs 24 \
    --modes table --connections 8 --baseline "$STANDALONE_LIB"
(cd tests/live && docker compose down -v)
```

Pool all 30
in-tree and Go eight-connection table observations per driver to reproduce the reported median;
the control file's `base` observations are separate.
