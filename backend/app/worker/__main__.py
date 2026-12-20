"""Background worker polling loop with stale-lease recovery and graceful shutdown."""

import logging
import os
import signal
import socket
import threading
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
from app.repositories.jobs import has_pending_jobs, recover_stale_running_jobs
from app.services.guides.service import process_next_guide_job
from app.services.ingestion.pipeline import process_next_queued_job
from app.services.repos.maintenance import LazyCleanupCoordinator

logger = logging.getLogger(__name__)
_DEFAULT_MAX_IDLE_BACKOFF_SECONDS = 360.0


def compute_idle_backoff_seconds(
    *,
    poll_seconds: float,
    idle_streak: int,
    max_seconds: float = _DEFAULT_MAX_IDLE_BACKOFF_SECONDS,
) -> float:
    """Compute bounded exponential idle sleep so sleeping DBs like Neon can suspend."""
    base = max(0.05, float(poll_seconds))
    exponent = max(0, min(idle_streak, 10))
    return float(min(max_seconds, base * float(2**exponent)))


class InProcessWorker:
    """Optional background worker thread running inside the FastAPI process (Render free tier)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: Settings,
        github: GitHubClient | None = None,
        embedder: EmbeddingClient | None = None,
        llm: LLMClient | None = None,
        worker_id: str | None = None,
        max_backoff_seconds: float = _DEFAULT_MAX_IDLE_BACKOFF_SECONDS,
        cleanup_coordinator: LazyCleanupCoordinator | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._injected_github = github
        self._injected_embedder = embedder
        self._injected_llm = llm
        self._cleanup_coordinator = cleanup_coordinator
        self._github: GitHubClient | None = None
        self._embedder: EmbeddingClient | None = None
        self._llm: LLMClient | None = None
        self._owns_github = False
        self._owns_embedder = False
        self._owns_llm = False
        self._worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-inproc"
        self._max_backoff_seconds = max_backoff_seconds
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Initialize provider clients (when needed) and launch the daemon polling thread."""
        if self._thread is not None and self._thread.is_alive():
            return

        if self._injected_github is not None:
            self._github = self._injected_github
        else:
            self._github = HttpGitHubClient(
                token=self._settings.github_server_token,
                api_version=self._settings.github_api_version,
            )
            self._owns_github = True

        if self._injected_embedder is not None:
            self._embedder = self._injected_embedder
        else:
            if not self._settings.embedding_api_key:
                raise RuntimeError("EMBEDDING_API_KEY must be set to run worker in process.")
            self._embedder = GeminiEmbeddingClient(
                api_key=self._settings.embedding_api_key,
                model=self._settings.embedding_model,
                dimension=self._settings.embedding_dim,
                batch_size=min(self._settings.embed_batch_size, 100),
                max_retries=self._settings.embed_max_retries,
            )
            self._owns_embedder = True

        if self._injected_llm is not None:
            self._llm = self._injected_llm
        elif self._settings.llm_api_key:
            self._llm = GeminiLLMClient(
                api_key=self._settings.llm_api_key,
                model=self._settings.llm_model or "gemini-3.8-flash",
                timeout_seconds=max(float(self._settings.llm_timeout_seconds), 60.0),
                max_retries=self._settings.llm_max_retries,
                max_concurrency=self._settings.llm_max_concurrency,
            )
            self._owns_llm = True

        self._stop_event.clear()
        self._wake_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="codetrace-in-process-worker",
            daemon=True,
        )
        self._thread.start()
        logger.info("In-process worker started", extra={"worker_id": self._worker_id})

    def wake(self) -> None:
        """Signal the worker thread to check the queue immediately."""
        self._wake_event.set()

    def stop(self, *, timeout_seconds: float = 5.0) -> None:
        """Signal graceful stop, join the thread, and close any owned HTTP clients."""
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_seconds)
        self._thread = None

        if self._owns_github and self._github is not None:
            close_fn = getattr(self._github, "close", None)
            if callable(close_fn):
                close_fn()
        if self._owns_embedder and self._embedder is not None:
            close_fn = getattr(self._embedder, "close", None)
            if callable(close_fn):
                close_fn()
        if self._owns_llm and self._llm is not None:
            close_fn = getattr(self._llm, "close", None)
            if callable(close_fn):
                close_fn()
        logger.info("In-process worker stopped", extra={"worker_id": self._worker_id})

    def _run_loop(self) -> None:
        assert self._github is not None
        assert self._embedder is not None
        idle_streak = 0
        while not self._stop_event.is_set():
            self._wake_event.clear()
            worked = False
            try:
                worked = run_worker_cycle(
                    self._session_factory,
                    worker_id=self._worker_id,
                    github=self._github,
                    embedder=self._embedder,
                    llm=self._llm,
                    settings=self._settings,
                )
            except Exception:
                logger.exception(
                    "In-process worker cycle failed; backing off",
                    extra={"worker_id": self._worker_id},
                )

            if self._stop_event.is_set():
                break

            if worked:
                idle_streak = 0
                if self._cleanup_coordinator is not None:
                    self._cleanup_coordinator.run_if_due(
                        self._session_factory,
                        interval_hours=self._settings.cleanup_interval_hours,
                    )
                continue

            queue_has_pending = False
            try:
                with self._session_factory() as check_session:
                    queue_has_pending = has_pending_jobs(check_session)
            except Exception:
                logger.warning("Pending job check failed; backing off", exc_info=True)
                queue_has_pending = True

            if not queue_has_pending:
                # Park with zero DB queries until an API enqueue calls wake() or shutdown.
                self._wake_event.wait()
                idle_streak = 0
                continue

            delay = compute_idle_backoff_seconds(
                poll_seconds=float(self._settings.worker_poll_seconds),
                idle_streak=idle_streak,
                max_seconds=self._max_backoff_seconds,
            )
            idle_streak += 1
            self._wake_event.wait(timeout=delay)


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

    engine = create_db_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        ssl_require=settings.db_ssl_require,
    )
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
