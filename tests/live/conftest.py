"""One MySQL server at a time, as compose.yml starts it. run.sh sets the environment."""

import os
import pathlib
import sys

import adbc_driver_manager.dbapi as dbapi
import mysql.connector
import pytest

ROOT = pathlib.Path(__file__).resolve().parent
LIB = os.environ.get("ADBC_DRIVER") or str(
    ROOT.parents[1] / "build" / f"libadbc_driver_mysql.{'dylib' if sys.platform == 'darwin' else 'so'}"
)
CA = str(ROOT / "certs/ca.pem")
PW = "synthetic-root"
VERSION = os.environ.get("MYSQL_VERSION", "8.4.10")
PORT = int(os.environ.get("MYSQL_PORT", "33060"))
RELAY_PORT = int(os.environ.get("MYSQL_RELAY_PORT", "33070"))


def uri(port, q="", user="root", pw=PW, host="localhost", db="fixture"):
    return f"mysql://{user}:{pw}@{host}:{port}/{db}?tls_ca_file={CA}" + (("&" + q) if q else "")


def connect(port, q="", autocommit=True, **kw):
    return dbapi.connect(driver=LIB, db_kwargs=dict(uri=uri(port, q), **kw), autocommit=autocommit)


def official(port, **kw):
    """Connector/Python, the reference to compare with."""
    options = dict(host="127.0.0.1", port=port, user="root", password=PW, database="fixture", use_pure=True, ssl_disabled=False)
    return mysql.connector.connect(**(options | kw))


def seed(port, rows):
    """Fills `bench` with synthetic rows, unless it already has exactly that many."""
    r = official(port, autocommit=True)
    k = r.cursor()
    k.execute(
        "CREATE TABLE IF NOT EXISTS bench(id BIGINT PRIMARY KEY, k1 INT NOT NULL, k2 INT, flag TINYINT, f1 FLOAT, f2 FLOAT,"
        " d1 DOUBLE, d2 DOUBLE, n1 DECIMAL(18,6), name VARCHAR(80), code CHAR(8), day DATE, at DATETIME)"
    )
    k.execute("SELECT COUNT(*) FROM bench")
    if k.fetchone()[0] != rows:
        k.execute("TRUNCATE bench")
        k.execute("SET cte_max_recursion_depth = 100000000")
        k.execute(
            f"INSERT INTO bench WITH RECURSIVE s AS (SELECT 1 n UNION ALL SELECT n + 1 FROM s WHERE n < {int(rows)})"
            " SELECT n, n * 7919 % 1000003, n * 31 % 5003, n % 2, RAND(n) * 1000, IF(n % 10 = 0, NULL, RAND(n)),"
            " RAND(n) * 1000000, RAND(n) / 3, RAND(n) * 100000, CONCAT('synthetic item number ', n), LPAD(HEX(n), 8, '0'),"
            " '2024-01-01' + INTERVAL n % 700 DAY, '2024-01-01' + INTERVAL n SECOND FROM s"
        )
    r.close()


@pytest.fixture(scope="session")
def port():
    seed(PORT, 60000)
    return PORT


@pytest.fixture
def conn(port):
    with connect(port) as c:
        yield c


@pytest.fixture
def cur(conn):
    with conn.cursor() as k:
        yield k
