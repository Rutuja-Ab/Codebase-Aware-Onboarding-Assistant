"""Database readiness and embedding-dimension verification (DATABASE §12, API §4.7)."""

import logging
import re
from pathlib import Path

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)
_VECTOR_TYPE_RE = re.compile(r"^vector\((\d+)\)$")


def _get_expected_alembic_heads() -> set[str]:
    backend_dir = Path(__file__).resolve().parents[2]
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    script = ScriptDirectory.from_config(alembic_cfg)
    return set(script.get_heads())


def _read_chunks_embedding_dim(engine: Engine) -> int | None:
    """Return the configured vector(N) dimension on chunks.embedding, or None if absent."""
    query = text(
        """
        SELECT format_type(a.atttypid, a.atttypmod) AS col_type
        FROM pg_attribute a
        JOIN pg_class c ON a.attrelid = c.oid
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE n.nspname = current_schema()
          AND c.relname = 'chunks'
          AND a.attname = 'embedding'
          AND NOT a.attisdropped
        """
    )
    with engine.connect() as conn:
        col_type = conn.execute(query).scalar_one_or_none()
    if not isinstance(col_type, str):
        return None
    match = _VECTOR_TYPE_RE.match(col_type.strip())
    return int(match.group(1)) if match else None


def verify_startup_embedding_dimension(engine: Engine, expected_embedding_dim: int) -> None:
    """Block startup if the chunks.embedding column exists with a mismatched dimension.

    Does nothing if the database is unreachable or migrations have not created chunks yet;
    /readyz reports not-ready until the database and migrations are present.
    """
    try:
        actual_dim = _read_chunks_embedding_dim(engine)
    except SQLAlchemyError:
        return

    if actual_dim is not None and actual_dim != expected_embedding_dim:
        raise RuntimeError(
            f"EMBEDDING_DIM mismatch: configured {expected_embedding_dim}, "
            f"database chunks.embedding has vector({actual_dim})."
        )


def check_database_readiness(engine: Engine, expected_embedding_dim: int) -> bool:
    """Return True iff Postgres is reachable, migrations are at head, and vector dim matches."""
    try:
        expected_heads = _get_expected_alembic_heads()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            rows = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            current_heads = set(rows)
            if not current_heads or current_heads != expected_heads:
                return False

        actual_dim = _read_chunks_embedding_dim(engine)
        return actual_dim == expected_embedding_dim
    except Exception:
        logger.warning("Database readiness check failed", exc_info=True)
        return False
