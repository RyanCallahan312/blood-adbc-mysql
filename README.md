# MySQL to Arrow for Blood

An [ADBC](https://arrow.apache.org/adbc/) 1.1.0 driver for MySQL 8, written entirely in
[Blood](https://github.com/anomalyco/blood). It reads large query results as a stream of Arrow record
batches, from Blood programs and, through a C ABI, from anything that loads ADBC drivers, such as Python.

It is not a general MySQL client: there is no connection pool and no `sql.Db` adapter. Blood has a client
like that in draft, in [#1025](https://github.com/anomalyco/blood/pull/1025) and
[#1232](https://github.com/anomalyco/blood/pull/1232), as `mysql` and `sql.mysql`. The names here don't
clash with those.

There is no libmysqlclient, no OpenSSL and no C or Rust shim. It builds on the released Blood 0.0.24,
unpatched.

**The same work as a pull request against Blood's own tree:
[RyanCallahan312/blood#1](https://github.com/RyanCallahan312/blood/pull/1).**

| Package | What it is |
| --- | --- |
| [`pkg/mysql_adbc`](pkg/mysql_adbc/README.md) | MySQL's protocol, decoded straight into Arrow: TLS, `caching_sha2_password`, compression, bound parameters, timeouts and cancellation. No FFI and no `std.Unsafe`. |
| [`pkg/adbc`](pkg/adbc/README.md) | ADBC's vocabulary (`adbc`), the MySQL driver (`adbc.mysql`), and the C ABI (`adbc.cabi`). |
| [`pkg/arrow_cabi`](pkg/arrow_cabi/README.md) | The Arrow C data and stream interfaces for any Blood library, ADBC or not. It and `adbc.cabi` are the only packages that hold `std.Unsafe`. |

> [!WARNING]
> This is early. TLS and password encryption rest on Blood's own `pkg/tls` and `std.crypto`, which are
> pre-alpha and unaudited.

## Try it

With [Blood 0.0.24](https://github.com/anomalyco/blood/releases/tag/v0.0.24) and Clang:

```sh
git clone https://github.com/RyanCallahan312/blood-adbc-mysql && cd blood-adbc-mysql
mkdir -p build
blood pkg fetch   # Blood's own arrow and tls packages
blood build adbc.cabi --emit cdylib -o build/libadbc_driver_mysql.so   # .dylib on macOS
```

```python
import adbc_driver_manager.dbapi as dbapi  # pip install adbc-driver-manager pyarrow

uri = "mysql://reader:secret@db.example/sales?tls_ca_file=/etc/ca.pem"
with dbapi.connect(driver="build/libadbc_driver_mysql.so", db_kwargs={"uri": uri}, autocommit=True) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT id, price FROM item WHERE id > ?", parameters=(10,))
        table = cur.fetch_arrow_table()
```

From a Blood program, add this to its `package.blood` and run `blood pkg lock`. The grants let its
TLS packages read certificates and use the network:

```blood
deps: [
    Dep {
        name: "mysql_adbc"
        source: .Git { url: "https://github.com/RyanCallahan312/blood-adbc-mysql.git", tag: "v0.3.0", path: "pkg/mysql_adbc" }
        caps: [.Clock, .Fs, .Net, .Random]
    }
]
grants: [
    Grant { via: ["mysql_adbc", "tls"], caps: [.Fs] }
    Grant { via: ["mysql_adbc", "tls.io"], caps: [.Fs, .Net] }
]
```

Then, with `mysql_adbc.Host` provided ([a whole program](pkg/mysql_adbc/example/main.blood)):

```blood
let conn = mysql_adbc.Conn.connect(mysql_adbc.Config.from_uri("mysql://reader:secret@db.example/sales")?)?
defer conn.close()
let _ = conn.query("SELECT id, price FROM item WHERE day >= ?", [.Text("2024-01-01")], mysql_adbc.QueryOptions {})?
while conn.next_batch()? is .Some(batch) { use_rows(batch) }
```

The three Blood packages `mysql_adbc`, `adbc` and [`adbc.mysql`](pkg/adbc/README.md#use-from-blood) work as Git
dependencies. Build the C interfaces from a checkout: Blood 0.0.24 refuses `std.Unsafe` in a fetched package,
even with FFI approval. To reuse just the Arrow C interfaces, [add them as a local workspace member](pkg/arrow_cabi/README.md#use-in-another-workspace).

## Does it work?

We tested v0.3.0 on macOS arm64 against MySQL 8.0.32 and 8.4.10. Two conformance cases still fail.
Run the Blood tests and the live suite with:

```sh
blood test pkg
tests/live/run.sh 8.4.10   # needs blood, clang, docker, openssl and uv
```

| Test | What it checks |
| --- | --- |
| Whole connections against a scripted server, in Blood | Errors, cancels, deadlines and early finishes leave the session in the right state. |
| Every column type, 3,000 rows, plain and compressed | Values match Oracle's Connector/Python. `DOUBLE` matches bit for bit. |
| Connections cut or stalled partway | A result cut short is always an error, never a short answer. |
| 400 cancels at random moments | Each one stops its query on the server, or says that it came too early. |
| 2,000 releases of a connection racing its open stream, from C | No crash and no leaked descriptor. |
| Unloading the library while a thread that used it is alive | No crash when that thread ends. |
| Forced failures in execution, fetching and stream release | The server session ends, other connections go on, and 20 repeated failures leave no extra descriptors. |
| The [ADBC driver validation suite](https://github.com/adbc-drivers/validation) | 277 passed, 2 failed, 8 failed as expected, 66 skipped, with `DECIMAL` as `float64` and again as `decimal128`. [Each one is explained](pkg/adbc/README.md#conformance). |

## Is it fast?

### Against the Go ADBC driver

In 12 rotating trials per workload on MySQL 8.4.10, the standalone driver read two million
rows **1.18–1.89× as fast** as ADBC Driver Foundry MySQL (Go v0.9.0), with **84–89% less
client CPU** and **26–54% less peak RSS**. That covers streaming and retaining the table on
1, 8 and 32 connections. Blood finished 72 of 72 paired scans faster. Median lookup latency
was 276 µs versus 644 µs. In six separate probe trials, opening a connection took
35 allocations versus 154. These changes came after v0.3.0.

The standalone, in-tree and Go builds used the ADBC driver manager, plain TCP and 10,000-row batches on an 18-core
arm64 Mac. The benchmark checked all 13 columns for equal Arrow types and values before timing.
[Results including the in-tree build](pkg/mysql_adbc/DECISIONS.md#speed) · [Method](bench/README.md) · [Timings](bench/read-timings.jsonl) · [Allocations](bench/read-allocations.jsonl)

```sh
bench/run.sh adbc --runs 12 --output timing.jsonl
bench/run.sh allocations --runs 6 --output counts.jsonl
```

### Against ConnectorX

`bench/run.sh` reads 2,000,000 rows of 13 columns into Arrow over plain TCP, from MySQL 8.4.10. Medians of
9 alternating runs during v0.3.0 development:

| Connections | This driver | ConnectorX 0.4.6 | Client CPU |
| --- | --- | --- | --- |
| 1 | 1.14M rows/s | 1.14M | 0.34 s against 0.89 s |
| 8 | 1.76M | 1.71M | 0.35 s against 1.07 s |
| 32 | 2.07M | 2.06M | 0.37 s against 1.19 s |

Throughput was similar. The Blood driver used 31–38% as much client CPU time on this 18-core Mac,
which was also running other work. [DECISIONS.md](pkg/mysql_adbc/DECISIONS.md#speed) has more, including what the
client does when no server holds it back.

## For Blood's maintainers

Blood doesn't take outside pull requests, so this is a working demonstration instead: real packages, on a
stock release, that you can clone and run. I'd like to see them in Blood itself, and you're welcome to
them under the MIT license.

- **They fit the tree as they are.** The packages have the manifests and style they would have there. To
  move them, copy the folders and drop `source: .Blood`. `arrow_cabi` would be `arrow.cabi`: Blood keeps names
  under `arrow.` for itself.
- **[The in-tree version](https://github.com/RyanCallahan312/blood/pull/1)** was rebased on `dev`.
  It passed `blood check`, lint on the changed files, the lint ratchet and `tools/kaizen-check --strict`.
  Whole-tree lint reported warnings outside the changed files.
- **Two things get better in the tree**, because they need code that packages outside can't reach:
  - Password encryption for logins without TLS could use the constant-time RSA power that is private to
    `pkg/tls`. Here it uses the exported `tls.rsa_modpow`, whose timing can depend on its input.
  - Connecting to a Unix socket could respect the connect timeout. `std.sys.Unix` has only a blocking
    connect; the in-tree version adds `connect_nonblocking`.
- **What was hard to write in Blood** is listed in [DECISIONS.md](pkg/mysql_adbc/DECISIONS.md#friction-met-in-blood).
  The first two items make a failed C call look like a success, so they may matter beyond this driver.

## Limits

It is built for reading. Bulk ingest, Substrait and partitioned execution answer
`ADBC_STATUS_NOT_IMPLEMENTED`. `DECIMAL` becomes `float64`, which keeps about 15 digits, unless you ask for
`decimal128`. Each package's README has the full list.

## Licence

[MIT](LICENSE), like Blood. `tests/live/c/adbc.h` is Apache Arrow's, under the Apache License 2.0, and so
are parts of `tests/live/conformance`, from the ADBC Drivers project.
