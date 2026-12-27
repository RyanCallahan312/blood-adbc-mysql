import gc, os, socket, threading, time
import pyarrow as pa, pytest
import adbc_driver_manager, adbc_driver_manager.dbapi as dbapi
from conftest import *

SLOW = "with recursive s as (select 1 n union all select n+1 from s where n<%d) select /*+ SET_VAR(cte_max_recursion_depth=100000000) */ n, repeat('x',200) t from s"
E = adbc_driver_manager.Error


def running(port, mark):
    r = official(port)
    k = r.cursor()
    k.execute("SELECT COUNT(*) FROM information_schema.processlist WHERE info LIKE %s AND id<>CONNECTION_ID()", ("%" + mark + "%",))
    n = k.fetchone()[0]
    r.close()
    return n


def gone(port, mark, within=3):
    end = time.time() + within
    while time.time() < end:
        if running(port, mark) == 0:
            return True
        time.sleep(0.05)
    return False


class Proxy:
    """Forwards to the server, dropping the connection after 'cut' server bytes, or stalling."""

    def __init__(s, port, cut=None, stall=None, only_first=True):
        s.port = port
        s.cut = cut
        s.stall = stall
        s.first = only_first
        s.n = 0
        s.l = socket.socket()
        s.l.bind(("127.0.0.1", 0))
        s.l.listen(50)
        s.addr = s.l.getsockname()[1]
        threading.Thread(target=s.run, daemon=True).start()

    def run(s):
        while True:
            try:
                c, _ = s.l.accept()
            except OSError:
                return
            s.n += 1
            hit = s.n == 1 or not s.first
            threading.Thread(target=s.serve, args=(c, hit), daemon=True).start()

    def serve(s, c, hit):
        u = socket.create_connection(("127.0.0.1", s.port))

        def up():
            try:
                while d := c.recv(65536):
                    u.sendall(d)
            except OSError:
                pass
            try:
                u.shutdown(1)
            except OSError:
                pass

        threading.Thread(target=up, daemon=True).start()
        seen = 0
        try:
            while d := u.recv(65536):
                if hit and s.cut is not None and seen + len(d) >= s.cut:
                    c.sendall(d[: s.cut - seen])
                    break
                if hit and s.stall is not None and seen + len(d) >= s.stall:
                    c.sendall(d[: s.stall - seen])
                    time.sleep(60)
                    break
                seen += len(d)
                c.sendall(d)
        except OSError:
            pass
        for x in (c, u):
            try:
                x.shutdown(2)
            except OSError:
                pass
            x.close()


def test_repeated_binds_keep_their_types(cur):
    # Reusing MySQL's first inferred type can turn "012" into 12 and "abc" into 0.
    for value in (42, 17, "012", "abc", None, 1.25, "1.22", -1):
        cur.execute("SELECT ? AS v", (value,))
        assert cur.fetchall() == [(value,)]


def test_one_prepare_for_repeated_lookups(cur):
    def counts():
        cur.execute("SHOW SESSION STATUS LIKE 'Com_stmt_%'")
        return {name: int(value) for name, value in cur.fetchall()}

    before = counts()
    for i in range(1, 21):
        cur.execute("SELECT name FROM bench WHERE id = ?", (i,))
        assert cur.fetchall() == [(f"synthetic item number {i}",)]
    after = counts()
    # The second SHOW is itself one prepare and execute.
    assert after["Com_stmt_prepare"] - before["Com_stmt_prepare"] == 2
    assert after["Com_stmt_execute"] - before["Com_stmt_execute"] == 21
    assert after["Com_stmt_close"] - before["Com_stmt_close"] == 2


def test_setup_statements_fail_separately(cur):
    cur.execute(
        "SET NAMES utf8mb4, SESSION transaction_isolation = 'REPEATABLE-READ', SESSION transaction_read_only = ON, SESSION max_execution_time = 12345"
    )
    with pytest.raises(E, match="1193"):
        cur.execute("SET SESSION no_such_variable = 1")
    cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
    cur.execute("SELECT @@transaction_isolation,@@transaction_read_only,@@max_execution_time")
    assert cur.fetchone() == ("REPEATABLE-READ", 1, 12345)
    with pytest.raises(E, match="1792"):
        cur.execute("CREATE TABLE never(i INT)")


def test_snapshot_survives_abandoned_result(port):
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute("DROP TABLE IF EXISTS snap")
    k.execute("CREATE TABLE snap(i INT)")
    k.execute("INSERT INTO snap VALUES(1)")
    with connect(port) as c, c.cursor() as q:
        q.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        k.execute("INSERT INTO snap VALUES(2)")
        q.execute("SELECT CONNECTION_ID()")
        me = q.fetchone()
        q.execute(SLOW % 3000000 + " /* abandon1 */")
        b = q.fetch_record_batch()
        assert b.read_next_batch().num_rows == 10000
        t = time.time()
        b.close()
        assert time.time() - t < 2
        assert gone(port, "abandon1")
        q.execute("SELECT CONNECTION_ID()")
        assert q.fetchone() == me
        q.execute("SELECT COUNT(*) FROM snap")
        assert q.fetchone() == (1,)
    r.close()


def test_timeout_stops_the_server(port):
    for sql in ("SELECT SLEEP(20), 'tmo1'", "SELECT BENCHMARK(100000000000, MD5('tmo1'))", SLOW % 50000000 + " /* tmo1 */"):
        with connect(port, "", **{"adbc.mysql.timeout_ms": "700"}) as c, c.cursor() as q:
            t = time.time()
            with pytest.raises(E, match="timed out") as e:
                q.execute(sql)
                [time.sleep(0.0) for _ in q.fetch_record_batch()]
            assert 0.5 < time.time() - t < 3
            assert gone(port, "tmo1")
            assert e.value.status_code == adbc_driver_manager.AdbcStatusCode.TIMEOUT
            with pytest.raises(E, match="unusable"):
                q.execute("SELECT 1")


def test_server_side_timeout(cur):
    cur.execute("SET SESSION max_execution_time=300")
    with pytest.raises(E, match="max_execution_time"):
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c WHERE a.table_name<b.table_name"
        )
        cur.fetchall()


@pytest.mark.parametrize("how", ["statement", "connection"])
def test_cancel_from_another_thread(port, how):
    with connect(port) as c, c.cursor() as q:
        t = time.time()
        th = threading.Timer(0.4, q.adbc_cancel if how == "statement" else c.adbc_cancel)
        th.start()
        with pytest.raises(E) as e:
            q.execute(
                "SELECT COUNT(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c /* cxl1 */ WHERE a.table_name<b.table_name"
            )
            q.fetchall()
        th.join()
        assert time.time() - t < 3
        assert e.value.status_code == adbc_driver_manager.AdbcStatusCode.CANCELLED
        assert gone(port, "cxl1")


def test_cancel_mid_stream(port):
    with connect(port) as c, c.cursor() as q:
        q.execute(SLOW % 50000000 + " /* cxl2 */")
        r = q.fetch_record_batch()
        r.read_next_batch()
        q.adbc_cancel()
        with pytest.raises((E, OSError)):
            while True:
                r.read_next_batch()
        assert gone(port, "cxl2")
        with pytest.raises(E, match="unusable"):
            q.execute("SELECT 1")


INVALID = adbc_driver_manager.AdbcStatusCode.INVALID_STATE
CANCELLED = adbc_driver_manager.AdbcStatusCode.CANCELLED


def test_cancel_idle_says_so_and_is_harmless(port):
    with connect(port) as c, c.cursor() as q:
        for _ in range(5):
            for f in (q.adbc_cancel, c.adbc_cancel):
                with pytest.raises(E) as e:
                    f()
                assert e.value.status_code == INVALID
            q.execute("SELECT 1")
            assert q.fetchone() == (1,)


def test_cancel_sleep_is_not_success(port):
    with connect(port) as c, c.cursor() as q:
        threading.Timer(0.4, q.adbc_cancel).start()
        t = time.time()
        with pytest.raises((E, OSError)) as e:
            q.execute("SELECT SLEEP(20), 'slp1'")
            q.fetchall()
        assert time.time() - t < 3 and "cancelled" in str(e.value)


def test_cancel_spares_another_statement(port):
    with connect(port) as c, c.cursor() as a, c.cursor() as b:
        a.execute("SELECT 1")
        a.fetchall()
        b.execute(SLOW % 60000)
        r = b.fetch_record_batch()
        r.read_next_batch()
        with pytest.raises(E) as e:
            a.adbc_cancel()
        assert e.value.status_code == INVALID
        assert r.read_all().num_rows == 50000


def test_deadline_does_not_outlive_its_query(port):
    with connect(port, "", autocommit=False, **{"adbc.mysql.timeout_ms": "300"}) as c, c.cursor() as q:
        with pytest.raises(E):
            q.execute("SELEC 1")
        time.sleep(0.5)
        c.commit()
        c.rollback()
        q.execute("SELECT 1")
        assert q.fetchone() == (1,)


def test_timeout_counts_buffered_rows(port):
    with connect(port, "", **{"adbc.mysql.timeout_ms": "300", "adbc.mysql.batch_rows": "1"}) as c, c.cursor() as q:
        q.execute("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3")
        r = q.fetch_record_batch()
        r.read_next_batch()
        time.sleep(0.5)
        with pytest.raises((E, OSError), match="timed out"):
            r.read_next_batch()


def test_backquoted_names(port):
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute("DROP TABLE IF EXISTS ```tick`")
    k.execute("DROP TABLE IF EXISTS tick")
    k.execute("CREATE TABLE tick(plain INT)")
    k.execute("CREATE TABLE ```tick`(ticked INT)")
    r.close()
    with connect(port) as c:
        assert c.adbc_get_table_schema("`tick").names == ["ticked"] and c.adbc_get_table_schema("tick").names == ["plain"]


def test_year_zero(port):
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute("SET sql_mode=''")
    k.execute("DROP TABLE IF EXISTS y0")
    k.execute("CREATE TABLE y0(i INT, d DATE, t DATETIME)")
    k.execute(
        "INSERT INTO y0 VALUES (1,'0000-01-01','0000-01-01'),(2,'0000-02-28','0000-02-28 01:00:00'),(3,'0000-03-01','0000-03-01'),(4,'0001-01-01','0001-01-01')"
    )
    k.execute('SELECT DATE_FORMAT(d,"%Y-%m-%d") FROM y0 ORDER BY i')
    print(k.fetchall())
    r.close()
    with connect(port) as c, c.cursor() as q:
        q.execute("SELECT d,t FROM y0 ORDER BY i")
        t = q.fetch_arrow_table()
        assert t.column(0).cast(pa.int32()).to_pylist() == [-719528, -719470, -719468, -719162]
        assert t.column(1).cast(pa.int64()).to_pylist() == [
            -719528 * 86400 * 10**6,
            (-719470 * 86400 + 3600) * 10**6,
            -719468 * 86400 * 10**6,
            -719162 * 86400 * 10**6,
        ]
        for row, want in ((1, "0000-01-01"), (3, "0000-03-01")):
            k2 = c.cursor()
            k2.adbc_statement.set_sql_query("SELECT CAST(? AS CHAR)")
            k2.adbc_statement.bind(pa.record_batch([t.column(0).combine_chunks().slice(row - 1, 1)], ["p"]))
            h, _ = k2.adbc_statement.execute_query()
            assert pa.RecordBatchReader._import_from_c(h.address).read_all().column(0).to_pylist() == [want]
            k2.close()


def test_dropped_mid_result(port):
    with connect(port) as c, c.cursor() as q:
        q.execute(SLOW % 30000)
        want = q.fetch_arrow_table().num_rows
    assert want == 30000
    for cut in [5, 60, 90, 200, 400, 2000, 70000, 1000003, 5000000]:
        p = Proxy(port, cut=cut)
        rows = 0
        with pytest.raises((E, OSError)) as e:
            c = dbapi.connect(
                driver=LIB,
                db_kwargs=dict(uri=f"mysql://root:{PW}@127.0.0.1:{p.addr}/fixture?tls=disabled&connect_timeout_ms=3000"),
                autocommit=True,
            )
            try:
                q = c.cursor()
                q.execute(SLOW % 30000)
                for b in q.fetch_record_batch():
                    rows += b.num_rows
            finally:
                c.close()
        assert rows < 30000 and rows % 10000 == 0, (cut, rows)
        p.l.close()


def test_stalled_network_times_out(port):
    p = Proxy(port, stall=300000)
    c = dbapi.connect(
        driver=LIB,
        db_kwargs={"uri": f"mysql://root:{PW}@127.0.0.1:{p.addr}/fixture?tls=disabled", "adbc.mysql.timeout_ms": "800"},
        autocommit=True,
    )
    q = c.cursor()
    t = time.time()
    with pytest.raises(E, match="timed out"):
        q.execute(SLOW % 3000000 + " /* stall1 */")
        q.fetch_arrow_table()
    assert time.time() - t < 3
    assert gone(port, "stall1")
    q.close()
    c.close()


def test_handshake_stall_times_out(port):
    for stall in (0, 10, 80):
        p = Proxy(port, stall=stall or 1)
        t = time.time()
        with pytest.raises(E, match="timed out"):
            dbapi.connect(
                driver=LIB,
                db_kwargs=dict(uri=f"mysql://root:{PW}@localhost:{p.addr}/fixture?tls_ca_file={CA}&connect_timeout_ms=600"),
                autocommit=True,
            )
        assert time.time() - t < 2


def test_server_kills_connection(port):
    with connect(port) as c, c.cursor() as q:
        q.execute("SELECT CONNECTION_ID()")
        me = q.fetchone()[0]
        r = official(port)
        r.cursor().execute(f"KILL {me}")
        r.close()
        time.sleep(0.2)
        with pytest.raises(E):
            q.execute("SELECT 1")
        with pytest.raises(E, match="unusable"):
            q.execute("SELECT 1")


def test_errors_do_not_leak(port):
    secret = "hunter2"
    for kw in (
        dict(uri=f"mysql://nobody:{secret}@localhost:{port}/fixture?tls_ca_file={CA}"),
        dict(uri=f"mysql://nobody:{secret}@localhost:1/x"),
        dict(uri=f"mysql://nobody:{secret}@no-such-host.invalid/x"),
        dict(uri=f"mysql://nobody:{secret}@localhost:{port}/?tls=maybe"),
    ):
        with pytest.raises(E) as e:
            dbapi.connect(driver=LIB, db_kwargs=kw, autocommit=True)
        s = str(e.value)
        assert not any(x in s for x in (secret, "nobody", "localhost", "127.0.0.1", "no-such-host")), s
    with connect(port) as c, c.cursor() as q:
        for sql in (
            "SELECT secret_col FROM snap",
            "SELEC secret_col",
            "SELECT * FROM secret_table",
            "SELECT secret_fn(1)",
            "SELECT 1/'secret' FROM secret.x",
        ):
            with pytest.raises(E) as e:
                q.execute(sql)
            assert "secret" not in str(e.value)
            assert e.value.vendor_code and e.value.sqlstate
    with connect(port, "expose_server_messages=true") as c, c.cursor() as q:
        with pytest.raises(E, match="secret_table"):
            q.execute("SELECT * FROM secret_table")


def test_local_infile_refused(port):
    with connect(port) as c, c.cursor() as q:
        q.execute("DROP TABLE IF EXISTS li")
        q.execute("CREATE TABLE li(t TEXT)")
        with pytest.raises(E):
            q.execute("LOAD DATA LOCAL INFILE '/etc/passwd' INTO TABLE li")
        try:
            q.execute("SELECT COUNT(*) FROM li")
            assert q.fetchone() == (0,)
        except E as e:
            assert "unusable" in str(e)


def test_tls(port):
    def go(u):
        dbapi.connect(driver=LIB, db_kwargs=dict(uri=u), autocommit=True).close()

    b = f"mysql://root:{PW}@localhost:{port}/fixture"
    go(b + f"?tls_ca_file={CA}")
    go(f"mysql://root:{PW}@127.0.0.1:{port}/fixture?tls_ca_file={CA}")
    with connect(port) as c, c.cursor() as q:
        q.execute("SHOW STATUS LIKE 'Ssl_version'")
        assert q.fetchone()[1] == "TLSv1.3"
    for q, m in (
        (f"?tls_ca_file={ROOT}/certs/other-ca.pem", "UnknownIssuer"),
        ("", "UnknownIssuer"),
        (f"?tls_ca_file={CA}&tls_server_name=other.example", "NameMismatch"),
        ("?tls_ca_file=/none", "could not be read"),
        (f"?tls_ca_file={ROOT}/conftest.py", "no usable"),
    ):
        with pytest.raises(E, match=m):
            go(b + q)
    with pytest.raises(E, match="client cert"):
        go(b + f"?tls_ca_file={CA}&tls_cert_file=/x")


def test_full_authentication_over_plain_tcp(port, tmp_path):
    """Without TLS the password goes out only under the server's RSA key, and that key only comes from a file."""
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute("SHOW STATUS LIKE 'Caching_sha2_password_rsa_public_key'")
    right = tmp_path / "right.pem"
    right.write_text(k.fetchone()[1])
    long = "pässword " * 20
    k.execute("DROP USER IF EXISTS longpw")
    k.execute("CREATE USER longpw IDENTIFIED WITH caching_sha2_password BY %s", (long,))
    k.execute("GRANT SELECT ON fixture.* TO longpw")
    from urllib.parse import quote

    def go(user, pw, key=None):
        dbapi.connect(
            driver=LIB,
            db_kwargs=dict(
                uri=f"mysql://{user}:{quote(pw)}@127.0.0.1:{port}/fixture?tls=disabled" + (f"&server_public_key_file={key}" if key else "")
            ),
            autocommit=True,
        ).close()

    for user, pw in (("root", PW), ("longpw", long)):
        k.execute("FLUSH PRIVILEGES")  # empties the server's password cache, forcing full authentication
        with pytest.raises(E, match="server_public_key_file"):
            go(user, pw)
        with pytest.raises(E, match="usable RSA public key"):
            go(user, pw, CA)
        with pytest.raises(E):
            go(user, pw, ROOT / "certs/other-pub.pem")
        with pytest.raises(E):
            go(user, pw + "x", right)
        go(user, pw, right)
        go(user, pw)  # cached now, so the fast proof is enough
    k.execute("DROP USER longpw")
    r.close()


def test_streams_and_ownership(port):
    c = connect(port)
    q = c.cursor()
    q.execute(SLOW % 30000)
    r = q.fetch_record_batch()
    keep = [r.read_next_batch()]
    q2 = c.cursor()
    with pytest.raises(E, match="still open"):
        q2.execute("SELECT 1")
    keep.append(r.read_next_batch())
    del r
    q.close()
    q2.execute("SELECT 5")
    assert q2.fetchone() == (5,)
    col = keep[0].column(0)
    keep[1:] = []
    q2.close()
    c.close()
    gc.collect()
    assert col[9999].as_py() == 10000 and sum(col.to_pylist()) == 50005000


def test_many_batches_held(port):
    with connect(port, "", **{"adbc.mysql.batch_rows": "1"}) as c, c.cursor() as q:
        q.execute(SLOW % 80000)
        b = list(q.fetch_record_batch())
        assert len(b) == 80000
        assert b[77777].column(0)[0].as_py() == 77778


def test_transactions(port):
    with connect(port, autocommit=False) as c, c.cursor() as q:
        q.execute("SELECT @@autocommit")
        assert q.fetchone() == (0,)
        c.commit()
        c.rollback()
    with connect(port) as c:
        with pytest.raises(E, match="autocommit"):
            c._conn.commit()


def test_not_implemented(port):
    with connect(port) as c, c.cursor() as q:
        for f in (
            lambda: q.adbc_ingest("x", pa.table({"a": [1]})),
            lambda: q.adbc_execute_partitions("SELECT 1"),
            lambda: q.executescript and q._stmt.set_substrait_plan(b"x"),
        ):
            with pytest.raises(E) as e:
                f()
            assert e.value.status_code == adbc_driver_manager.AdbcStatusCode.NOT_IMPLEMENTED, e.value


def test_table_schema(port):
    with connect(port) as c:
        assert c.adbc_get_table_schema("snap").names == ["i"]
        assert c.adbc_get_table_schema("snap", catalog_filter="fixture").names == ["i"]
        with pytest.raises(E):
            c.adbc_get_table_schema("nope`")


def test_parallel_connections(port):
    db = dict(uri=uri(port))
    out = [None] * 32

    def go(i):
        with dbapi.connect(driver=LIB, db_kwargs=db, autocommit=True) as c, c.cursor() as q:
            q.execute(SLOW % 20000)
            out[i] = sum(b.num_rows for b in q.fetch_record_batch())

    T = [threading.Thread(target=go, args=(i,)) for i in range(32)]
    [t.start() for t in T]
    [t.join() for t in T]
    assert out == [20000] * 32


@pytest.fixture
def unix_uri(port, tmp_path):
    """A Unix socket here, relayed to the server's own by the relay container: Docker on macOS can't share one."""
    import tempfile

    relay = RELAY_PORT
    path = tempfile.mktemp(prefix="bl", suffix=".sock", dir="/tmp")
    l = socket.socket(socket.AF_UNIX)
    l.bind(path)
    l.listen(20)

    def pump(a, b):
        try:
            while d := a.recv(65536):
                b.sendall(d)
        except OSError:
            pass
        for x in (a, b):
            try:
                x.shutdown(2)
            except OSError:
                pass

    def run():
        while True:
            try:
                c, _ = l.accept()
            except OSError:
                return
            u = socket.create_connection(("127.0.0.1", relay))
            threading.Thread(target=pump, args=(c, u), daemon=True).start()
            threading.Thread(target=pump, args=(u, c), daemon=True).start()

    threading.Thread(target=run, daemon=True).start()
    yield path
    l.close()
    os.unlink(path)


def test_unix_socket(port, unix_uri):
    from urllib.parse import quote

    def go(user, pw, **o):
        return dbapi.connect(
            driver=LIB,
            db_kwargs=dict(uri=f"mysql://{user}:{pw}@localhost/fixture?tls=disabled&socket={quote(unix_uri, safe='')}", **o),
            autocommit=True,
        )

    r = official(port)
    k = r.cursor()
    k.execute("FLUSH PRIVILEGES")
    r.close()  # empties the server's password cache, forcing full authentication
    for _ in range(2):
        with go("root", PW) as c, c.cursor() as q:
            q.execute(SLOW % 30000)
            assert q.fetch_arrow_table().num_rows == 30000
            q.execute("SELECT connection_type FROM performance_schema.threads WHERE processlist_id=CONNECTION_ID()")
            assert q.fetchone() == ("Socket",)
    with pytest.raises(E, match="1045"):
        go("root", "wrong")
    with pytest.raises(E):
        dbapi.connect(driver=LIB, db_kwargs=dict(uri=f"mysql://root:x@localhost/fixture?socket=/tmp/none.sock"), autocommit=True)
    with go("root", PW, **{"adbc.mysql.timeout_ms": "600"}) as c, c.cursor() as q:
        with pytest.raises(E, match="timed out"):
            q.execute("SELECT SLEEP(20), 'uds1'")
            q.fetchall()
        assert gone(port, "uds1")


@pytest.fixture
def native_users(port):
    """Accounts with the older plugin, as (user, password)."""
    users = [("native", "synthetic"), ("nativelong", "pässword " * 20), ("nativeempty", "")]
    r = official(port, autocommit=True)
    k = r.cursor()
    for user, pw in users:
        k.execute(f"DROP USER IF EXISTS {user}")
        k.execute(f"CREATE USER {user} IDENTIFIED WITH mysql_native_password BY %s", (pw,))
        k.execute(f"GRANT SELECT ON fixture.* TO {user}")
    yield users
    for user, _ in users:
        k.execute(f"DROP USER {user}")
    r.close()


def test_native_password(port, native_users, unix_uri):
    """The older plugin works where the connection is private, and never over plain TCP."""
    from urllib.parse import quote

    def go(user, pw, q):
        return dbapi.connect(
            driver=LIB, db_kwargs=dict(uri=f"mysql://{user}:{quote(pw)}@localhost:{port}/fixture?{q}"), autocommit=True
        )

    tls = f"tls_ca_file={CA}"
    unix = f"tls=disabled&socket={quote(unix_uri, safe='')}"
    for user, pw in native_users:
        for q in (tls, tls + "&compression=zlib", tls + "&compression=zstd", unix):
            with go(user, pw, q) as c, c.cursor() as k:
                k.execute("SELECT CURRENT_USER(), REPEAT('x', 100000)")
                assert k.fetchone() == (f"{user}@%", "x" * 100000)
        for q in (tls, unix):
            with pytest.raises(E, match="1045"):
                go(user, pw + "x", q)
        with pytest.raises(E, match="only used over TLS or a Unix socket"):
            go(user, pw, "tls=disabled")


@pytest.mark.parametrize("ask", [b"\x01\x04", b"\x01\x03", b"\x01\x02"])
def test_native_password_is_never_followed_by_the_password(ask):
    """A server that switches to the older plugin gets its proof, and nothing it asks for next."""
    import tempfile
    from urllib.parse import quote

    greeting = bytes.fromhex(
        "0a382e342e3130001b000000522b7632097d2c5100ffffff0200ffdf15000000000000000000000f29236351211056036e0c4400"
        "63616368696e675f736861325f70617373776f726400"
    )
    path = tempfile.mktemp(prefix="bl", suffix=".sock", dir="/tmp")
    got = []

    def packet(c):
        head = c.recv(4, socket.MSG_WAITALL)
        return c.recv(int.from_bytes(head[:3], "little"), socket.MSG_WAITALL)

    def serve():
        c, _ = l.accept()
        with c:
            c.settimeout(5)
            for sequence, payload in ((0, greeting), (2, b"\xfemysql_native_password\0" + b"s" * 20 + b"\0")):
                c.sendall(len(payload).to_bytes(3, "little") + bytes([sequence]) + payload)
                got.append(packet(c))
            c.sendall(len(ask).to_bytes(3, "little") + bytes([4]) + ask)
            got.append(c.recv(1000))

    with socket.socket(socket.AF_UNIX) as l:
        l.bind(path)
        try:
            l.listen(1)
            t = threading.Thread(target=serve)
            t.start()
            with pytest.raises(E, match="unknown reply while authenticating"):
                dbapi.connect(driver=LIB, db_kwargs=dict(uri=f"mysql://u:synthetic@localhost/?tls=disabled&socket={quote(path, safe='')}"))
            t.join(10)
        finally:
            os.unlink(path)
    assert len(got[1]) == 20 and got[2] == b""


def test_cancel_update_sleep(port):
    with connect(port) as c, c.cursor() as q:
        q.adbc_statement.set_sql_query("SELECT SLEEP(20), 'slp2'")
        threading.Timer(0.4, q.adbc_cancel).start()
        t = time.time()
        with pytest.raises(E) as e:
            q.adbc_statement.execute_update()
        assert time.time() - t < 3 and e.value.status_code == CANCELLED
        with pytest.raises(E):
            q.execute("SELECT 1")  # it had begun, so the session is over


def test_cancel_schema_only(port):
    reader = official(port)
    k = reader.cursor()
    k.execute("CREATE TABLE IF NOT EXISTS mdl(i INT)")
    reader.commit()
    k.execute("SELECT i FROM mdl")
    k.fetchall()
    alter = official(port, autocommit=True)
    a = threading.Thread(target=lambda: alter.cursor().execute("ALTER TABLE mdl COMMENT='x%d', ALGORITHM=COPY" % time.time()))
    a.start()
    time.sleep(0.5)
    try:
        assert a.is_alive()  # it waits for the reader, and new prepares wait for it
        with connect(port) as c, c.cursor() as q:
            timer = threading.Timer(0.5, q.adbc_cancel)
            timer.start()
            t = time.time()
            with pytest.raises(E) as e:
                q.adbc_execute_schema("SELECT i FROM mdl")
            timer.join()
            assert 0.4 < time.time() - t < 3 and e.value.status_code == CANCELLED
            q.execute("SELECT 1")
            assert q.fetchone() == (1,)
    finally:
        reader.rollback()
        a.join()
        alter.close()
        reader.close()


def test_update_reports_how_it_ended(port):
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute('DO GET_LOCK("upd9",1)')
    with connect(port) as c, c.cursor() as q:
        s = q.adbc_statement
        s.set_sql_query("SELECT GET_LOCK('upd9',10)")
        a = threading.Timer(0.6, lambda: k.execute('DO RELEASE_LOCK("upd9")'))
        a.start()
        t = time.time()
        s.execute_update()
        a.join()
        assert time.time() - t > 0.4
        q.execute("SELECT IS_USED_LOCK('upd9')=CONNECTION_ID()")
        assert q.fetchone() == (1,)
        r.close()
    for sql in ("SELECT i,(SELECT i FROM bench_two) FROM bench_two", "SELECT EXP(id*IF(id>30000,1,0)) FROM bench WHERE id<60000"):
        r = official(port, autocommit=True)
        k = r.cursor()
        k.execute("CREATE TABLE IF NOT EXISTS bench_two(i INT)")
        k.execute("REPLACE INTO bench_two VALUES(1),(2)")
        r.close()
        with connect(port) as c, c.cursor() as q:
            q.adbc_statement.set_sql_query(sql)
            with pytest.raises(E):
                q.adbc_statement.execute_update()


def test_unread_failure_blocks_commit(port):
    with connect(port, "", autocommit=False) as c:
        q = c.cursor()
        q.execute("SELECT EXP(id*IF(id>300,1000,0)) FROM bench WHERE id<600")
        q.close()
        with pytest.raises(E) as e:
            c.commit()
        assert e.value.status_code == INVALID
        try:
            c.rollback()
        except E:
            pass


def test_1615_after_a_procedure_started_never_replays_it(port):
    with official(port, autocommit=True) as r, r.cursor() as setup:
        setup.execute("DROP PROCEDURE IF EXISTS refused_call")
        setup.execute(
            "CREATE PROCEDURE refused_call() BEGIN SET @calls = @calls + 1; "
            "SIGNAL SQLSTATE 'HY000' SET MYSQL_ERRNO = 1615, MESSAGE_TEXT = 'synthetic'; END"
        )
        try:
            with connect(port) as c, c.cursor() as k:
                for prefix in ("", "  ", "/* select */ ", "-- comment\n", "# comment\n"):
                    k.execute("SET @calls = 0")
                    with pytest.raises(E) as err:
                        k.execute(prefix + "CALL refused_call()")
                    assert err.value.vendor_code == 1615
                    k.execute("SELECT CAST(@calls AS SIGNED)")
                    assert k.fetchone() == (1,)
        finally:
            setup.execute("DROP PROCEDURE refused_call")
