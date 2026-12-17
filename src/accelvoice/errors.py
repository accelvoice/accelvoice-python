"""What the v1 API raises, and the one place a response becomes an error."""
from __future__ import annotations

from typing import Any, Mapping

# The code to report when a refused request carried no code of its own. The
# status is all there is to go on at that point.
_CODE_BY_STATUS = {
    401: "unauthorized",
    403: "forbidden",
    429: "rate_limit",
    503: "service_unavailable",
}

# Waiting can cure these. `quota_exceeded` is also a 429 and waiting does not
# cure it, which is why the status alone decides nothing.
_RETRYABLE_CODES = ("rate_limit", "concurrency_limit", "capacity_exceeded", "service_unavailable")


class APIError(RuntimeError):
    """A request the API refused, with everything it said about why.

    ``request_id`` is the one to quote when asking about a specific failure.
    ``retryable`` says whether trying again can work at all — a rate limit or
    a busy service can, a malformed request cannot — and ``retry_after``, when
    the API sent one, is how long to wait.
    """

    def __init__(
        self,
        error: Mapping[str, Any],
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        message = str(error.get("message") or "Accelvoice API error")
        super().__init__(message)
        self.error: dict[str, Any] = dict(error)
        self.status: int | None = status if status is not None else error.get("status")
        self.type: str | None = error.get("type")
        self.code: str | None = error.get("code")
        self.param: str | None = error.get("param")
        self.request_id: str | None = error.get("request_id")
        self.retry_after: float | None = retry_after
        self.retryable: bool = bool(error.get("retryable") or self.code in _RETRYABLE_CODES)

    def __repr__(self) -> str:
        return (
            f"APIError(status={self.status!r}, type={self.type!r}, "
            f"code={self.code!r}, param={self.param!r}, request_id={self.request_id!r}, "
            f"message={str(self)!r})"
        )


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def api_error(
    status: int,
    headers: Mapping[str, str],
    body: Any = None,
    *,
    message: str | None = None,
    default_code: str = "http_error",
) -> APIError:
    """Build the error for a refused response, however little it said.

    Every route and the WebSocket handshake go through here, so a 429 reports
    the same code and the same ``retry_after`` whichever one refused.
    """
    error = body.get("error") if isinstance(body, dict) else None
    error = dict(error) if isinstance(error, dict) else {}
    error.setdefault("request_id", headers.get("X-Request-ID"))
    error.setdefault(
        "code",
        headers.get("X-Accelvoice-Error-Code") or _CODE_BY_STATUS.get(status, default_code),
    )
    # A refusal that said nothing in words still says what it was: a log that
    # prints only the message can tell a wrong key from a full service.
    error.setdefault("message", f"{message or 'Refused'}: HTTP {status}, {error['code']}")
    return APIError(error, status=status, retry_after=_retry_after(headers.get("Retry-After")))
