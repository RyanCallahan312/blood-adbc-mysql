import adbc_drivers_validation.tests.connection
from adbc_drivers_validation.tests.connection import TestConnection  # noqa
from . import blood


def pytest_generate_tests(metafunc):
    return adbc_drivers_validation.tests.connection.generate_tests([blood.get_quirks()], metafunc)
