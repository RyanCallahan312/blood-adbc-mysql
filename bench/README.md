# MySQL ADBC comparison

From the repository root, with Blood 0.0.25, Docker Compose, Git, Go 1.27.5, a C toolchain,
OpenSSL (for test certificates) and uv:

```sh
bench/run.sh adbc --runs 12 --output timing.jsonl
bench/run.sh allocations --runs 6 --output counts.jsonl
```

Each command builds both shared libraries, starts a disposable MySQL 8.4.10 fixture on loopback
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
  Repeat it for more libraries (`base`, `base2`, `base3`, in argument order).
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

See [results](../pkg/mysql_adbc/DECISIONS.md#speed) · [timings](layout-timings.jsonl) · [allocation counts](layout-allocations.jsonl).

## Allocation measurements

`bench/run.sh allocations` builds **separate probes** from Git HEAD and the pinned Go commit in temporary copies.
Commit changes before profiling them. The command keeps the probes under `build/probes/`.
Never time these binaries: the Blood probe writes one size per direct allocation to redirected
stdout, and the Go probe reads runtime statistics and increments atomic counters. Neither probe
is part of a normal driver build. The probe run repeats the full Arrow equality check.

- Both snapshots start with the driver library already loaded. They measure connection open,
  200 lookups after 20 warmups, or one complete partitioned scan including connection setup
  and close. As for timings, the table stays live through the end of the scan.
- `heap_allocations` and `heap_bytes` are deltas of Blood's `std.perf.heap_allocs()` and
  `heap_bytes()` on each synchronous caller thread, or Go's `runtime.MemStats.Mallocs` and
  `TotalAlloc` across the driver's Go runtime, including its background goroutines.
- `native_allocations` and `native_bytes` add the explicit C heap requests those counters
  miss: Blood's Arrow C allocator, and Go's driver entry point, Arrow C Data exports and
  Arrow mallocator (`malloc`, `calloc`, `CString` and `CBytes`). The probes do not count
  Python, PyArrow, the driver manager, OS allocations or internal libc bookkeeping.
- `allocations` and `allocated_bytes` sum the respective counters per observation, **before**
  taking medians. The `open_` fields in the point workload are separate. Runtimes account
  differently for size classes, reuse and small objects. Compare these as driver allocation
  activity, not system malloc counts or peak live bytes. For process memory use the unmodified
  libraries' peak RSS.

### Reproduce both builds together

For a three-driver comparison, use this standalone checkout and the in-tree revision below.
Build the in-tree library with the development Blood compiler on your PATH:

```sh
(cd "$TREE" && blood build adbc.cabi --emit cdylib -o "$PR_LIB")
tests/live/.cache/venv/bin/python bench/probes.py blood "$TREE" "$PROBE_DIR"
```

Here `TREE` is the in-tree checkout; `PR_LIB` and `PROBE_DIR` are absolute output paths.
Use the virtual environment from a previous standalone run and the Blood version pinned in
the standalone checkout (0.0.25 on `main`, 0.0.24 for the recorded runs). Run from that
checkout, substituting `.so` on Linux:

```sh
bench/run.sh adbc --runs 12 --baseline "$PR_LIB" --output timing.jsonl
bench/run.sh allocations --runs 6 --baseline "$PROBE_DIR/libadbc_driver_mysql.dylib" --output counts.jsonl
```

Use the standalone harness in this checkout even when profiling an earlier Blood revision.
For the allocation baseline, pass the desired checkout to `bench/probes.py` and use its library
with `bench/adbc.py --allocations`, in place of the release libraries in the example below.
With three drivers, the harness rotates the order as well as reversing it, so each driver
occupies each position equally often every six rounds.

### Comparing layout changes

These runs add the **previous** standalone and in-tree builds to the two new libraries and Go.
All five are verified against the same rows before each run. The positions rotate each pair
of trials, reversing within the pair; over ten rounds each driver occupies each position twice.

| Client | Revision |
| --- | --- |
| `blood` | [standalone](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/48f390776b333fcfb869ff075d993162dd4ce4a4) |
| `go` | [Go v0.9.0](https://github.com/adbc-drivers/mysql/tree/daa1ac20d1708b24d892051a032671e3d379fb39/go) |
| `base` | [in-tree](https://github.com/RyanCallahan312/blood/tree/e18665e2bb8c0ea2a3c50a61db9589967b4f947f) |
| `base2` | [previous standalone](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/6fc650927887731dded816aee3d1d0e5be738d9d) |
| `base3` | [previous in-tree](https://github.com/RyanCallahan312/blood/tree/635f410d0a83be413c8fff59b95ffe31d75195e0) |

Use the listed revisions for the driver libraries and this checkout's benchmark harness.
Build the other three libraries and their probes as above, each from its own checkout.
Both in-tree builds used the [development compiler](https://github.com/RyanCallahan312/blood/tree/d6681ea4b661cb52d3d67b20bc081cf01a284d91);
both standalone builds used Blood 0.0.24. Each path below names a shared library.
The four allocation rounds use the first four orders; only timings use all ten.

```sh
bench/run.sh adbc --runs 10 --output layout-timings.jsonl \
  --baseline "$TREE_LIB" --baseline "$OLD_STANDALONE_LIB" --baseline "$OLD_TREE_LIB"
bench/run.sh allocations --runs 4 --output layout-allocations.jsonl \
  --baseline "$TREE_PROBE" --baseline "$OLD_STANDALONE_PROBE" --baseline "$OLD_TREE_PROBE"
```

[Timing observations](layout-timings.jsonl) · [Allocation observations](layout-allocations.jsonl)

The first ten rounds showed much more variation at p95 and p99 than at p50. To check
whether that was repeatable, we added [40 fresh-process lookup rounds](layout-lookups.jsonl)
with the same five libraries. Pool the 10 and 40 per-process observations per driver for
the 50-round result; trial numbers restart at zero in each file.

A separate [interleaved control](layout-interleaved.jsonl) keeps all five connections open
in one process and changes driver order for every key. It runs 20 consecutive windows,
each with 20 warmups and 1,000 timed lookups per driver. All five run the same key
before moving on. Each driver occupies each position 200 times per measured window.
This checks the effect of shorter gaps between comparisons; the windows are not independent
processes. Use the uninstrumented libraries and the existing benchmark environment:

```sh
bench/run.sh adbc --runs 40 --modes point --output layout-lookups.jsonl \
  --baseline "$TREE_LIB" --baseline "$OLD_STANDALONE_LIB" --baseline "$OLD_TREE_LIB"
(cd tests/live && docker compose up -d --wait)
ADBC_DRIVER="$STANDALONE_LIB" tests/live/.cache/venv/bin/python bench/interleave.py \
  --go "$GO_LIB" --tree "$TREE_LIB" --old-standalone "$OLD_STANDALONE_LIB" \
  --old-tree "$OLD_TREE_LIB" --output layout-interleaved.jsonl
(cd tests/live && docker compose down -v)
```

### In-tree build after the Arrow update

The PR then integrated [a newer dev](https://github.com/RyanCallahan312/blood/tree/c706b306aa33ae378f13e73eac094dc6f749efbf),
including changes to Arrow array layouts and builders. A second six-round comparison used the
same fixture and Go build. `blood` is the [integrated build](https://github.com/RyanCallahan312/blood/tree/c5e0be5092abd45d30309792a475c1b471cff4e0),
`base` the [in-tree build before integration](https://github.com/RyanCallahan312/blood/tree/e18665e2bb8c0ea2a3c50a61db9589967b4f947f),
and `go` the same pinned Go revision. For the integrated library and probe, build the compiler
from that checkout with its verified 0.0.25 seed (`blood build --dev blood.drive.main`).
Use the previous development compiler for the pre-integration library and probe. The runner
and Go libraries are the same ones as in the five-driver comparison.

After building the libraries, run from the standalone checkout with the same Python environment
and test certificates as above. As before, use absolute paths to the respective shared libraries.

```sh
(cd tests/live && docker compose up -d --wait)
PY=tests/live/.cache/venv/bin/python
ADBC_DRIVER="$INTEGRATED_LIB" "$PY" bench/adbc.py --go "$GO_LIB" --baseline "$TREE_LIB" \
  --runs 6 --output integrated-timings.jsonl
ADBC_DRIVER="$INTEGRATED_PROBE" "$PY" bench/adbc.py --allocations --go "$GO_PROBE" \
  --baseline "$TREE_PROBE" --runs 6 --output integrated-allocations.jsonl
(cd tests/live && docker compose down -v)
```

[Timing observations](integrated-timings.jsonl) · [Allocation observations](integrated-allocations.jsonl)

### Measured revisions

These earlier measurements use three drivers. In the table, `go` is always the same pinned upstream source.
Trial numbers start at zero within a file and workload. Match by workload, connections
and trial. Each timing or allocation observation is from a fresh client process.

| Raw observations | `blood` | `base` | Rounds |
| --- | --- | --- | ---: |
| [After integrating dev](in-tree-after-sync.jsonl) | [in-tree before allocation changes](https://github.com/RyanCallahan312/blood/tree/b814b438686d347b7eecd199d487f9428a734609) | — | 10 |
| [First allocation comparison](allocations-before.jsonl) | in-tree before allocation changes | [standalone before allocation changes](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/65384d1242258ede7b5fb957c2323e4a8ff97de8) | 6 (point) |
| [Three-driver timings](read-timings.jsonl) | [in-tree](https://github.com/RyanCallahan312/blood/tree/635f410d0a83be413c8fff59b95ffe31d75195e0) | [standalone](https://github.com/RyanCallahan312/blood-adbc-mysql/tree/6fc650927887731dded816aee3d1d0e5be738d9d) | 12 |
| [Three-driver allocations](read-allocations.jsonl) | standalone | in-tree | 6 |

The timing log used `ADBC_DRIVER="$PR_LIB"` with the standalone timing library as
`--baseline`, reversing the two Blood labels relative to the convenience command above.
The three-driver rotation covers all six possible orders. The in-tree library used the
development compiler built from [d6681ea4b](https://github.com/RyanCallahan312/blood/tree/d6681ea4b661cb52d3d67b20bc081cf01a284d91).

## Other measurements

These older logs use the same fixture and read workloads. The word `base` identifies the third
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

Pool all 30 in-tree and Go eight-connection table observations per driver to reproduce the reported median;
the control file's `base` observations are separate.
