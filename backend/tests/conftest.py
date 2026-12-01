import os
import tempfile
from pathlib import Path

# the app must never stop at the recorder password prompt during tests
# a fresh empty folder per run, so the path can never exist
os.environ["RECORDER_KEYSTORE"] = str(Path(tempfile.mkdtemp(prefix="campus-lab-tests-")) / "no-recorder.json")

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.main import app

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = get_settings().test_database_url
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set, run scripts/create_db.py first")
    # never run destructive migrations against a non-test database
    if not make_url(url).database.endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must point to a database whose name ends in _test")
    return url


@pytest.fixture(scope="session")
def alembic_config(test_db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    return cfg


@pytest.fixture(scope="session")
def engine(alembic_config: Config, test_db_url: str):
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    engine = create_engine(test_db_url)
    yield engine
    engine.dispose()
    command.downgrade(alembic_config, "base")


@pytest.fixture
def conn(engine):
    # each test runs in a transaction that is rolled back afterwards
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def db_session(conn):
    # commits inside the app become savepoints, so the rollback still undoes them
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    yield session
    session.close()


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class BrokenSession:
    """stands in for a database that cannot be reached"""

    def _fail(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    scalar = scalars = execute = commit = _fail


@pytest.fixture
def broken_db_client():
    app.dependency_overrides[get_db] = lambda: BrokenSession()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
