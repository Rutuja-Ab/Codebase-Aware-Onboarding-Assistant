"""In-process sliding-window abuse throttling (API §9.2, ARCHITECTURE §8.4)."""

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from enum import StrEnum


class RateLimitBucket(StrEnum):
    """Traffic buckets defined in API §9.2."""

    AUTH = "auth"
    EXPENSIVE = "expensive"
    GENERAL = "general"


_EXPENSIVE_SUFFIXES = ("/reindex", "/guides", "/messages", "/retry")


def classify_rate_limit_bucket(method: str, path: str) -> RateLimitBucket | None:
    """Map HTTP method and route path to its abuse-throttle bucket (or None for health/assets)."""
    if path in ("/healthz", "/readyz") or path.startswith("/assets/"):
        return None
    if path.startswith("/api/v1/auth/"):
        return RateLimitBucket.AUTH
    if method.upper() == "POST":
        if path == "/api/v1/repos" or path.endswith(_EXPENSIVE_SUFFIXES):
            return RateLimitBucket.EXPENSIVE
    return RateLimitBucket.GENERAL


class SlidingWindowRateLimiter:
    """Thread-safe 60-second sliding-window rate limiter keyed by (bucket, subject)."""

    def __init__(
        self,
        *,
        window_seconds: float = 60.0,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self._window = window_seconds
        self._clock = clock_fn
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check_and_record(
        self,
        *,
        bucket: RateLimitBucket,
        subject_key: str,
        limit: int,
    ) -> int | None:
        """Allow request and return None, or return retry_after seconds when throttled."""
        if limit <= 0:
            return max(1, math.ceil(self._window))

        now = self._clock()
        cutoff = now - self._window
        key = (bucket.value, subject_key)

        with self._lock:
            window_hits = self._hits[key]
            while window_hits and window_hits[0] <= cutoff:
                window_hits.popleft()

            if len(window_hits) >= limit:
                oldest = window_hits[0]
                return max(1, math.ceil(self._window - (now - oldest)))

            window_hits.append(now)
            return None
