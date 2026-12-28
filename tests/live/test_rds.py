"""The roots built in for RDS. RDS_DRIVER is from rds.sh: it has the test server's in place of Amazon's."""

import os

import adbc_driver_manager
import adbc_driver_manager.dbapi as dbapi
import pytest
from conftest import CA, LIB, PW

E = adbc_driver_manager.Error
ENDPOINT = "tls_server_name=db.abc123.us-east-1.rds.amazonaws.com"


def go(port, lib, q):
    with dbapi.connect(driver=lib, db_kwargs=dict(uri=f"mysql://root:{PW}@localhost:{port}/fixture?{q}"), autocommit=True) as c, c.cursor() as k:
        k.execute("SHOW STATUS LIKE 'Ssl_version'")
        assert k.fetchone()[1] == "TLSv1.3"


def test_an_rds_endpoint_needs_no_file(port):
    go(port, os.environ["RDS_DRIVER"], ENDPOINT)
    with pytest.raises(E, match="NameMismatch"):
        go(port, os.environ["RDS_DRIVER"], ENDPOINT.replace("db.", "another."))


def test_the_built_in_roots_are_for_rds_names_only(port):
    with pytest.raises(E, match="UnknownIssuer"):
        go(port, os.environ["RDS_DRIVER"], "")  # as localhost, which this certificate also names


def test_amazons_roots_refuse_anyone_else(port):
    with pytest.raises(E, match="UnknownIssuer"):
        go(port, LIB, ENDPOINT)
    go(port, LIB, ENDPOINT + f"&tls_ca_file={CA}")  # a file replaces them
