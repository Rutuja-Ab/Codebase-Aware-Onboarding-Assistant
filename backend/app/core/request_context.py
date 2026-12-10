"""Request-scoped context propagation (request ID) using contextvars."""

from contextvars import ContextVar, Token

_request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id() -> str:
    """Return the active request ID, or an empty string outside a request."""
    return _request_id_var.get()


def set_request_id(request_id: str) -> Token[str]:
    """Bind a request ID to the current async/thread context."""
    return _request_id_var.set(request_id)


def reset_request_id(token: Token[str]) -> None:
    """Restore the previous request ID context using the token from set_request_id."""
    _request_id_var.reset(token)
