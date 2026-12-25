import pytest

from hoopstats.config import Settings
from hoopstats.db import open_db


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def conn(settings):
    c = open_db(settings.data_dir)
    yield c
    c.close()


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app

    with TestClient(create_app(settings)) as c:
        yield c
