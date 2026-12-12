"""End-to-end indexing pipeline: fetch -> chunk -> embed (reuse by hash) -> publish."""

import logging
from dataclasses import dataclass
from typing import cast

from sqlalchemy.orm import Session

from app.chunking.base import ChunkRecord, ChunkWarning
from app.chunking.registry import chunk_file
from app.models.chunk import Chunk
from app.models.enums import ChunkingStrategy, JobStage, JobStatus, JobType
from app.models.job import Job
from app.models.repository import Repository
from app.providers.embeddings.base import EmbeddingClient, validate_embedding_dimensions
from app.providers.github.base import GitHubClient
from app.repositories.chunks import (
    delete_staged_chunks_for_job,
    get_published_embeddings_by_hash,
    insert_staged_chunks,
    publish_staged_chunks,
    update_staged_chunk_embeddings,
)
from app.repositories.jobs import create_job, record_job_warnings, update_job_stage
from app.repositories.repositories import (
    mark_repository_failed_if_never_ready,
    mark_repository_indexing,
)
from app.services.ingestion.fetch import FetchedRepository, fetch_repository_files
from app.worker.runner import run_job_stages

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
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    embed_batch_size: int = 32,
) -> IndexRunResult:
    """Run full indexing (fetch -> chunk -> embed -> publish) for repo under one tracked Job."""
    strategy = ChunkingStrategy(repo.chunking_strategy).value
    job: Job = create_job(session, repo_id=repo.id, job_type=JobType.INDEX_FULL)
    mark_repository_indexing(session, repo=repo)

    fetched_box: list[FetchedRepository] = []
    staged_box: list[Chunk] = []
    warnings_box: list[ChunkWarning] = []
    counts = {"reused": 0, "embedded": 0}

    def _stage_fetch() -> None:
        fetched = fetch_repository_files(
            github,
            owner=repo.github_owner,
            name=repo.github_name,
            max_source_files=max_source_files,
            max_source_mb=max_source_mb,
        )
        job.target_sha = fetched.metadata.head_sha
        session.flush()
        fetched_box.append(fetched)

    def _stage_chunk() -> None:
        fetched = fetched_box[0]
        all_records: list[ChunkRecord] = []
        all_warnings: list[ChunkWarning] = []

        total_files = len(fetched.files)
        for idx, source_file in enumerate(fetched.files, start=1):
            res = chunk_file(
                file_path=source_file.path,
                content=source_file.content,
                strategy=strategy,
                max_tokens=chunk_max_tokens,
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

    def _stage_embed() -> None:
        if not staged_box:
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

        reused_updates: list[tuple] = []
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

        for start in range(0, len(pending_chunks), embed_batch_size):
            batch = pending_chunks[start : start + embed_batch_size]
            vectors = embedder.embed_texts([c.text for c in batch])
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
        fetched = fetched_box[0]
        # Isolate publish in a savepoint so any mid-publish crash rolls back cleanly.
        with session.begin_nested():
            publish_staged_chunks(
                session,
                repo_id=repo.id,
                job_id=job.id,
                indexed_sha=fetched.metadata.head_sha,
                files_indexed=len(fetched.files),
                embedding_model=embedding_model,
                embedding_dim=embedder.dimension,
            )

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

    if finished_job.status == JobStatus.FAILED.value:
        delete_staged_chunks_for_job(session, job_id=finished_job.id)
        mark_repository_failed_if_never_ready(
            session,
            repo=repo,
            error_summary=finished_job.error_detail or "Indexing failed.",
        )

    fetched_meta = fetched_box[0].metadata if fetched_box else None
    return IndexRunResult(
        job_id=str(finished_job.id),
        status=cast(str, finished_job.status),
        indexed_sha=fetched_meta.head_sha if fetched_meta else None,
        files_indexed=len(fetched_box[0].files) if fetched_box else 0,
        chunks_total=len(staged_box),
        reused_embeddings=counts["reused"],
        new_embeddings=counts["embedded"],
        warnings_count=len(warnings_box),
        error_code=finished_job.error_code,
        error_detail=finished_job.error_detail,
    )
