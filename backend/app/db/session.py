"""Database engine and session factory helpers."""

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, sessionmaker


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
    ssl_require: bool = False,
) -> Engine:
    """Create a synchronous SQLAlchemy engine with pre-ping, small pool, and optional SSL."""
    connect_args: dict[str, object] = {}
    if ssl_require and "sslmode=" not in database_url:
        connect_args["sslmode"] = "require"

    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        connect_args=connect_args,
        future=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _is_dropped_connection_error(exc: DBAPIError) -> bool:
    if isinstance(exc, OperationalError) or getattr(exc, "connection_invalidated", False):
        return True
    detail = str(exc).lower()
    return any(
        needle in detail
        for needle in (
            "connection",
            "closed",
            "reset",
            "terminated",
            "ssl",
            "eof",
            "broken pipe",
        )
    )


def open_session_with_retry(session_factory: sessionmaker[Session]) -> Session:
    """Open a DB session, retrying once if an idle-suspended DB dropped the connection."""
    for attempt in range(2):
        session = session_factory()
        try:
            session.execute(text("SELECT 1"))
            return session
        except DBAPIError as exc:
            session.invalidate()
            session.close()
            if attempt == 0 and _is_dropped_connection_error(exc):
                continue
            raise
    raise RuntimeError("Unreachable retry state")
