import adbc_drivers_validation.tests.query
from adbc_drivers_validation.tests.query import TestQuery  # noqa
from . import blood


def pytest_generate_tests(metafunc):
    return adbc_drivers_validation.tests.query.generate_tests([blood.get_quirks()], metafunc)
