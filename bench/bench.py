"""Reads the same rows with this driver and with ConnectorX, turn by turn, so that background load falls on both alike.

bench.py [ROWS] [RUNS]    compares both on 1, 8 and 32 connections
bench.py CLIENT CONNECTIONS ROWS    one run, printed as JSON

bench/run.sh starts the server this needs.
"""

import json
import pathlib
import resource
import statistics
import subprocess
import sys
import threading
import time

LIVE = pathlib.Path(__file__).resolve().parents[1] / "tests/live"
sys.path.insert(0, str(LIVE))
from conftest import LIB, PORT, PW, dbapi, official, seed  # noqa: E402

KEY = LIVE / ".cache/server-key.pem"
MIB = 1 << 20 if sys.platform == "darwin" else 1 << 10  # ru_maxrss is bytes on macOS and KiB on Linux


def query(i, conns, rows):
    return (
        "SELECT id,k1,k2,flag,f1,f2,d1,d2,n1,name,code,day,at FROM bench"
        f" WHERE id > {rows * i // conns} AND id <= {rows * (i + 1) // conns}"
    )


def read_blood(conns, rows):
    import pyarrow as pa

    uri = f"mysql://root:{PW}@127.0.0.1:{PORT}/fixture?tls=disabled&server_public_key_file={KEY}"
    parts = [None] * conns

    def go(i):
        with dbapi.connect(driver=LIB, db_kwargs={"uri": uri}, autocommit=True) as c, c.cursor() as k:
            k.execute(query(i, conns, rows))
            parts[i] = k.fetch_arrow_table()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(conns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return pa.concat_tables(parts)


def read_connectorx(conns, rows):
    import connectorx
    import pyarrow as pa

    uri = f"mysql://root:{PW}@127.0.0.1:{PORT}/fixture"
    return pa.table(connectorx.read_sql(uri, [query(i, conns, rows) for i in range(conns)], return_type="arrow"))


CLIENTS = {"blood": read_blood, "connectorx": read_connectorx}


def one(client, conns, rows):
    before = resource.getrusage(resource.RUSAGE_SELF)
    start = time.time()
    table = CLIENTS[client](conns, rows)
    wall = time.time() - start
    after = resource.getrusage(resource.RUSAGE_SELF)
    assert table.num_rows == rows
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    print(json.dumps({"wall": wall, "cpu": cpu, "mib": after.ru_maxrss / MIB}))


def compare(rows, runs):
    seed(PORT, rows)
    r = official(PORT)
    k = r.cursor()
    k.execute("SHOW STATUS LIKE 'Caching_sha2_password_rsa_public_key'")
    KEY.write_text(k.fetchone()[1])
    r.close()
    print("| Connections | Client | Rows/s | Client CPU | Peak memory |\n| --- | --- | --- | --- | --- |")
    for conns in (1, 8, 32):
        got = {c: [] for c in CLIENTS}
        for i in range(runs):
            for c in list(CLIENTS)[:: 1 if i % 2 else -1]:
                out = subprocess.run([sys.executable, __file__, c, str(conns), str(rows)], check=True, capture_output=True, text=True)
                got[c].append(json.loads(out.stdout))
        for c, x in got.items():
            wall, cpu, mib = (statistics.median(d[key] for d in x) for key in ("wall", "cpu", "mib"))
            print(f"| {conns} | {c} | {rows / wall / 1e6:.2f}M | {cpu:.2f} s | {mib:.0f} MiB |", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in CLIENTS:
        one(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
    else:
        compare(int(sys.argv[1]) if len(sys.argv) > 1 else 2_000_000, int(sys.argv[2]) if len(sys.argv) > 2 else 9)
