"""Background worker polling loop with stale-lease recovery and graceful shutdown."""

import logging
import os
import signal
import socket
import time
from datetime import UTC, datetime
from types import FrameType

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.db.readiness import verify_startup_embedding_dimension
from app.db.session import create_db_engine, create_session_factory
from app.providers.embeddings.base import EmbeddingClient
from app.providers.embeddings.gemini import GeminiEmbeddingClient
from app.providers.github.base import GitHubClient
from app.providers.github.http import HttpGitHubClient
from app.providers.llm.base import LLMClient
from app.providers.llm.gemini import GeminiLLMClient
from app.repositories.jobs import recover_stale_running_jobs
from app.services.guides.service import process_next_guide_job
from app.services.ingestion.pipeline import process_next_queued_job

logger = logging.getLogger(__name__)


def run_worker_cycle(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    github: GitHubClient,
    embedder: EmbeddingClient,
    llm: LLMClient | None,
    settings: Settings,
    now: datetime | None = None,
) -> bool:
    """Recover expired job leases, then process at most one queued indexing or guide job.

    Returns True if a job was claimed and executed, False when the queue was idle.
    """
    with session_factory() as session:
        requeued, failed = recover_stale_running_jobs(session, now=now or datetime.now(UTC))
        if requeued or failed:
            session.commit()
            logger.warning(
                "Recovered stale worker leases",
                extra={"worker_id": worker_id, "requeued": requeued, "failed": failed},
            )
        else:
            session.rollback()

    index_result = process_next_queued_job(
        session_factory,
        worker_id=worker_id,
        github=github,
        embedder=embedder,
        embedding_model=settings.embedding_model,
        chunk_max_tokens=settings.chunk_max_tokens,
        cpp_extensions=settings.cpp_extension_tuple,
        max_source_files=settings.max_source_files,
        max_source_mb=settings.max_source_mb,
        embed_batch_size=min(settings.embed_batch_size, 100),
        lease_seconds=settings.job_lease_seconds,
    )
    if index_result is not None:
        return True

    if llm is not None:
        guide_result = process_next_guide_job(
            session_factory,
            worker_id=worker_id,
            embedder=embedder,
            llm=llm,
            lease_seconds=settings.job_lease_seconds,
        )
        if guide_result is not None:
            return True

    return False


def main() -> None:
    """Run the production background worker until SIGINT or SIGTERM."""
    settings = load_settings()
    configure_logging(settings.log_level)

    if not settings.embedding_api_key:
        raise RuntimeError("EMBEDDING_API_KEY must be set to run the worker process.")

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)

    github = HttpGitHubClient(
        token=settings.github_server_token,
        api_version=settings.github_api_version,
    )
    embedder = GeminiEmbeddingClient(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=min(settings.embed_batch_size, 100),
        max_retries=settings.embed_max_retries,
    )
    llm: GeminiLLMClient | None = None
    if settings.llm_api_key:
        llm = GeminiLLMClient(
            api_key=settings.llm_api_key,
            model=settings.llm_model or "gemini-3.8-flash",
            timeout_seconds=max(float(settings.llm_timeout_seconds), 60.0),
            max_retries=settings.llm_max_retries,
            max_concurrency=settings.llm_max_concurrency,
        )
    else:
        logger.warning("LLM_API_KEY is not set; worker will process indexing jobs only.")

    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    running = True

    def _stop(_signum: int, _frame: FrameType | None) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    logger.info("Worker started", extra={"worker_id": worker_id})

    try:
        while running:
            worked = run_worker_cycle(
                session_factory,
                worker_id=worker_id,
                github=github,
                embedder=embedder,
                llm=llm,
                settings=settings,
            )
            if not worked and running:
                time.sleep(2.0)
    finally:
        github.close()
        embedder.close()
        if llm is not None:
            llm.close()
        engine.dispose()
        logger.info("Worker stopped", extra={"worker_id": worker_id})


if __name__ == "__main__":
    main()
