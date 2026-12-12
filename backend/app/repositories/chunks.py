"""Chunk repository helpers for staging, hash-based embedding reuse, and cleanup."""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.chunking.base import ChunkRecord
from app.models.chunk import Chunk
from app.models.enums import ChunkState, JobStatus, RepoStatus
from app.models.job import Job
from app.models.repository import Repository


def insert_staged_chunks(
    session: Session,
    *,
    repo_id: uuid.UUID,
    job_id: uuid.UUID,
    commit_sha: str,
    records: Sequence[ChunkRecord],
) -> list[Chunk]:
    """Insert chunk records as staged (invisible to retrieval until publish)."""
    rows = [
        Chunk(
            repo_id=repo_id,
            job_id=job_id,
            state=ChunkState.STAGED.value,
            source_type=rec.source_type,
            chunk_index=rec.chunk_index,
            chunking_method=rec.chunking_method,
            text=rec.text,
            content_hash=rec.content_hash,
            token_count=rec.token_count,
            embedding=None,
            file_path=rec.file_path,
            language=rec.language,
            symbol_name=rec.symbol_name,
            qualified_symbol_name=rec.qualified_symbol_name,
            symbol_kind=rec.symbol_kind,
            parent_symbol=rec.parent_symbol,
            start_line=rec.start_line,
            end_line=rec.end_line,
            commit_sha=commit_sha,
        )
        for rec in records
    ]
    session.add_all(rows)
    session.flush()
    return rows


def get_staged_chunks_for_job(session: Session, *, job_id: uuid.UUID) -> list[Chunk]:
    """Return staged chunks belonging to job_id in deterministic order."""
    stmt = (
        select(Chunk)
        .where(Chunk.job_id == job_id, Chunk.state == ChunkState.STAGED.value)
        .order_by(Chunk.file_path, Chunk.chunk_index)
    )
    return list(session.scalars(stmt).all())


def get_published_embeddings_by_hash(
    session: Session,
    *,
    repo_id: uuid.UUID,
    content_hashes: Sequence[bytes],
) -> dict[bytes, list[float]]:
    """Look up existing published embeddings for repo_id keyed by content_hash."""
    unique_hashes = list(dict.fromkeys(content_hashes))
    if not unique_hashes:
        return {}

    stmt = select(Chunk.content_hash, Chunk.embedding).where(
        Chunk.repo_id == repo_id,
        Chunk.state == ChunkState.PUBLISHED.value,
        Chunk.content_hash.in_(unique_hashes),
        Chunk.embedding.is_not(None),
    )
    found: dict[bytes, list[float]] = {}
    for content_hash, embedding in session.execute(stmt).all():
        if content_hash not in found and embedding is not None:
            found[bytes(content_hash)] = [float(x) for x in embedding]
    return found


def update_staged_chunk_embeddings(
    session: Session,
    *,
    updates: Sequence[tuple[uuid.UUID, list[float]]],
) -> None:
    """Populate embedding vectors on staged chunks (checkpointing progress)."""
    for chunk_id, vector in updates:
        session.execute(
            update(Chunk)
            .where(Chunk.id == chunk_id, Chunk.state == ChunkState.STAGED.value)
            .values(embedding=vector)
        )
    session.flush()


def delete_staged_chunks_for_job(session: Session, *, job_id: uuid.UUID) -> int:
    """Delete orphan staged chunks for a failed or abandoned job."""
    result = session.execute(
        delete(Chunk).where(Chunk.job_id == job_id, Chunk.state == ChunkState.STAGED.value)
    )
    session.flush()
    # SQLAlchemy types execute() as Result[Any]; DML delete returns CursorResult with rowcount.
    return int(cast(CursorResult[Any], result).rowcount or 0)


def publish_staged_chunks(
    session: Session,
    *,
    repo_id: uuid.UUID,
    job_id: uuid.UUID,
    indexed_sha: str,
    files_indexed: int,
    embedding_model: str,
    embedding_dim: int,
) -> int:
    """Atomically publish staged chunks for repo_id and mark job succeeded (DATABASE §9.1)."""
    # Step 1: Lock the repository row.
    repo = session.execute(
        select(Repository).where(Repository.id == repo_id).with_for_update()
    ).scalar_one()

    # Step 2: Delete previously published chunks before flipping staged ones.
    session.execute(
        delete(Chunk).where(
            Chunk.repo_id == repo_id,
            Chunk.state == ChunkState.PUBLISHED.value,
        )
    )

    # Step 3: Publish staged chunks belonging to this job.
    result = session.execute(
        update(Chunk)
        .where(
            Chunk.repo_id == repo_id,
            Chunk.job_id == job_id,
            Chunk.state == ChunkState.STAGED.value,
        )
        .values(
            state=ChunkState.PUBLISHED.value,
            job_id=None,
        )
    )
    published_count = int(cast(CursorResult[Any], result).rowcount or 0)

    # Step 4: Update repository indexing metadata.
    repo.indexed_sha = indexed_sha
    repo.files_indexed = files_indexed
    repo.chunks_published = published_count
    repo.embedding_model = embedding_model
    repo.embedding_dim = embedding_dim
    repo.last_indexed_at = datetime.now(UTC)
    repo.status = RepoStatus.READY.value
    repo.error_summary = None

    # Step 5: Mark the job as succeeded.
    session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            status=JobStatus.SUCCEEDED.value,
            finished_at=datetime.now(UTC),
        )
    )
    session.flush()
    return published_count


_QUERY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "do",
        "does",
        "did",
        "how",
        "what",
        "why",
        "when",
        "where",
        "who",
        "which",
        "in",
        "on",
        "at",
        "of",
        "to",
        "for",
        "with",
        "by",
        "from",
        "and",
        "or",
        "it",
        "this",
        "that",
        "work",
        "works",
    }
)
_ALNUM_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_SYMBOL_TERM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:-]*")


@dataclass(frozen=True, slots=True)
class ChunkCandidate:
    """Published chunk returned by a single retrieval channel with channel-local score."""

    chunk: Chunk
    score: float


def _published_chunk_filters(
    *,
    repo_id: uuid.UUID,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> list[ColumnElement[bool]]:
    filters: list[ColumnElement[bool]] = [
        Chunk.repo_id == repo_id,
        Chunk.state == ChunkState.PUBLISHED.value,
    ]
    if source_types:
        filters.append(Chunk.source_type.in_(list(source_types)))
    if path_prefix:
        cleaned = path_prefix.strip().lstrip("/")
        if cleaned:
            escaped = (
                cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            filters.append(Chunk.file_path.like(f"{escaped}%", escape="\\"))
    return filters


def _extract_keyword_tokens(query_text: str) -> list[str]:
    raw_tokens = _ALNUM_TOKEN_RE.findall(query_text)
    clauses: list[str] = []
    for token in raw_tokens:
        lowered = token.lower()
        if len(lowered) < 2 or lowered in _QUERY_STOPWORDS:
            continue
        if "_" in lowered:
            parts = [part for part in lowered.split("_") if part]
            if len(parts) > 1:
                clauses.append(f"({' <-> '.join(parts)})")
            elif parts and len(parts[0]) >= 2 and parts[0] not in _QUERY_STOPWORDS:
                clauses.append(parts[0])
        else:
            clauses.append(lowered)
    if not clauses:
        clauses = [tok.lower() for tok in raw_tokens if tok and "_" not in tok]
    return list(dict.fromkeys(clauses))


def _extract_symbol_terms(query_text: str) -> list[str]:
    candidates = _SYMBOL_TERM_RE.findall(query_text)
    terms: list[str] = []
    for raw in candidates:
        cleaned = raw.strip(".:/-")
        if not cleaned:
            continue
        lowered = cleaned.lower()
        is_identifier_like = (
            "_" in cleaned
            or "/" in cleaned
            or "." in cleaned
            or "::" in cleaned
            or any(ch.isupper() for ch in cleaned[1:])
        )
        if is_identifier_like or (len(lowered) >= 3 and lowered not in _QUERY_STOPWORDS):
            terms.append(cleaned)
    return list(dict.fromkeys(terms))


def search_chunks_vector(
    session: Session,
    *,
    repo_id: uuid.UUID,
    query_embedding: Sequence[float],
    top_k: int = 20,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> list[ChunkCandidate]:
    """Run exact cosine similarity search over published chunks for repo_id."""
    if top_k <= 0:
        return []
    distance_expr = Chunk.embedding.cosine_distance(list(query_embedding))
    stmt = (
        select(Chunk, distance_expr.label("distance"))
        .where(
            *_published_chunk_filters(
                repo_id=repo_id,
                source_types=source_types,
                path_prefix=path_prefix,
            ),
            Chunk.embedding.is_not(None),
        )
        .order_by(distance_expr.asc(), Chunk.id.asc())
        .limit(top_k)
    )
    rows = session.execute(stmt).all()
    return [
        ChunkCandidate(chunk=chunk, score=float(1.0 - (distance or 0.0)))
        for chunk, distance in rows
    ]


def search_chunks_keyword(
    session: Session,
    *,
    repo_id: uuid.UUID,
    query_text: str,
    top_k: int = 20,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> list[ChunkCandidate]:
    """Run full-text keyword search over published chunks using chunks_fts."""
    if top_k <= 0:
        return []
    tokens = _extract_keyword_tokens(query_text)
    if not tokens:
        return []

    tsquery_expr = func.to_tsquery("simple", " | ".join(tokens))
    rank_expr = func.ts_rank_cd(Chunk.search_vector, tsquery_expr)
    stmt = (
        select(Chunk, rank_expr.label("rank"))
        .where(
            *_published_chunk_filters(
                repo_id=repo_id,
                source_types=source_types,
                path_prefix=path_prefix,
            ),
            Chunk.search_vector.op("@@")(tsquery_expr),
        )
        .order_by(rank_expr.desc(), Chunk.id.asc())
        .limit(top_k)
    )
    rows = session.execute(stmt).all()
    return [ChunkCandidate(chunk=chunk, score=float(rank or 0.0)) for chunk, rank in rows]


def search_chunks_symbol(
    session: Session,
    *,
    repo_id: uuid.UUID,
    query_text: str,
    top_k: int = 20,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
    min_trigram_similarity: float = 0.2,
) -> list[ChunkCandidate]:
    """Match published chunks by exact symbol/path or pg_trgm trigram similarity."""
    if top_k <= 0:
        return []
    terms = _extract_symbol_terms(query_text)
    if not terms:
        return []

    term_scores: list[ColumnElement[float]] = []
    match_predicates: list[ColumnElement[bool]] = []
    for term in terms:
        lowered = term.lower()
        exact_boost = case(
            (
                or_(
                    func.lower(Chunk.qualified_symbol_name) == lowered,
                    func.lower(Chunk.symbol_name) == lowered,
                    func.lower(Chunk.file_path) == lowered,
                ),
                2.0,
            ),
            else_=0.0,
        )
        sym_sim = func.similarity(func.coalesce(Chunk.qualified_symbol_name, ""), term)
        path_sim = func.similarity(func.coalesce(Chunk.file_path, ""), term)
        best_trgm = func.greatest(sym_sim, path_sim)
        term_scores.append(exact_boost + best_trgm)
        match_predicates.append(
            or_(
                exact_boost > 0.0,
                best_trgm >= min_trigram_similarity,
            )
        )

    score_expr = func.greatest(*term_scores) if len(term_scores) > 1 else term_scores[0]
    stmt = (
        select(Chunk, score_expr.label("symbol_score"))
        .where(
            *_published_chunk_filters(
                repo_id=repo_id,
                source_types=source_types,
                path_prefix=path_prefix,
            ),
            or_(*match_predicates),
        )
        .order_by(score_expr.desc(), Chunk.id.asc())
        .limit(top_k)
    )
    rows = session.execute(stmt).all()
    return [ChunkCandidate(chunk=chunk, score=float(score or 0.0)) for chunk, score in rows]
