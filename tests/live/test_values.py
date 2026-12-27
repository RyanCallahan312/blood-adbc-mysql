import datetime as dt, decimal, struct, random
import pyarrow as pa, pytest
from conftest import VERSION, connect, official
import adbc_driver_manager

US = dt.timedelta(microseconds=1)
EPOCH = dt.datetime(1970, 1, 1)


def bits(x):
    return None if x is None else struct.pack("<d", x)


COLS = [
    ("id", "INT PRIMARY KEY"),
    ("ti", "TINYINT"),
    ("tu", "TINYINT UNSIGNED"),
    ("b1", "BOOL"),
    ("si", "SMALLINT"),
    ("su", "SMALLINT UNSIGNED"),
    ("mi", "MEDIUMINT"),
    ("mu", "MEDIUMINT UNSIGNED"),
    ("ii", "INT"),
    ("iu", "INT UNSIGNED"),
    ("bi", "BIGINT"),
    ("bu", "BIGINT UNSIGNED"),
    ("zf", "INT ZEROFILL"),
    ("y", "YEAR"),
    ("f", "FLOAT"),
    ("f2", "FLOAT(12,3)"),
    ("d", "DOUBLE"),
    ("d2", "DOUBLE(20,3)"),
    ("n", "DECIMAL(30,10)"),
    ("n0", "DECIMAL(10,0)"),
    ("n65", "DECIMAL(65,30)"),
    ("c", "CHAR(20)"),
    ("vc", "VARCHAR(200)"),
    ("tt", "TINYTEXT"),
    ("tx", "TEXT"),
    ("mt", "MEDIUMTEXT"),
    ("lt", "LONGTEXT"),
    ("l1", "VARCHAR(50) CHARACTER SET latin1"),
    ("en", "ENUM('a','bé','c')"),
    ("st", "SET('x','y','z')"),
    ("js", "JSON"),
    ("bn", "BINARY(4)"),
    ("vb", "VARBINARY(50)"),
    ("tb", "TINYBLOB"),
    ("bb", "BLOB"),
    ("mb", "MEDIUMBLOB"),
    ("lb", "LONGBLOB"),
    ("bt", "BIT(17)"),
    ("da", "DATE"),
    ("dm", "DATETIME"),
    ("d3", "DATETIME(3)"),
    ("d6", "DATETIME(6)"),
    ("ts", "TIMESTAMP NULL"),
    ("t6", "TIMESTAMP(6) NULL"),
    ("tm", "TIME"),
    ("tm6", "TIME(6)"),
]


def rows():
    r = random.Random(7)
    out = []
    lo = dict(ti=-128, si=-32768, mi=-8388608, ii=-(2**31), bi=-(2**63))
    hi = dict(
        ti=127,
        tu=255,
        b1=1,
        si=32767,
        su=65535,
        mi=8388607,
        mu=16777215,
        ii=2**31 - 1,
        iu=2**32 - 1,
        bi=2**63 - 1,
        bu=2**63 - 1,
        zf=2**32 - 1,
        y=2155,
    )
    texts = ["", "a", "héllo", "日本語", "😀 emoji", "back\\slash ' \" %", "tab\tnl\n", "x" * 200]

    def f32(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]

    for i in range(3000):
        row = {"id": i}
        for name, _ in COLS[1:]:
            if i % 11 == 3 or (i == 0):
                row[name] = None
                continue
            edge = i in (1, 2)
            if name in hi:
                L = lo.get(name, 1901 if name == "y" else 0)
                row[name] = L if i == 1 else hi[name] if i == 2 else r.randint(L, hi[name])
            elif name == "f":
                row[name] = [0.1, -3.4028234e38, 1.17549435e-38][i % 3] if i < 30 else f32(r.uniform(-1, 1) * 10 ** r.randint(-30, 30))
            elif name == "f2":
                row[name] = round(r.uniform(-1e6, 1e6), 3)
            elif name == "d":
                row[name] = (
                    [0.1, -1.7976931348623157e308, 2.2250738585072014e-308][i % 3]
                    if i < 30
                    else r.uniform(-1, 1) * 10 ** r.randint(-300, 300)
                )
            elif name == "d2":
                row[name] = r.uniform(-1e12, 1e12)
            elif name == "n":
                row[name] = decimal.Decimal(r.randint(-(10**29), 10**29)).scaleb(-10)
            elif name == "n0":
                row[name] = decimal.Decimal(r.randint(-(10**10) + 1, 10**10 - 1))
            elif name == "n65":
                row[name] = decimal.Decimal(r.randint(-(10**27), 10**27)).scaleb(-20)
            elif name in ("c", "vc", "tt", "tx", "mt", "lt"):
                row[name] = r.choice(texts[:7] if name == "c" else texts)
            elif name == "l1":
                row[name] = r.choice(["", "a", "héllo"])
            elif name == "en":
                row[name] = r.choice(["a", "bé", "c"])
            elif name == "st":
                row[name] = r.choice(["", "x", "x,z", "x,y,z"])
            elif name == "js":
                row[name] = r.choice(['{"a": 1, "k": "é"}', "[1, 2.5, null]", '"s"', "null"])
            elif name == "bt":
                row[name] = r.getrandbits(17)
            elif name == "bn":
                row[name] = r.randbytes(4)
            elif name in ("vb", "tb", "bb", "mb", "lb"):
                row[name] = r.randbytes(r.randint(0, 50))
            elif name == "da":
                row[name] = (
                    dt.date(1000, 1, 1) if i == 1 else dt.date(9999, 12, 31) if i == 2 else dt.date.fromordinal(r.randint(365243, 3652059))
                )
            elif name in ("dm", "d3", "d6"):
                v = (
                    dt.datetime(1000, 1, 1)
                    if i == 1
                    else dt.datetime(9999, 12, 31, 23, 59, 59)
                    if i == 2
                    else dt.datetime(1000, 1, 1) + dt.timedelta(seconds=r.randint(0, 283996800000), microseconds=r.randint(0, 999999))
                )
                row[name] = (
                    v.replace(microsecond=0) if name == "dm" else v.replace(microsecond=v.microsecond // 1000 * 1000) if name == "d3" else v
                )
            elif name in ("ts", "t6"):
                v = dt.datetime(1971, 1, 1) + dt.timedelta(seconds=r.randint(0, 2000000000), microseconds=r.randint(0, 999999))
                row[name] = v.replace(microsecond=0) if name == "ts" else v
            elif name in ("tm", "tm6"):
                row[name] = dt.timedelta(seconds=r.randint(0, 86399), microseconds=0 if name == "tm" else r.randint(0, 999999))
        out.append(row)
    return out


@pytest.fixture(scope="session")
def table(port):
    c = official(port)
    k = c.cursor()
    k.execute("SET time_zone='+00:00', sql_mode=''")
    k.execute("DROP TABLE IF EXISTS every")
    k.execute("CREATE TABLE every (" + ", ".join(f"{n} {t}" for n, t in COLS) + ") CHARACTER SET utf8mb4")
    k.executemany("INSERT INTO every VALUES (" + ",".join(["%s"] * len(COLS)) + ")", [tuple(r[n] for n, _ in COLS) for r in rows()])
    c.commit()
    c.close()
    return port


def norm(name, v):
    if v is None:
        return None
    if isinstance(v, (bytearray, memoryview)):
        v = bytes(v)
    if isinstance(v, decimal.Decimal):
        return bits(float(str(v)))
    if isinstance(v, float):
        return bits(v)
    if isinstance(v, dt.datetime):
        return (v - EPOCH) // US
    if isinstance(v, dt.date):
        return (v - dt.date(1970, 1, 1)).days
    if isinstance(v, dt.timedelta):
        return v // US
    if isinstance(v, (set, frozenset)):
        return ",".join(x for x in "xyz" if x in v)
    return v


def arrow_values(col):
    t = col.type
    if t == pa.float64():
        return [bits(x) for x in col.to_pylist()]
    if pa.types.is_timestamp(t) or pa.types.is_time(t):
        return col.cast(pa.int64()).to_pylist()
    if t == pa.date32():
        return col.cast(pa.int32()).to_pylist()
    return col.to_pylist()


def expected_type(n):
    if n in ("f", "f2", "d", "d2", "n", "n0", "n65"):
        return pa.float64()
    if n in ("bn", "vb", "tb", "bb", "mb", "lb", "bt"):
        return pa.binary()
    if n == "da":
        return pa.date32()
    if n in ("dm", "d3", "d6", "ts", "t6"):
        return pa.timestamp("us")
    if n in ("tm", "tm6"):
        return pa.time64("us")
    if n in ("c", "vc", "tt", "tx", "mt", "lt", "l1", "en", "st", "js"):
        return pa.string()
    return pa.int64()


@pytest.mark.parametrize("q", ["", "compression=zlib", "compression=zstd"])
def test_every_type_matches_connector_python(table, q):
    with connect(table, q) as c, c.cursor() as k:
        k.execute("SET time_zone='+00:00'")
        k.execute("SELECT * FROM every ORDER BY id")
        got = k.fetch_arrow_table()
        got.validate(full=True)
    r = official(table)
    rk = r.cursor()
    rk.execute("SET time_zone='+00:00'")
    rk.execute("SELECT * FROM every ORDER BY id")
    want = rk.fetchall()
    r.close()
    assert got.num_rows == len(want) == 3000
    for i, (n, _) in enumerate(COLS):
        assert got.schema.field(n).type == expected_type(n), n
        w = [norm(n, x[i]) for x in want]
        g = arrow_values(got.column(n))
        if n == "bt":
            g = [None if x is None else int.from_bytes(x, "big") for x in g]
        bad = [(a, b) for a, b in zip(g, w) if a != b]
        assert not bad, (n, len(bad), bad[:3])


def test_float_and_double_expressions(table):
    exprs = [
        "f",
        "f2",
        "f*3",
        "f2*3",
        "f+d",
        "-f",
        "ABS(f)",
        "MAX(f) OVER ()",
        "SUM(f) OVER (ORDER BY id)",
        "AVG(f2) OVER (ORDER BY id)",
        "SUM(f2) OVER ()",
        "ROUND(f2,1)",
        "IF(id%2,f,f2)",
        "COALESCE(f,0)",
        "CAST(f AS DOUBLE)",
        "CAST(f2 AS DOUBLE)",
        "d2",
        "d2/3",
        "f/3",
        "SQRT(ABS(f2))",
        "CAST(f2 AS DECIMAL(20,5))",
        "n*f",
        "IFNULL(f,1)",
        "GREATEST(f,0)",
        "CASE WHEN id>5 THEN f END",
        "(SELECT MIN(f) FROM every)",
        "CAST(LEAST(GREATEST(d,-1e30),1e30) AS FLOAT)",
    ]
    sql = "SELECT " + ", ".join(f"{e} c{i}" for i, e in enumerate(exprs)) + " FROM every ORDER BY id"
    with connect(table) as c, c.cursor() as k:
        k.execute(sql)
        got = k.fetch_arrow_table()
    r = official(table)
    b = r.cursor(prepared=True)
    b.execute(sql)
    binary = b.fetchall()
    kinds = [x[1] for x in b.description]
    b.close()
    # the text MySQL prints, undecoded
    t = r.cursor(raw=True)
    t.execute(sql)
    text = t.fetchall()
    r.close()
    for i, e in enumerate(exprs):
        g = [bits(x) for x in got.column(i).to_pylist()]
        if kinds[i] == 5:
            w = [bits(x[i]) for x in binary]  # DOUBLE: bit-exact
        else:
            w = [None if x[i] is None else bits(float(x[i])) for x in text]  # FLOAT, DECIMAL: as printed
        bad = [(struct.unpack("<d", a)[0], struct.unpack("<d", z)[0]) for a, z in zip(g, w) if a != z and a is not None and z is not None]
        assert g == w, (e, kinds[i], len(bad), bad[:3])


def test_order_and_batches(conn, cur):
    for n in (0, 1, 9999, 10000, 10001, 20000):
        cur.execute(
            f"with recursive s as (select 1 n union all select n+1 from s where n<{max(n, 1)}) select /*+ SET_VAR(cte_max_recursion_depth=100000) */ n from s where n<={n} order by n desc"
        )
        b = list(cur.fetch_record_batch())
        assert [x.num_rows for x in b] == [10000] * (n // 10000) + ([n % 10000] if n % 10000 else [])
        assert [v for x in b for v in x.column(0).to_pylist()] == list(range(n, 0, -1))


def test_empty_schema(table):
    with connect(table) as c, c.cursor() as k:
        k.execute("SELECT * FROM every WHERE 1=0")
        t = k.fetch_arrow_table()
        assert t.num_rows == 0
        for n, _ in COLS:
            assert t.schema.field(n).type == expected_type(n)
        assert k.adbc_execute_schema("SELECT * FROM every") == t.schema


def test_unsigned_overflow(port):
    with connect(port) as c, c.cursor() as k:
        k.execute("SELECT 9223372036854775807+0, CAST(9223372036854775807 AS UNSIGNED)")
        assert k.fetchone() == (2**63 - 1, 2**63 - 1)
        with pytest.raises(adbc_driver_manager.Error, match="does not fit"):
            k.execute("SELECT CAST(9223372036854775808 AS UNSIGNED)")
            k.fetchall()


def test_zero_dates(port):
    r = official(port)
    k = r.cursor()
    k.execute("SET sql_mode=''")
    k.execute("DROP TABLE IF EXISTS zd")
    k.execute("CREATE TABLE zd(id INT,d DATE,t DATETIME(6))")
    k.execute(
        "INSERT INTO zd VALUES(1,'2024-01-01','2024-01-01'),(2,'0000-00-00','0000-00-00'),(3,'2024-00-10','2024-02-00'),(4,NULL,NULL)"
    )
    r.commit()
    r.close()
    with connect(port) as c, c.cursor() as q:
        with pytest.raises(adbc_driver_manager.Error, match="not on the calendar"):
            q.execute("SELECT * FROM zd ORDER BY id")
            q.fetchall()
        with pytest.raises(adbc_driver_manager.Error, match="unusable"):
            q.execute("SELECT 1")
    with connect(port, "", **{"adbc.mysql.invalid_dates": "null"}) as c, c.cursor() as q:
        q.execute("SELECT d,t FROM zd ORDER BY id")
        assert q.fetchall() == [(dt.date(2024, 1, 1), dt.datetime(2024, 1, 1)), (None, None), (None, None), (None, None)]


def test_time_range(port):
    with connect(port) as c, c.cursor() as k:
        for v in ("TIME'-00:00:01'", "TIME'24:00:00'"):
            with connect(port) as c2, c2.cursor() as k2:
                with pytest.raises(adbc_driver_manager.Error, match="TIME"):
                    k2.execute("SELECT " + v)
                    k2.fetchall()


@pytest.mark.parametrize("q", ["", "compression=zlib", "compression=zstd"])
def test_big_rows(port, q):
    with connect(port, q) as c, c.cursor() as k:
        for n in (0xFFFFFF - 10, 0xFFFFFF - 5, 0xFFFFFF - 4, 0xFFFFFF, 0x1000000, 0x2000000 + 5):
            k.execute("SELECT REPEAT('a',?) v, 7 z, ? n", parameters=(n, n))
            v, z, m = k.fetchone()
            assert len(v) == n == m and z == 7 and v.count("a") == n


def test_big_parameter(port):
    with connect(port) as c, c.cursor() as k:
        s = "é" * (9 * 1024 * 1024)
        k.execute("SELECT LENGTH(?), MD5(?)", parameters=(s, s))
        import hashlib

        assert k.fetchone() == (len(s) * 2, hashlib.md5(s.encode()).hexdigest())


def test_params(port):
    vals = (
        "it's",
        "\\' OR 1=1 -- ",
        '"',
        "\0nul",
        "日本",
        2**63 - 1,
        -(2**63),
        0,
        1.5,
        None,
        b"\x00\xff",
        dt.date(2024, 2, 29),
        dt.datetime(2024, 2, 29, 23, 59, 59, 999999),
        dt.datetime(1000, 1, 1),
    )
    for mode in ("''", "'NO_BACKSLASH_ESCAPES'", "'ANSI_QUOTES,NO_BACKSLASH_ESCAPES'"):
        with connect(port) as c, c.cursor() as k:
            k.execute(f"SET sql_mode={mode}")
            for v in vals:
                if isinstance(v, bytes):
                    k.execute("SELECT x'00ff' = ? AS same, HEX(?) v, x'00ff'", parameters=(v, v))
                    assert k.fetchone() == (1, "00FF", v)
                    continue
                k.execute("SELECT ? = ? AS same, ? AS v", parameters=(v, v, v))
                same, out = k.fetchone()
                if v is None:
                    assert same is None and out is None
                elif isinstance(v, dt.datetime):
                    assert same == 1 and out in (v, v.isoformat(" "))
                elif isinstance(v, dt.date):
                    assert same == 1 and str(out)[:10] == str(v)
                else:
                    assert same == 1 and (out == v or out == v.encode() if isinstance(v, str) else out == v), (v, out)
            with pytest.raises(adbc_driver_manager.Error):
                k.execute("SELECT ?", parameters=(1, 2))
            k.execute("SELECT 1")
            assert k.fetchone() == (1,)


def test_wide(port):
    r = official(port)
    k = r.cursor()
    k.execute("DROP TABLE IF EXISTS wide")
    k.execute("CREATE TABLE wide(" + ",".join(f"c{i} INT" for i in range(1000)) + ")")
    k.execute("INSERT INTO wide VALUES(" + ",".join("NULL" if i % 7 == 0 else str(i) for i in range(1000)) + ")")
    r.commit()
    r.close()
    with connect(port) as c, c.cursor() as q:
        q.execute("SELECT * FROM wide")
        assert q.fetchone() == tuple(None if i % 7 == 0 else i for i in range(1000))


def test_null_type(cur):
    cur.execute("SELECT NULL a, 1 b UNION ALL SELECT NULL, 2")
    t = cur.fetch_arrow_table()
    assert t.column(0).to_pylist() == [None, None] and t.column(1).to_pylist() == [1, 2]


def test_streamed_parameters_keep_batch_order(cur):
    cur.execute("CREATE TEMPORARY TABLE parts (id INT AUTO_INCREMENT PRIMARY KEY, v TEXT, b BLOB)")
    values = ["first " * 12, None, "third", "fourth " * 10, ""]
    binary = [b"a", b"b" * 80, b"", None, b"end"]
    rows = pa.table({"v": values, "b": binary})
    stmt = cur.adbc_statement
    stmt.set_sql_query("INSERT INTO parts (v, b) VALUES (?, ?)")
    stmt.bind_stream(rows.to_reader(max_chunksize=2).__arrow_c_stream__())
    assert stmt.execute_update() == len(values)
    cur.execute("SELECT v, b FROM parts ORDER BY id")
    assert cur.fetchall() == list(zip(values, binary))


def test_string_like_params(port):
    long = "héllo wörld, well past twelve bytes"
    with connect(port) as c, c.cursor() as k:
        for t in (
            pa.string(),
            pa.large_string(),
            pa.string_view(),
            pa.dictionary(pa.int8(), pa.string()),
            pa.dictionary(pa.uint32(), pa.large_string()),
        ):
            for v in ("", "short", long, None):
                a = (
                    pa.array(["x" * 30, v], pa.string()).cast(t)
                    if not pa.types.is_dictionary(t)
                    else pa.array(["x" * 30, v]).dictionary_encode().cast(t)
                )
                b = pa.record_batch([a], ["p"]).slice(1, 1)
                k.adbc_statement.set_sql_query("SELECT ? p")
                k.adbc_statement.bind(b)
                h, _ = k.adbc_statement.execute_query()
                got = pa.RecordBatchReader._import_from_c(h.address).read_all()
                assert got.column(0).to_pylist() == [v], (t, v)


def test_time_params(port):
    US = dt.timedelta(microseconds=1)
    with connect(port) as c, c.cursor() as k:
        for v in (dt.time(0, 0), dt.time(23, 59, 59, 999999), dt.time(1, 2, 3, 4)):
            k.execute("SELECT ? = TIME'%s', CAST(? AS TIME(6))" % v.isoformat(timespec="microseconds"), parameters=(v, v))
            assert k.fetchone() == (1, v)


def test_info(port):
    with connect(port) as c:
        i = c.adbc_get_info()
        assert i["vendor_name"] == "MySQL" and i["vendor_version"] == VERSION and i["driver_adbc_version"] == 1001000 and i["driver_name"]


EXACT = {"adbc.mysql.decimals": "decimal128"}


def test_exact_decimals(table):
    with connect(table, "", **EXACT) as c, c.cursor() as k:
        k.execute("SELECT id, n, n0, n65, n * 3 p, SUM(n) OVER () s, -n0 m, AVG(n0) OVER () a FROM every ORDER BY id")
        got = k.fetch_arrow_table()
        got.validate(full=True)
    kinds = [str(got.schema.field(i).type) for i in range(1, 8)]
    assert kinds[:3] == ["decimal128(30, 10)", "decimal128(10, 0)", "decimal128(38, 30)"], kinds
    r = official(table)
    k = r.cursor()
    k.execute("SELECT id, n, n0, n65, n * 3 p, SUM(n) OVER () s, -n0 m, AVG(n0) OVER () a FROM every ORDER BY id")
    want = k.fetchall()
    r.close()
    assert [tuple(row.values()) for row in got.to_pylist()] == want
    with connect(table, "", **EXACT) as c, c.cursor() as k:
        assert k.adbc_execute_schema("SELECT * FROM every").field("n").type == pa.decimal128(30, 10)


def test_exact_decimals_past_38_digits(port):
    with connect(port, "", **EXACT) as c, c.cursor() as k:
        k.execute("SELECT CAST(? AS DECIMAL(65,0)) v", parameters=("9" * 38,))
        assert k.fetchone() == (decimal.Decimal("9" * 38),)
        k.execute("SELECT CAST(? AS DECIMAL(65,0)) v", parameters=("1" + "0" * 38,))
        with pytest.raises(adbc_driver_manager.Error, match="more digits"):
            k.fetchall()


def test_decimal_option(port):
    with connect(port) as c, c.cursor() as k:
        k.adbc_statement.set_options(**EXACT)
        k.execute("SELECT 1.50 v")
        assert k.fetchone() == (decimal.Decimal("1.50"),)
        with pytest.raises(adbc_driver_manager.Error, match="float64"):
            k.adbc_statement.set_options(**{"adbc.mysql.decimals": "exact"})


def test_decimal_params(port):
    values = ["0", "0.00", "-1.50", "123456789012345678.901234567890", "9" * 38, "-0." + "0" * 29 + "1", "1E+5"]
    with connect(port, "", **EXACT) as c, c.cursor() as k:
        for v in map(decimal.Decimal, values):
            k.execute("SELECT CAST(? AS DECIMAL(65,30)) = CAST('%s' AS DECIMAL(65,30))" % format(v, "f"), parameters=(v,))
            assert k.fetchone() == (1,), v
        # As a number, not as text: MySQL would compare text with a DECIMAL as two doubles.
        k.execute("SELECT 12345678901234567891 = ?", parameters=(decimal.Decimal("12345678901234567890"),))
        assert k.fetchone() == (0,)
        with pytest.raises(adbc_driver_manager.Error, match="more places"):
            k.execute("SELECT ?", parameters=(decimal.Decimal("0." + "0" * 30 + "1"),))
