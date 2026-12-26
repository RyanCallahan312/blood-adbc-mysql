import dataclasses, functools, os
import pyarrow as pa, pyarrow.compute as pc
from pathlib import Path
from adbc_drivers_validation import model, quirks


EXACT = os.environ.get("DECIMALS") == "decimal128"


def mapped_type(t):
    """The driver's documented types: every integer is int64, FLOAT is float64, DECIMAL is too unless EXACT, times are in microseconds with no zone."""
    if isinstance(t, pa.BaseExtensionType):
        return mapped_type(t.storage_type)  # JSON is plain text
    if EXACT and pa.types.is_decimal(t):
        return pa.decimal128(t.precision, t.scale)
    if pa.types.is_integer(t) or pa.types.is_boolean(t):
        return pa.int64()
    if pa.types.is_floating(t) or pa.types.is_decimal(t):
        return pa.float64()
    if pa.types.is_timestamp(t):
        return pa.timestamp("us")
    if pa.types.is_time(t):
        return pa.time64("us")
    if t in (pa.large_string(), pa.string_view()):
        return pa.string()
    if t in (pa.large_binary(), pa.binary_view()) or pa.types.is_fixed_size_binary(t):
        return pa.binary()
    return t


def mapped_schema(s):
    return pa.schema([pa.field(f.name, mapped_type(f.type), True) for f in s])


def mapped_column(c, t):
    if isinstance(c.type, pa.BaseExtensionType):
        c = pa.chunked_array([x.storage for x in c.chunks], c.type.storage_type)
    if pa.types.is_float32(c.type):
        import numpy as np  # the decimal text, not the widened bits

        return pa.array(
            [None if v is None else float(np.format_float_scientific(np.float32(v), unique=True)) for v in c.to_pylist()], pa.float64()
        )
    if pa.types.is_decimal(c.type) and not EXACT:
        return pa.array([None if v is None else float(str(v)) for v in c.to_pylist()], pa.float64())
    if pa.types.is_timestamp(c.type):
        return pc.cast(c.cast(pa.timestamp(c.type.unit)), t, safe=True)
    return c.cast(t)


class Mapped(model.SelectQuery):
    def expected_schema(self):
        return mapped_schema(super().expected_schema())

    def catalog_schema(self):
        return mapped_schema(super().catalog_schema())

    def execute_schema(self):
        return mapped_schema(super().execute_schema())

    def expected_result(self):
        raw = model.SelectQuery(**{f.name: getattr(self, f.name) for f in dataclasses.fields(self)}).expected_result()
        s = mapped_schema(raw.schema)
        return pa.table([mapped_column(c, f.type) for c, f in zip(raw.columns, s)], schema=s)


SKIP = {
    "type/bind/uint64": "holds values over the Int64 maximum, which must be an error; tests/test_values.py checks that error",
    "type/select/uint64": "holds values over the Int64 maximum, which must be an error; tests/test_values.py checks that error",
    "type/literal/uint64": "holds values over the Int64 maximum, which must be an error; tests/test_values.py checks that error",
}

XFAIL = {
    **{
        f"type/bind/timestamptz_{u}": "a parameter with a time zone is refused: DATETIME has none to compare it with"
        for u in ("s", "ms", "us", "ns")
    },
    "type/bind/time_ns": "the values are finer than a microsecond, which MySQL can't hold; refused, not rounded",
    "type/bind/timestamp_ns": "the values are finer than a microsecond, which MySQL can't hold; refused, not rounded",
    "type/bind/float16": "half-precision parameters are not implemented",
}


class BloodQuirks(model.DriverQuirks):
    name = "mysql"
    driver = "adbc_driver_mysql"
    driver_name = "Blood ADBC driver for MySQL"
    vendor_name = "MySQL"
    vendor_version = os.environ.get("MYSQL_VERSION", "8.4.10")
    short_version = ".".join(vendor_version.split(".")[:2])
    features = model.DriverFeatures(
        connection_get_table_schema=True,
        connection_set_current_catalog=True,
        connection_transactions=True,
        get_objects=True,
        get_objects_constraints_check=True,
        get_objects_constraints_foreign=True,
        get_objects_constraints_primary=True,
        get_objects_constraints_unique=True,
        get_objects_tabletypes_filter=True,
        statement_bind=True,
        statement_bulk_ingest=False,
        statement_execute_schema=True,
        statement_get_parameter_schema=False,
        statement_prepare=True,
        statement_rows_affected=True,
        statement_rows_affected_ddl=True,
        current_catalog="db",
        current_schema="",
        secondary_catalog="secondary",
        secondary_catalog_schema="",
        supported_info_fields={},
        supported_xdbc_fields=[
            "xdbc_type_name",
            "xdbc_column_size",
            "xdbc_decimal_digits",
            "xdbc_num_prec_radix",
            "xdbc_nullable",
            "xdbc_column_def",
            "xdbc_char_octet_length",
            "xdbc_is_nullable",
            "xdbc_is_autoincrement",
            "xdbc_is_generatedcolumn",
        ],
        quirk_foundry=False,
    )
    setup = model.DriverSetup(database={"uri": model.FromEnv("MYSQL_DSN"), "adbc.mysql.decimals": "decimal128" if EXACT else "float64"}, connection={}, statement={})

    @property
    def queries_paths(self):
        return (Path(os.environ["VALIDATION_QUERIES"]),)

    @functools.cached_property
    def query_set(self):
        out = {}
        for name, query in super().query_set.queries.items():
            sub = query.query
            if isinstance(sub, model.SelectQuery) and name not in SKIP:
                sub = Mapped(**{f.name: getattr(sub, f.name) for f in dataclasses.fields(sub)})
            meta = list(query.metadata_paths or [])
            if name in SKIP:
                meta.insert(0, {"skip": SKIP[name]})
            if name in XFAIL:
                meta.insert(0, {"tags": {"broken-driver": XFAIL[name]}})
            out[name] = model.Query(name=name, query=sub, metadata_paths=meta)
        return model.QuerySet(queries=out)

    def bind_parameter(self, index):
        return "?"

    def is_table_not_found(self, table_name, error):
        # The driver withholds the table's name, so only the condition can be checked.
        return "table does not exist" in str(error).lower()

    def query_override(self, context, default):
        if context == "TestStatement.sample_table":
            return "CREATE TABLE `sample_table` (id INT, value TEXT)"
        if context == "TestConnection.test_get_table_schema_catalog":
            return default.replace("VARCHAR", "VARCHAR(255)")
        return super().query_override(context, default)

    def quote_one_identifier(self, identifier):
        return "`" + identifier.replace("`", "``") + "`"

    @property
    def sample_ddl_constraints(self):
        return [
            "CREATE TABLE constraint_primary (a INT PRIMARY KEY, b INT)",
            "CREATE TABLE constraint_primary_multi (a INT, b INT, PRIMARY KEY (b, a))",
            "CREATE TABLE constraint_primary_multi2 (a INT, b INT, PRIMARY KEY (a, b))",
            "CREATE TABLE constraint_foreign (a INT, b INT, FOREIGN KEY (b) REFERENCES constraint_primary (a))",
            "CREATE TABLE constraint_foreign_multi (a INT, b INT, c INT, FOREIGN KEY (c, b) REFERENCES constraint_primary_multi2 (a, b))",
            "CREATE TABLE constraint_unique (a INT UNIQUE, b INT, c INT, UNIQUE (c, b))",
            "CREATE TABLE constraint_check (a INT CHECK (a > 0), b INT, CHECK (a > b))",
        ]

    def split_statement(self, statement):
        return quirks.split_statement(statement)

    def qualify_temp_table(self, _cursor, name):
        return [name]


@functools.cache
def get_quirks():
    return BloodQuirks()
