"""Unit tests verifying Phase 2 ORM metadata, constraints, and Alembic offline SQL."""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import inspect

from app.db.base import Base
import app.models  # noqa: F401


def test_lean_phase2_tables_registered() -> None:
    assert set(Base.metadata.tables.keys()) == {"users", "repositories", "jobs", "chunks"}


def test_critical_indexes_and_constraints_present() -> None:
    repos_table = Base.metadata.tables["repositories"]
    jobs_table = Base.metadata.tables["jobs"]
    chunks_table = Base.metadata.tables["chunks"]

    repo_indexes = {idx.name for idx in repos_table.indexes}
    assert {"repos_owner_name_uk", "repos_one_sample", "repos_owner_list"} <= repo_indexes

    job_indexes = {idx.name for idx in jobs_table.indexes}
    assert {"jobs_one_active_per_repo", "jobs_claim", "jobs_lease", "jobs_by_repo"} <= job_indexes

    chunk_indexes = {idx.name for idx in chunks_table.indexes}
    assert {
        "chunks_nk_file",
        "chunks_nk_commit",
        "chunks_nk_issue",
        "chunks_repo_filter",
        "chunks_staged_job",
        "chunks_hash",
        "chunks_symbol",
        "chunks_fts",
        "chunks_trgm_symbol",
        "chunks_trgm_path",
    } <= chunk_indexes

    assert inspect(chunks_table).c["embedding"].type.dim == 768


def test_alembic_offline_sql_generates_without_error() -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    env = {
        **os.environ,
        "APP_ENV": "test",
        "APP_BASE_URL": "http://localhost:8000",
        "DATABASE_URL": "postgresql://user:pass@localhost:5432/rag",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "CREATE TABLE chunks" in result.stdout
    assert "vector(768)" in result.stdout.lower()
    assert "CREATE EXTENSION IF NOT EXISTS vector" in result.stdout
