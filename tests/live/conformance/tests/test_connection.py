import secrets

import adbc_drivers_validation.tests.connection
import pytest
from . import blood


class TestConnection(adbc_drivers_validation.tests.connection.TestConnection):
    @pytest.fixture(scope="class")
    @classmethod
    def get_objects_table(cls, driver, conn):
        """The suite's table, made with SQL because the driver has no bulk ingest."""
        name = f"getobjects{secrets.token_hex(8)}"
        with conn.cursor() as cursor:
            cursor.execute(f"CREATE TABLE `{name}` (ints INT, strs TEXT)")
            cursor.execute(f"INSERT INTO `{name}` VALUES (1, NULL), (NULL, 'foo'), (42, 'spam')")
        yield driver.features.current_catalog, driver.features.current_schema, name
        with conn.cursor() as cursor:
            cursor.execute(f"DROP TABLE `{name}`")


def pytest_generate_tests(metafunc):
    return adbc_drivers_validation.tests.connection.generate_tests([blood.get_quirks()], metafunc)
