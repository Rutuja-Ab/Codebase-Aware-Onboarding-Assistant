"""End-to-end indexing pipeline: fetch -> chunk -> embed (reuse by hash) -> publish."""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from app.chunking.base import ChunkRecord, ChunkWarning
from app.chunking.registry import chunk_file
from app.models.chunk import Chunk
from app.models.enums import ChunkingStrategy, JobStage, JobStatus, JobType
from app.models.job import Job
from app.models.repository import Repository
from app.providers.embeddings.base import EmbeddingClient, validate_embedding_dimensions
from app.providers.github.base import GitHubClient, RepoMetadata
from app.repositories.chunks import (
    delete_staged_chunks_for_job,
    get_published_embeddings_by_hash,
    insert_staged_chunks,
    publish_staged_chunks,
    update_staged_chunk_embeddings,
)
from app.repositories.jobs import (
    claim_next_queued_job,
    create_job,
    is_job_canceled,
    record_job_warnings,
    update_job_stage,
)
from app.repositories.repositories import (
    get_repository_by_id_unscoped,
    mark_repository_failed_if_never_ready,
    mark_repository_indexing,
    repository_exists,
)
from app.services.ingestion.fetch import (
    FetchedRepository,
    fetch_repository_files,
    fetch_validated_metadata,
)
from app.worker.runner import RepositoryDeletedCancellation, run_job_stages

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IndexRunResult:
    """Summary returned after an indexing pipeline execution."""

    job_id: str
    status: str
    indexed_sha: str | None
    files_indexed: int
    chunks_total: int
    reused_embeddings: int
    new_embeddings: int
    warnings_count: int
    error_code: str | None
    error_detail: str | None


def index_repository(
    session: Session,
    *,
    repo: Repository,
    github: GitHubClient,
    embedder: EmbeddingClient,
    embedding_model: str,
    chunk_max_tokens: int = 512,
    cpp_extensions: Sequence[str] | None = None,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    embed_batch_size: int = 32,
    existing_job: Job | None = None,
    cancellation_check: Callable[[], bool] | None = None,
    commit_progress: bool = False,
) -> IndexRunResult:
    """Run full indexing (fetch -> chunk -> embed -> publish) for repo under one tracked Job."""
    strategy = ChunkingStrategy(repo.chunking_strategy).value
    job: Job = existing_job or create_job(session, repo_id=repo.id, job_type=JobType.INDEX_FULL)
    mark_repository_indexing(session, repo=repo)
    if commit_progress:
        session.commit()

    def _abort_if_canceled() -> None:
        if cancellation_check is not None:
            if cancellation_check():
                raise RepositoryDeletedCancellation()
            return
        if not repository_exists(session, repo_id=repo.id) or is_job_canceled(
            session, job_id=job.id
        ):
            raise RepositoryDeletedCancellation()

    metadata_box: list[RepoMetadata] = []
    fetched_box: list[FetchedRepository] = []
    staged_box: list[Chunk] = []
    warnings_box: list[ChunkWarning] = []
    counts = {"reused": 0, "embedded": 0}
    noop_state = {"unchanged": False}

    def _stage_fetch() -> None:
        _abort_if_canceled()
        if commit_progress:
            # Release start_job/stage update locks before external archive download.
            session.commit()
        metadata = fetch_validated_metadata(
            github,
            owner=repo.github_owner,
            name=repo.github_name,
            max_source_mb=max_source_mb,
        )
        _abort_if_canceled()
        job.target_sha = metadata.head_sha
        session.flush()
        metadata_box.append(metadata)

        if (
            job.type == JobType.INDEX_INCREMENTAL.value
            and repo.indexed_sha is not None
            and metadata.head_sha == repo.indexed_sha
            and repo.embedding_model == embedding_model
            and repo.embedding_dim == embedder.dimension
        ):
            noop_state["unchanged"] = True
            logger.info(
                "Incremental re-index short-circuited: repo=%s/%s sha=%s unchanged",
                repo.github_owner,
                repo.github_name,
                metadata.head_sha,
            )
            if commit_progress:
                session.commit()
            return

        fetched = fetch_repository_files(
            github,
            owner=repo.github_owner,
            name=repo.github_name,
            max_source_files=max_source_files,
            max_source_mb=max_source_mb,
            metadata=metadata,
        )
        _abort_if_canceled()
        if commit_progress:
            session.commit()
        fetched_box.append(fetched)

    def _stage_chunk() -> None:
        if noop_state["unchanged"]:
            return
        fetched = fetched_box[0]
        all_records: list[ChunkRecord] = []
        all_warnings: list[ChunkWarning] = []

        total_files = len(fetched.files)
        for idx, source_file in enumerate(fetched.files, start=1):
            _abort_if_canceled()
            res = chunk_file(
                file_path=source_file.path,
                content=source_file.content,
                strategy=strategy,
                max_tokens=chunk_max_tokens,
                cpp_extensions=cpp_extensions,
            )
            all_records.extend(res.chunks)
            all_warnings.extend(res.warnings)
            if idx % 25 == 0 or idx == total_files:
                update_job_stage(
                    session,
                    job=job,
                    stage=JobStage.CHUNK,
                    progress_done=idx,
                    progress_total=total_files,
                )

        if all_warnings:
            record_job_warnings(
                session,
                job=job,
                warnings=[{"path": w.path, "reason": w.reason} for w in all_warnings],
            )
            warnings_box.extend(all_warnings)

        if all_records:
            _abort_if_canceled()
            staged = insert_staged_chunks(
                session,
                repo_id=repo.id,
                job_id=job.id,
                commit_sha=fetched.metadata.head_sha,
                records=all_records,
            )
            staged_box.extend(staged)

        logger.info(
            "Chunked repository files: repo=%s/%s strategy=%s files=%d chunks=%d warnings=%d",
            repo.github_owner,
            repo.github_name,
            strategy,
            total_files,
            len(staged_box),
            len(warnings_box),
        )
        if commit_progress:
            session.commit()

    def _stage_embed() -> None:
        if noop_state["unchanged"] or not staged_box:
            return

        # Skip embedding reuse when the configured model or dimension differs (DATABASE §12).
        can_reuse = (
            repo.embedding_model == embedding_model and repo.embedding_dim == embedder.dimension
        )
        reusable = (
            get_published_embeddings_by_hash(
                session,
                repo_id=repo.id,
                content_hashes=[c.content_hash for c in staged_box],
            )
            if can_reuse
            else {}
        )

        reused_updates: list[tuple[uuid.UUID, list[float]]] = []
        pending_chunks: list[Chunk] = []
        for chunk in staged_box:
            cached = reusable.get(bytes(chunk.content_hash))
            if cached is not None and len(cached) == embedder.dimension:
                reused_updates.append((chunk.id, cached))
            else:
                pending_chunks.append(chunk)

        if reused_updates:
            update_staged_chunk_embeddings(session, updates=reused_updates)
            counts["reused"] = len(reused_updates)

        total_chunks = len(staged_box)
        done = counts["reused"]
        update_job_stage(
            session,
            job=job,
            stage=JobStage.EMBED,
            progress_done=done,
            progress_total=total_chunks,
        )
        if commit_progress:
            session.commit()

        for start in range(0, len(pending_chunks), embed_batch_size):
            _abort_if_canceled()
            batch = pending_chunks[start : start + embed_batch_size]
            vectors = embedder.embed_texts([c.text for c in batch])
            _abort_if_canceled()
            validate_embedding_dimensions(vectors, embedder.dimension)
            update_staged_chunk_embeddings(
                session,
                updates=[(chunk.id, vec) for chunk, vec in zip(batch, vectors, strict=True)],
            )
            counts["embedded"] += len(batch)
            done += len(batch)
            update_job_stage(
                session,
                job=job,
                stage=JobStage.EMBED,
                progress_done=done,
                progress_total=total_chunks,
            )
            if commit_progress:
                session.commit()
            logger.info(
                "Embedding progress: repo=%s/%s strategy=%s done=%d/%d (reused=%d)",
                repo.github_owner,
                repo.github_name,
                strategy,
                done,
                total_chunks,
                counts["reused"],
            )

    def _stage_publish() -> None:
        if noop_state["unchanged"]:
            with session.begin_nested():
                _abort_if_canceled()
                repo.last_indexed_at = datetime.now(UTC)
                session.flush()
            return

        fetched = fetched_box[0]
        # Isolate publish in a savepoint so any mid-publish crash or delete rolls back cleanly.
        with session.begin_nested():
            _abort_if_canceled()
            publish_staged_chunks(
                session,
                repo_id=repo.id,
                job_id=job.id,
                indexed_sha=fetched.metadata.head_sha,
                files_indexed=len(fetched.files),
                embedding_model=embedding_model,
                embedding_dim=embedder.dimension,
            )

    try:
        finished_job = run_job_stages(
            session,
            job=job,
            stages=[
                (JobStage.FETCH, _stage_fetch),
                (JobStage.CHUNK, _stage_chunk),
                (JobStage.EMBED, _stage_embed),
                (JobStage.PUBLISH, _stage_publish),
            ],
        )
    except RepositoryDeletedCancellation:
        session.rollback()
        if repository_exists(session, repo_id=repo.id):
            delete_staged_chunks_for_job(session, job_id=job.id)
            if commit_progress:
                session.commit()
        return IndexRunResult(
            job_id=str(job.id),
            status="canceled",
            indexed_sha=None,
            files_indexed=0,
            chunks_total=0,
            reused_embeddings=0,
            new_embeddings=0,
            warnings_count=0,
            error_code=None,
            error_detail=None,
        )

    if finished_job.status == JobStatus.FAILED.value:
        delete_staged_chunks_for_job(session, job_id=finished_job.id)
        mark_repository_failed_if_never_ready(
            session,
            repo=repo,
            error_summary=finished_job.error_detail or "Indexing failed.",
        )

    fetched_meta = metadata_box[0] if metadata_box else None
    files_indexed = (
        len(fetched_box[0].files)
        if fetched_box
        else (repo.files_indexed if noop_state["unchanged"] else 0)
    )
    chunks_total = repo.chunks_published if noop_state["unchanged"] else len(staged_box)
    return IndexRunResult(
        job_id=str(finished_job.id),
        status=finished_job.status,
        indexed_sha=fetched_meta.head_sha if fetched_meta else None,
        files_indexed=files_indexed,
        chunks_total=chunks_total,
        reused_embeddings=counts["reused"],
        new_embeddings=counts["embedded"],
        warnings_count=len(warnings_box),
        error_code=finished_job.error_code,
        error_detail=finished_job.error_detail,
    )


def process_next_queued_job(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    github: GitHubClient,
    embedder: EmbeddingClient,
    embedding_model: str,
    chunk_max_tokens: int = 512,
    cpp_extensions: Sequence[str] | None = None,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    embed_batch_size: int = 32,
    lease_seconds: int = 300,
    cancellation_check: Callable[[], bool] | None = None,
) -> IndexRunResult | None:
    """Claim one queued job and execute indexing with delete-wins cancellation checkpoints."""
    with session_factory() as session:
        job = claim_next_queued_job(
            session,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            job_types=[JobType.INDEX_FULL.value, JobType.INDEX_INCREMENTAL.value],
        )
        if job is None:
            session.rollback()
            return None

        repo = get_repository_by_id_unscoped(session, repo_id=job.repo_id)
        if repo is None:
            session.rollback()
            return None
        session.commit()

        def _is_deleted_or_canceled_in_committed_db() -> bool:
            if cancellation_check is not None and cancellation_check():
                return True
            with session_factory() as check_session:
                return not repository_exists(check_session, repo_id=repo.id) or is_job_canceled(
                    check_session, job_id=job.id
                )

        result = index_repository(
            session,
            repo=repo,
            github=github,
            embedder=embedder,
            embedding_model=embedding_model,
            chunk_max_tokens=chunk_max_tokens,
            cpp_extensions=cpp_extensions,
            max_source_files=max_source_files,
            max_source_mb=max_source_mb,
            embed_batch_size=embed_batch_size,
            existing_job=job,
            cancellation_check=_is_deleted_or_canceled_in_committed_db,
            commit_progress=True,
        )
        if result.status != "canceled":
            session.commit()
        return result
