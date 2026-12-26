import adbc_drivers_validation.tests.statement
from adbc_drivers_validation.tests.statement import TestStatement  # noqa
from . import blood


def pytest_generate_tests(metafunc):
    return adbc_drivers_validation.tests.statement.generate_tests([blood.get_quirks()], metafunc)
