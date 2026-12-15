"""Integration test fixtures backed by a real Postgres+pgvector database."""

import os
from collections.abc import Generator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import parse_env_file, resolve_default_env_file


def _resolve_test_database_url() -> str | None:
    direct = os.environ.get("DATABASE_URL")
    if direct:
        return direct
    env_file = resolve_default_env_file()
    if env_file is not None:
        return parse_env_file(env_file).get("DATABASE_URL")
    return None


@pytest.fixture(scope="session")
def db_session_factory() -> sessionmaker[Session]:
    """Provide a session factory connected to DATABASE_URL (after alembic upgrade head)."""
    database_url = _resolve_test_database_url()
    if not database_url:
        pytest.fail(
            "Set DATABASE_URL (in shell or .env) to run integration tests "
            "against Postgres+pgvector."
        )

    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db_session(db_session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield a transactional session that rolls back after each test."""
    session = db_session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
