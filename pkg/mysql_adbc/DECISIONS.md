# Decisions

Status: normative for `pkg/mysql_adbc` and `pkg/adbc`. Evidence comes from MySQL 8.0.32 and 8.4.10.

## Spikes

| Question | Result |
| --- | --- |
| Can Blood export the ADBC C ABI? | Yes. A standard driver manager loaded a Blood `cdylib` through `AdbcDriverInit` and read a stream. |
| Does `pkg/tls` complete a verified MySQL handshake? | Yes on both versions. An unknown issuer and a wrong host name are both refused. |
| Is there RSA for full `caching_sha2_password`? | Not in `std.crypto`. `tls.rsa_modpow` is exported, so `oaep.blood` adds the padding and reads the key. |
| Can the binary protocol give `FLOAT` the value MySQL prints? | Yes. See below. |

## Values come over the binary protocol

Text loses bits. On 200,000 rows, the text of a `DOUBLE` differs from its binary value whenever the
column has declared decimals: `DOUBLE(20,3)`, `SUM` and `AVG` over a `FLOAT(12,3)` (183,286 of
200,000 averages). Binary `DOUBLE` is exact.

`FLOAT` is the reverse: the binary `f32` widened to `f64` is not the number MySQL prints. Rounding
the exact `f32` half to even, to 6 significant digits, or to D decimals for `FLOAT(M,D)`, matched
MySQL's text on every row of both versions. `float_text.blood` does that.

Binary also means bound parameters travel beside the statement, never inside it, so no quoting rule
or `NO_BACKSLASH_ESCAPES` setting can turn a value into SQL.

## The server's RSA key comes from a file

MySQL will send its key on request, but a client that takes it over an unencrypted connection gives
the password to anyone in the middle. The driver never asks. `server_public_key_file` supplies it.

That encryption belongs in `pkg/tls`, next to a constant-time power that is private to it. The exported
`tls.rsa_modpow` may take a time that depends on its input. The input is the padded password, masked
with a fresh random seed on every login, so timings of two logins don't describe the same number.

## The C ABI is one package

`adbc.cabi` alone holds `std.Unsafe`, because C allocates the ADBC and Arrow structs. Two traps:

- A NULL passed to a `std.ffi.MutPtr` parameter made a `@c_fn` answer 0, which means OK, without
  running. Pointers C may leave NULL are declared `u64` and checked.
- An export that traps also answers 0. Bodies run in an inner export that answers 1 on success, and
  anything else becomes an error.

## The name says what it is for

The package is `mysql_adbc`, not `mysql`, because its one job is reading MySQL into Arrow. That leaves `mysql` for a
general client that returns rows of values and serves `sql.Db`.

## Smaller choices

| Choice | Why |
| --- | --- |
| Every field is nullable | MySQL's NOT NULL flag describes the source column, not what an outer join makes of it. |
| `TIME` is `time64[us]`, and fails outside one day | Matches the reference driver. Arrow's type is a time of day; MySQL's is a duration to 838 hours. |
| `BIT`, `GEOMETRY` and `VECTOR` are Binary; `JSON`, `ENUM` and `SET` are Utf8 | The bytes MySQL sends, unchanged. |
| A failed or closed session sends `KILL` on a second connection; cancelling and `finish` send `KILL QUERY` | Closing a socket does not stop a query that isn't writing to it, and `KILL QUERY` does not wake one blocked writing to a dead network. |
| `KILL QUERY` dials the address the session used | A host name can answer with another server, where the same number belongs to someone else's session. A load balancer can still do that, which the README says. |
| A cancel marks the operation, then repeats `KILL QUERY` until the server has begun to answer | MySQL ignores the command between two others and still answers `OK`, so one sent early was lost while claiming success. |
| An operation ends only when every `KILL` sent for it is answered | A late one would otherwise hit the next query. If one is never answered, the session takes no other query. |
| `finish` keeps the session; a failure mid-result does not | After `KILL QUERY` the rest of the result is read and dropped, so the snapshot survives. |
| Info, time and string-like parameters go beyond the minimum | Tools ask a driver its name, and Arrow producers hand over views and dictionaries where they mean strings. |
| `pkg/arrow`'s version is not reported | It has none, and an invented one would mislead. |
| Requests are sent in uncompressed frames | The protocol allows it, and they are tiny. |

## Speed

Measured on 2,000,000 rows of 13 columns (integers, `FLOAT`, `DOUBLE`, `DECIMAL`, text, dates), read
into Arrow over plain TCP. Medians of 15 runs, alternating clients, against MySQL in Docker on an
18-core Mac that was busy with other work, before the packages moved to this repository.

| Server | Connections | This client | ConnectorX 0.4.6 | Client CPU | Peak memory |
| --- | --- | --- | --- | --- | --- |
| 8.0.32 | 1 | 2.46M rows/s | 2.33M | 0.25 s vs 0.69 s | 379 MB vs 355 MB |
| 8.0.32 | 8 | 2.82M | 2.55M | 0.25 s vs 1.01 s | 382 MB vs 392 MB |
| 8.0.32 | 32 | 2.67M | 2.41M | 0.29 s vs 1.12 s | 396 MB vs 500 MB |
| 8.4.10 | 1 | 1.89M | 1.89M | 0.26 s vs 0.72 s | 379 MB vs 354 MB |
| 8.4.10 | 8 | 2.59M | 2.58M | 0.26 s vs 1.01 s | 382 MB vs 392 MB |
| 8.4.10 | 32 | 2.73M | 2.43M | 0.29 s vs 1.11 s | 397 MB vs 500 MB |

Connector/Python's C extension, one run each on 8.4.10 with a thread per connection, read 0.40M rows/s
on 1 connection and 0.10M on 8 and on 32, using 5 s and then 51 s of CPU.

The server used about one core at every size, so more connections could not go much faster here.
Replaying one session's recorded bytes from local processes takes the server out of the way: 13.9M
rows/s on one connection, and 40M to 48M from 4 connections up. Eight separate client processes
levelled off in the same range (40M to 55M), so no lock is held per row.

Reading 20,000,000 rows over TLS batch by batch raised peak memory by 10 MB.

## Friction met in Blood

Each of these would be a `pain` issue in Blood's own tree.

- A NULL argument to a `std.ffi.MutPtr` parameter makes a `@c_fn` answer 0 without running.
- An export that traps answers 0, which many C APIs read as success.
- A `provide` of an `@indirect` service is refused in a `@c_fn`, so a plain callback has to call back
  into an `@export` that can hold `std.Unsafe`.
- Methods on a `priv` type don't resolve from another file of the same package, so those are free
  functions here.
- `std.sys.Dns.resolve` takes no deadline, and a blocked thread can't be left behind, so a name lookup
  can outlast `connect_timeout_ms`.
- `std.sys.Unix` has no connect that doesn't block, though `std.os.unix_connect_nonblocking` exists. Using
  that needs `std.os.Libc`, and so `allow_ffi` from everyone who adds this package.
- A few small blocks (about 9 KB) are never freed after a `cdylib` is used. The amount stayed the same
  over 5,000 queries, 5,000 errors and 100 connections.
