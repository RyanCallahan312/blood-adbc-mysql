import os
import adbc_drivers_validation.tests.conftest, pytest
from adbc_drivers_validation.tests.conftest import (
    conn,
    conn_factory,
    db_kwargs,
    manual_test,
    noci,
    pytest_collection_modifyitems,
    pytest_addoption,
)  # noqa
from . import blood


@pytest.fixture(scope="session")
def driver(request):
    return blood.get_quirks()


@pytest.fixture(scope="session")
def driver_path(driver):
    return os.environ["ADBC_DRIVER"]
