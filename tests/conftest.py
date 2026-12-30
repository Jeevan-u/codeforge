import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

TEST_DB_NAME = "codeforge_test"
ADMIN_DB_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL",
    "postgresql+psycopg://codeforge:codeforge@localhost:5434/postgres",
)
os.environ["DATABASE_URL"] = (
    f"postgresql+psycopg://codeforge:codeforge@localhost:5434/{TEST_DB_NAME}"
)

from fastapi.testclient import TestClient  # noqa: E402

from app.database import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.runner import DockerRunner  # noqa: E402
from app.seed import seed_problems  # noqa: E402


@pytest.fixture(scope="session")
def setup_test_database():
    admin_engine = create_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    admin_engine.dispose()

    command.upgrade(Config("alembic.ini"), "head")
    yield
    engine.dispose()
    admin_engine = create_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
    admin_engine.dispose()


@pytest.fixture(autouse=True)
def clean_state(setup_test_database):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE submissions, test_cases, problems RESTART IDENTITY CASCADE"))
    seed_problems()


@pytest.fixture
def client(setup_test_database) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def docker_runner():
    r = DockerRunner()
    r.ensure_image()
    return r
