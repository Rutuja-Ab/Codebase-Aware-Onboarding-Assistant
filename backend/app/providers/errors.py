"""Provider error taxonomy separating transient (retryable) from permanent failures."""

from app.core.errors import ErrorCode


class ProviderError(Exception):
    """Base error raised by external provider clients (GitHub, LLM, embeddings)."""

    def __init__(
        self,
        *,
        code: ErrorCode,
        message: str,
        is_transient: bool,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.is_transient = is_transient
        self.retry_after = retry_after


class TransientProviderError(ProviderError):
    """Temporary failure (timeout, 429 rate limit, 5xx) safe to retry with backoff."""

    def __init__(
        self,
        *,
        code: ErrorCode,
        message: str,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            is_transient=True,
            retry_after=retry_after,
        )


class PermanentProviderError(ProviderError):
    """Non-retryable failure (404, 401, private repo, dimension mismatch, invalid input)."""

    def __init__(self, *, code: ErrorCode, message: str) -> None:
        super().__init__(
            code=code,
            message=message,
            is_transient=False,
            retry_after=None,
        )
