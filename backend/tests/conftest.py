from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.config import get_settings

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
