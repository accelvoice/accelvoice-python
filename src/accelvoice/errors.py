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

# A new session can cure these, and only these. `lease_expired` means the
# machine serving the session was taken away, and another can serve the
# next. `quota_exceeded` and `concurrency_limit` are 429s that waiting on its
# own does not cure, which is why the status decides nothing. The server
# says so itself in `retryable` when it sends a body; this list is for a
# refusal that carried only a code.
_RETRYABLE_CODES = ("rate_limit", "capacity_exceeded", "service_unavailable", "lease_expired")
# The codes an open session ends with when nothing went wrong but time.
SESSION_ENDED_CODES = frozenset({"session_duration_exceeded", "input_idle_timeout", "session_closed"})

# What a server-ended socket's close code says, when no `error` event came
# before it: the 44xx close codes are the HTTP status plus 4000.
_STATUS_BY_CLOSE_CODE = {4401: 401, 4403: 403, 4408: 408, 4429: 429, 4503: 503}


class APIError(RuntimeError):
    """A request the API refused, with everything it said about why.

    ``str(error)`` is ``"<code>: <message> (request <request_id>)"``, so a
    log that prints only the error still says what it was and which request.
    ``message`` is the API's own words. ``request_id`` is the one to quote
    when asking about a specific failure. ``retryable`` says whether trying
    again can work at all — a rate limit or a busy service can, a spent
    allowance or a malformed request cannot — and ``retry_after``, when the
    API sent one, is how many seconds to wait first. ``close_code`` is set
    when the API ended an open session, and nothing here reconnects for you.
    """

    def __init__(
        self,
        error: Mapping[str, Any],
        *,
        status: int | None = None,
        retry_after: float | None = None,
        close_code: int | None = None,
    ) -> None:
        self.error: dict[str, Any] = dict(error)
        self.status: int | None = status if status is not None else error.get("status")
        self.type: str | None = error.get("type")
        self.code: str | None = error.get("code")
        self.message: str = str(error.get("message") or "Accelvoice API error")
        self.param: str | None = error.get("param")
        self.request_id: str | None = error.get("request_id")
        self.retry_after: float | None = retry_after
        self.close_code: int | None = close_code
        told = error.get("retryable")
        self.retryable: bool = told if isinstance(told, bool) else self.code in _RETRYABLE_CODES
        said = f"{self.code}: {self.message}" if self.code else self.message
        super().__init__(f"{said} (request {self.request_id})" if self.request_id else said)

    @property
    def session_ended(self) -> bool:
        """Whether the API ended an open session the way sessions end.

        It ran its full length, heard no audio for too long, or was closed
        with no reason given. The call it served may well go on, in a new
        session; nothing went wrong that waiting or retrying would change.
        """
        return self.close_code is not None and self.code in SESSION_ENDED_CODES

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
    # A socket handshake carries no body, so the same words come as headers.
    if not error.get("request_id"):
        error["request_id"] = headers.get("X-Request-ID")
    if not error.get("code"):
        error["code"] = headers.get("X-Accelvoice-Error-Code") or _CODE_BY_STATUS.get(status, default_code)
    if not error.get("message"):
        error["message"] = headers.get("X-Accelvoice-Error-Message") or f"{message or 'Refused'}: HTTP {status}"
    return APIError(error, status=status, retry_after=_retry_after(headers.get("Retry-After")))


def closed_error(close_code: int, last_error: Mapping[str, Any] | None) -> APIError:
    """The error for a session the API ended, from the `error` event it sent first."""
    error = dict(last_error or {})
    status = error.get("status") or _STATUS_BY_CLOSE_CODE.get(close_code)
    if not error.get("code"):
        error["code"] = _CODE_BY_STATUS.get(status or 0, "session_closed")
    if not error.get("message"):
        error["message"] = f"The API closed the session (close code {close_code})."
    return APIError(error, status=status, close_code=close_code)
