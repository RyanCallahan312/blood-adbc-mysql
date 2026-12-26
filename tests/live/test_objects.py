"""What GetObjects and GetTableTypes say, against what the tables were made of."""

import adbc_driver_manager
import pytest
from conftest import connect, official

DDL = [
    "DROP DATABASE IF EXISTS browse_a",
    "DROP DATABASE IF EXISTS browse_b",
    "CREATE DATABASE browse_a",
    "CREATE DATABASE browse_b",
    "CREATE TABLE browse_a.parent (a INT, b INT, PRIMARY KEY (b, a))",
    "CREATE TABLE browse_a.child ("
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT 'the key', name VARCHAR(20) DEFAULT 'x', price DECIMAL(12,3) NOT NULL,"
    " x INT, y INT, twice INT GENERATED ALWAYS AS (x * 2) STORED, notes LONGTEXT, kind ENUM('unsigned','b'), at DATETIME(3), bits BIT(5),"
    " UNIQUE KEY one_name (name), CONSTRAINT to_parent FOREIGN KEY (y, x) REFERENCES browse_a.parent (b, a), CONSTRAINT dear CHECK (price > 0))",
    "CREATE VIEW browse_a.seen AS SELECT id FROM browse_a.child",
    "CREATE TABLE browse_b.child (z INT)",
]


@pytest.fixture(scope="module")
def browse(port):
    r = official(port, autocommit=True)
    k = r.cursor()
    for sql in DDL:
        k.execute(sql)
    yield port
    for sql in DDL[:2]:
        k.execute(sql)
    r.close()


def objects(port, **filters):
    with connect(port) as c:
        t = c.adbc_get_objects(**filters).read_all()
        t.validate(full=True)
        return t.to_pylist()


def test_each_depth_stops_where_it_says(browse):
    (a, b) = objects(browse, depth="catalogs", catalog_filter="browse%")
    assert a == {"catalog_name": "browse_a", "catalog_db_schemas": None} and b["catalog_name"] == "browse_b"
    (a, b) = objects(browse, depth="db_schemas", catalog_filter="browse%")
    assert a["catalog_db_schemas"] == [{"db_schema_name": "", "db_schema_tables": None}]
    (a, b) = objects(browse, depth="tables", catalog_filter="browse%")
    assert a["catalog_db_schemas"][0]["db_schema_tables"] == [
        {"table_name": n, "table_type": t, "table_columns": None, "table_constraints": None}
        for n, t in (("child", "BASE TABLE"), ("parent", "BASE TABLE"), ("seen", "VIEW"))
    ]
    assert [t["table_name"] for t in b["catalog_db_schemas"][0]["db_schema_tables"]] == ["child"]


def tables(port, **filters):
    return {
        (c["catalog_name"], t["table_name"]): t for c in objects(port, **filters) for s in c["catalog_db_schemas"] for t in s["db_schema_tables"]
    }


def test_filters(browse):
    a, b = "browse_a", "browse_b"
    assert set(tables(browse, depth="tables", catalog_filter="browse%", table_name_filter="c_ild")) == {(a, "child"), (b, "child")}
    assert set(tables(browse, depth="tables", catalog_filter=a, table_types_filter=["VIEW"])) == {(a, "seen")}
    assert set(tables(browse, depth="tables", catalog_filter=a, table_types_filter=["TABLE", "VIEW"])) == {(a, "child"), (a, "parent"), (a, "seen")}
    assert tables(browse, depth="tables", catalog_filter=a, table_name_filter="' OR 1=1 -- ") == {}
    assert objects(browse, catalog_filter="nowhere") == []
    assert [c["catalog_db_schemas"] for c in objects(browse, catalog_filter="browse%", db_schema_filter="public")] == [[], []]
    found = tables(browse, catalog_filter="browse%", column_name_filter="z")
    assert {k: [c["column_name"] for c in t["table_columns"]] for k, t in found.items()} == {
        (a, "child"): [],
        (a, "parent"): [],
        (a, "seen"): [],
        (b, "child"): ["z"],
    }


def test_columns(browse):
    child = tables(browse, catalog_filter="browse_a")["browse_a", "child"]
    got = {c["column_name"]: c for c in child["table_columns"]}
    assert [c["ordinal_position"] for c in child["table_columns"]] == list(range(1, 11))
    key = got["id"]
    assert key["remarks"] == "the key" and key["xdbc_type_name"] == "bigint unsigned" and key["xdbc_column_size"] == 20
    assert key["xdbc_is_autoincrement"] and key["xdbc_nullable"] == 0 and key["xdbc_is_nullable"] == "NO" and key["xdbc_num_prec_radix"] == 10
    name = got["name"]
    assert name["xdbc_column_def"] == "x" and name["xdbc_column_size"] == 20 and name["xdbc_char_octet_length"] == 80 and name["xdbc_nullable"] == 1
    assert name["xdbc_decimal_digits"] is None and name["xdbc_num_prec_radix"] is None and not name["xdbc_is_autoincrement"]
    assert got["price"]["xdbc_column_size"] == 12 and got["price"]["xdbc_decimal_digits"] == 3
    assert got["twice"]["xdbc_is_generatedcolumn"] and not got["x"]["xdbc_is_generatedcolumn"]
    assert got["notes"]["xdbc_column_size"] == 2**31 - 1
    assert got["kind"]["xdbc_type_name"] == "enum" and got["bits"]["xdbc_num_prec_radix"] == 2


def test_constraints(browse):
    found = tables(browse, catalog_filter="browse_a")
    got = {c["constraint_name"]: c for c in found["browse_a", "child"]["table_constraints"]}
    assert set(got) == {"PRIMARY", "one_name", "to_parent", "dear"}
    assert got["PRIMARY"]["constraint_type"] == "PRIMARY KEY" and got["PRIMARY"]["constraint_column_names"] == ["id"]
    assert got["one_name"]["constraint_type"] == "UNIQUE" and got["one_name"]["constraint_column_usage"] is None
    assert got["dear"]["constraint_type"] == "CHECK" and got["dear"]["constraint_column_names"] == []
    key = got["to_parent"]
    assert key["constraint_type"] == "FOREIGN KEY" and key["constraint_column_names"] == ["y", "x"]
    assert key["constraint_column_usage"] == [
        {"fk_catalog": "browse_a", "fk_db_schema": "", "fk_table": "parent", "fk_column_name": n} for n in ("b", "a")
    ]
    assert found["browse_a", "parent"]["table_constraints"][0]["constraint_column_names"] == ["b", "a"]
    assert found["browse_a", "seen"]["table_constraints"] == []


def test_everything_at_once(browse):
    """The whole server, INFORMATION_SCHEMA included."""
    found = tables(browse)
    assert ("information_schema", "TABLES") in found and ("mysql", "user") in found and ("browse_b", "child") in found
    r = official(browse)
    k = r.cursor()
    k.execute("SELECT COUNT(*) FROM information_schema.columns")
    assert sum(len(t["table_columns"]) for t in found.values()) == k.fetchone()[0]
    r.close()


def test_table_types_are_the_ones_in_use(browse):
    with connect(browse) as c:
        types = c.adbc_get_table_types()
    assert types == ["BASE TABLE", "SYSTEM VIEW", "VIEW"]
    assert {t["table_type"] for t in tables(browse, depth="tables").values()} == set(types)


def test_browsing_waits_for_an_open_result(browse):
    with connect(browse) as c, c.cursor() as k:
        k.execute("SELECT 1 UNION ALL SELECT 2")
        with pytest.raises(adbc_driver_manager.Error, match="still open"):
            c.adbc_get_objects(depth="catalogs")
        assert k.fetchall() == [(1,), (2,)]
        assert c.adbc_get_objects(depth="catalogs").read_all().num_rows > 0
