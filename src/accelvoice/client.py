"""Async client for the Accelvoice v1 realtime API."""
from __future__ import annotations

import os
from urllib.parse import urlsplit
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import aiohttp

from .errors import api_error
from .realtime import RealtimeConnection
from .types import RealtimeSessionConfig

DEFAULT_BASE_URL = "https://api.accelvoice.io"

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _checked_base_url(base_url: str) -> str:
    """The base URL, refused when it would carry the key unencrypted."""
    parts = urlsplit(base_url)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
        return base_url.rstrip("/")
    raise ValueError(
        "base_url must be https: the API key travels with every connection. "
        "Plain http is accepted only for localhost."
    )

try:
    # The package metadata is the one place the version is written down; a
    # second copy in here is a copy that disagrees with the wheel one day.
    SDK_VERSION = version("accelvoice")
except PackageNotFoundError:  # running from a source checkout, not installed
    SDK_VERSION = "0+source"


class AccelvoiceClient:
    """Async client for the Accelvoice v1 realtime API.

    Use as an async context manager:
        async with AccelvoiceClient(api_key=os.environ["ACCELVOICE_API_KEY"]) as client:
            async with client.connect_realtime(session=session) as conn:
                ...
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        resolved_key = api_key if api_key is not None else os.environ.get("ACCELVOICE_API_KEY")
        self.base_url: str = _checked_base_url(base_url)
        # No total timeout: the session carries the realtime socket, which is
        # meant to stay open for a whole conversation.
        self._timeout = aiohttp.ClientTimeout()
        self._headers: dict[str, str] = {
            "User-Agent": f"accelvoice-python/{SDK_VERSION}",
            "Accept-Encoding": "gzip, deflate",
        }
        # Sent with each connection, not held in the HTTP session's defaults.
        self._api_key: str | None = resolved_key or None
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> AccelvoiceClient:
        self._session = aiohttp.ClientSession(headers=self._headers, timeout=self._timeout)
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("Use AccelvoiceClient inside 'async with AccelvoiceClient(...) as client:'")
        return self._session

    async def _ws_connect(self, path: str, **kwargs: Any) -> Any:
        try:
            auth = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else None
            return await self.session.ws_connect(self.base_url + path, headers=auth, **kwargs)
        except aiohttp.WSServerHandshakeError as exc:
            refused = api_error(
                exc.status,
                exc.headers or {},
                message="Connection refused",
                default_code="handshake_failed",
            )
        # Raised outside the handler and with no cause: the library's own
        # exception carries the request, and the request carries the key. An
        # error tracker that serialises the chain would store it.
        raise refused from None

    # --- Realtime WebSocket ---

    def connect_realtime(
        self,
        *,
        session: RealtimeSessionConfig | None = None,
        heartbeat: float = 20.0,
        handshake_timeout_s: float = 30.0,
    ) -> RealtimeConnection:
        """Open a ``/v1/realtime`` session.

        Await it, or open it in a block that closes it for you::

            conn = await client.connect_realtime(session=session)

            async with client.connect_realtime(session=session) as conn:
                ...

        Args:
            session: The session to open with. Sent as ``session.update`` the
                moment the socket opens, and the connection waits for the
                server's ``session.updated`` before returning, so the
                configuration is in force before the first frame of audio.
            heartbeat: Seconds between pings. Keeps an idle socket alive
                through anything counting idle time, and fails the connection
                when the server stops answering.
            handshake_timeout_s: How long to wait for the socket, and then for
                each of ``session.created`` and ``session.updated``.
        """
        return RealtimeConnection(
            self,
            session=session,
            heartbeat=heartbeat,
            handshake_timeout_s=handshake_timeout_s,
        )
