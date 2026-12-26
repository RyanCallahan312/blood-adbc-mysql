import adbc_drivers_validation.tests.ingest
from adbc_drivers_validation.tests.ingest import TestIngest  # noqa
from . import blood


def pytest_generate_tests(metafunc):
    return adbc_drivers_validation.tests.ingest.generate_tests([blood.get_quirks()], metafunc)
