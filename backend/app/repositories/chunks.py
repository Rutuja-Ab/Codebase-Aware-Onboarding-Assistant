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
from app.models.enums import ChunkState, JobStatus, RepoStatus, SourceType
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


def get_published_chunk_for_caller(
    session: Session,
    *,
    chunk_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    allow_sample: bool = True,
) -> Chunk | None:
    """Fetch a published chunk only if its parent repo is owned by caller or is_sample."""
    ownership_predicates = []
    if caller_user_id is not None:
        ownership_predicates.append(Repository.owner_user_id == caller_user_id)
    if allow_sample:
        ownership_predicates.append(Repository.is_sample.is_(True))
    if not ownership_predicates:
        return None

    statement = (
        select(Chunk)
        .join(Repository, Chunk.repo_id == Repository.id)
        .where(
            Chunk.id == chunk_id,
            Chunk.state == ChunkState.PUBLISHED.value,
            or_(*ownership_predicates),
        )
    )
    return session.scalar(statement)


@dataclass(frozen=True, slots=True)
class RepoStructureSummary:
    """Top-level structure metadata read from published chunks (starter questions)."""

    file_paths: list[str]
    languages: list[str]
    has_commits: bool
    has_issues_or_prs: bool


def get_repo_structure_summary(
    session: Session,
    *,
    repo_id: uuid.UUID,
) -> RepoStructureSummary:
    """Read distinct published file paths, languages, and history/issue presence for repo_id."""
    file_stmt = (
        select(Chunk.file_path, Chunk.language)
        .where(
            Chunk.repo_id == repo_id,
            Chunk.state == ChunkState.PUBLISHED.value,
            Chunk.file_path.is_not(None),
        )
        .distinct()
        .order_by(Chunk.file_path.asc())
    )
    file_paths: list[str] = []
    languages_seen: dict[str, None] = {}
    for file_path, language in session.execute(file_stmt).all():
        if file_path and file_path not in file_paths:
            file_paths.append(file_path)
        if language:
            languages_seen[language] = None

    commit_exists = (
        session.scalar(
            select(Chunk.id)
            .where(
                Chunk.repo_id == repo_id,
                Chunk.state == ChunkState.PUBLISHED.value,
                Chunk.source_type == "commit",
            )
            .limit(1)
        )
        is not None
    )
    issue_exists = (
        session.scalar(
            select(Chunk.id)
            .where(
                Chunk.repo_id == repo_id,
                Chunk.state == ChunkState.PUBLISHED.value,
                Chunk.source_type.in_(("issue", "pr")),
            )
            .limit(1)
        )
        is not None
    )

    return RepoStructureSummary(
        file_paths=file_paths,
        languages=list(languages_seen.keys()),
        has_commits=commit_exists,
        has_issues_or_prs=issue_exists,
    )


def get_linked_cpp_chunks(
    session: Session,
    *,
    repo_id: uuid.UUID,
    seed_chunks: Sequence[Chunk],
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
    limit_per_seed: int = 3,
) -> dict[uuid.UUID, list[Chunk]]:
    """Find linked header/implementation C++ chunks sharing qualified symbol relationships (FR-3.12)."""
    cpp_seeds = [chunk for chunk in seed_chunks if chunk.language == "cpp"]
    if not cpp_seeds:
        return {}

    exact_names = {c.qualified_symbol_name for c in cpp_seeds if c.qualified_symbol_name}
    parent_names = {c.parent_symbol for c in cpp_seeds if c.parent_symbol}
    aggregate_names = {
        c.qualified_symbol_name
        for c in cpp_seeds
        if c.symbol_kind in {"class", "struct"} and c.qualified_symbol_name
    }

    target_qualified = exact_names | parent_names
    link_predicates = []
    if target_qualified:
        link_predicates.append(Chunk.qualified_symbol_name.in_(list(target_qualified)))
    if aggregate_names:
        link_predicates.append(Chunk.parent_symbol.in_(list(aggregate_names)))
    if not link_predicates:
        return {}

    seed_ids = [c.id for c in cpp_seeds]
    stmt = (
        select(Chunk)
        .where(
            *_published_chunk_filters(
                repo_id=repo_id,
                source_types=source_types,
                path_prefix=path_prefix,
            ),
            Chunk.language == "cpp",
            Chunk.id.notin_(seed_ids),
            or_(*link_predicates),
        )
        .order_by(Chunk.file_path.asc(), Chunk.start_line.asc())
    )
    candidates = list(session.scalars(stmt).all())
    if not candidates:
        return {}

    linked_by_seed: dict[uuid.UUID, list[Chunk]] = {}
    for seed in cpp_seeds:
        matches: list[Chunk] = []
        for candidate in candidates:
            if candidate.file_path == seed.file_path:
                continue
            same_qualified = (
                seed.qualified_symbol_name is not None
                and candidate.qualified_symbol_name == seed.qualified_symbol_name
            )
            member_to_aggregate = (
                seed.parent_symbol is not None
                and candidate.qualified_symbol_name == seed.parent_symbol
            )
            aggregate_to_member = (
                seed.symbol_kind in {"class", "struct"}
                and seed.qualified_symbol_name is not None
                and candidate.parent_symbol == seed.qualified_symbol_name
            )
            if same_qualified or member_to_aggregate or aggregate_to_member:
                matches.append(candidate)
                if len(matches) >= limit_per_seed:
                    break
        if matches:
            linked_by_seed[seed.id] = matches

    return linked_by_seed


@dataclass(frozen=True, slots=True)
class PublishedFileRow:
    """Aggregated published code/doc file row for the Chunk Inspector (API §5)."""

    path: str
    language: str | None
    chunk_count: int
    chunking_method: str


@dataclass(frozen=True, slots=True)
class FileMethodSummary:
    """Repo-wide counts of AST vs fallback code/doc files (API §7.7)."""

    ast_files: int
    fallback_files: int


@dataclass(frozen=True, slots=True)
class PublishedChunkInspectorRow:
    """Safe read-only chunk projection excluding embeddings, hashes, and vectors."""

    chunk_index: int
    symbol_name: str | None
    qualified_symbol_name: str | None
    symbol_kind: str | None
    parent_symbol: str | None
    start_line: int | None
    end_line: int | None
    chunking_method: str
    token_count: int
    text: str


def list_published_file_summaries(
    session: Session,
    *,
    repo_id: uuid.UUID,
    path_prefix: str | None = None,
    language: str | None = None,
    method: str | None = None,
    cursor_path: str | None = None,
    limit: int = 51,
) -> tuple[list[PublishedFileRow], FileMethodSummary]:
    """List sorted published code/doc files with method aggregation and repo summary."""
    method_count_expr = func.count(func.distinct(Chunk.chunking_method))
    effective_method_expr = case(
        (method_count_expr > 1, "mixed"),
        else_=func.min(Chunk.chunking_method),
    ).label("chunking_method")

    grouped = (
        select(
            Chunk.file_path.label("path"),
            func.max(Chunk.language).label("language"),
            func.count(Chunk.id).label("chunk_count"),
            effective_method_expr,
        )
        .where(
            Chunk.repo_id == repo_id,
            Chunk.state == ChunkState.PUBLISHED.value,
            Chunk.source_type.in_([SourceType.CODE.value, SourceType.DOC.value]),
            Chunk.file_path.is_not(None),
        )
        .group_by(Chunk.file_path)
        .subquery()
    )

    summary_stmt = select(
        func.coalesce(
            func.sum(case((grouped.c.chunking_method == "ast", 1), else_=0)),
            0,
        ).label("ast_files"),
        func.coalesce(
            func.sum(case((grouped.c.chunking_method.in_(["fallback", "mixed"]), 1), else_=0)),
            0,
        ).label("fallback_files"),
    )
    summary_row = session.execute(summary_stmt).one()
    summary = FileMethodSummary(
        ast_files=int(summary_row.ast_files or 0),
        fallback_files=int(summary_row.fallback_files or 0),
    )

    stmt = select(
        grouped.c.path,
        grouped.c.language,
        grouped.c.chunk_count,
        grouped.c.chunking_method,
    )
    if path_prefix:
        escaped = (
            path_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        stmt = stmt.where(grouped.c.path.like(f"{escaped}%", escape="\\"))
    if language:
        stmt = stmt.where(grouped.c.language == language)
    if method:
        stmt = stmt.where(grouped.c.chunking_method == method)
    if cursor_path:
        stmt = stmt.where(grouped.c.path > cursor_path)

    stmt = stmt.order_by(grouped.c.path.asc()).limit(limit)
    rows = [
        PublishedFileRow(
            path=str(row.path),
            language=row.language,
            chunk_count=int(row.chunk_count),
            chunking_method=str(row.chunking_method),
        )
        for row in session.execute(stmt).all()
    ]
    return rows, summary


def list_published_chunks_for_file(
    session: Session,
    *,
    repo_id: uuid.UUID,
    file_path: str,
) -> list[PublishedChunkInspectorRow]:
    """Fetch ordered published chunks for one file without loading embeddings or hashes."""
    stmt = (
        select(
            Chunk.chunk_index,
            Chunk.symbol_name,
            Chunk.qualified_symbol_name,
            Chunk.symbol_kind,
            Chunk.parent_symbol,
            Chunk.start_line,
            Chunk.end_line,
            Chunk.chunking_method,
            Chunk.token_count,
            Chunk.text,
        )
        .where(
            Chunk.repo_id == repo_id,
            Chunk.state == ChunkState.PUBLISHED.value,
            Chunk.source_type.in_([SourceType.CODE.value, SourceType.DOC.value]),
            Chunk.file_path == file_path,
        )
        .order_by(Chunk.chunk_index.asc(), Chunk.start_line.asc(), Chunk.id.asc())
    )
    return [
        PublishedChunkInspectorRow(
            chunk_index=int(row.chunk_index),
            symbol_name=row.symbol_name,
            qualified_symbol_name=row.qualified_symbol_name,
            symbol_kind=row.symbol_kind,
            parent_symbol=row.parent_symbol,
            start_line=row.start_line,
            end_line=row.end_line,
            chunking_method=str(row.chunking_method),
            token_count=int(row.token_count),
            text=str(row.text),
        )
        for row in session.execute(stmt).all()
    ]


def purge_orphan_staged_chunks(session: Session, *, stale_before: datetime) -> int:
    """Delete leftover staged chunks whose jobs finished or whose leases expired before stale_before."""
    stale_job_ids = select(Job.id).where(
        or_(
            Job.status.in_([JobStatus.SUCCEEDED.value, JobStatus.FAILED.value]),
            (Job.status == JobStatus.RUNNING.value)
            & (Job.lease_expires_at.is_not(None))
            & (Job.lease_expires_at < stale_before),
        )
    )
    result = session.execute(
        delete(Chunk).where(
            Chunk.state == ChunkState.STAGED.value,
            Chunk.job_id.in_(stale_job_ids),
        )
    )
    session.flush()
    return int(cast(CursorResult[Any], result).rowcount or 0)
