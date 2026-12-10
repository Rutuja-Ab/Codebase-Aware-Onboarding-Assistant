"""Background worker placeholder (job claiming and stage runner arrive in Phase 3)."""

import logging
import signal
import time
from pathlib import Path
from types import FrameType

from app.core.config import load_settings
from app.core.logging import configure_logging

logger = logging.getLogger(__name__)


def main() -> None:
    """Validate configuration and wait for shutdown in the Phase 1 placeholder worker."""
    settings = load_settings(env_file=Path(".env"))
    configure_logging(settings.log_level)
    logger.info("Worker placeholder started (pipeline implemented in Phase 3)")

    running = True

    def _stop(_signum: int, _frame: FrameType | None) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    while running:
        time.sleep(1.0)

    logger.info("Worker placeholder stopped")


if __name__ == "__main__":
    main()
