"""The ``/v1/realtime`` WebSocket: audio in, readings out."""
from __future__ import annotations

import asyncio
import base64
import json
import math
from typing import TYPE_CHECKING, Any, AsyncIterator, Literal

import aiohttp

from .errors import APIError, closed_error
from .events import RealtimeServerEvent
from .types import RealtimeSessionConfig, RealtimeSessionUpdate, SampleRate

if TYPE_CHECKING:
    from .client import AccelvoiceClient

# The input rates the realtime interface takes, as mono PCM16, and the one a
# session has when its format is left out. A frame carries at most 96,000
# bytes (128,000 base64 characters) whatever the rate.
#
# Literal, not int: it is the value `AudioFormatConfig.rate` accepts, and a
# plain int would not typecheck in the one place it is most useful.
PCM_SAMPLE_RATES: tuple[SampleRate, ...] = (8_000, 16_000, 24_000)
PCM_SAMPLE_RATE: Literal[24000] = 24_000
PCM_BYTES_PER_SECOND = 48_000  # at PCM_SAMPLE_RATE
MAX_APPEND_PCM_BYTES = 96_000
# An open session takes at most one change of its decisions a second,
# measured as the changes arrive. Two sent exactly a second apart can arrive
# closer than that when the first was held up on the way, and the second is
# then refused, so they are sent further apart than the API asks.
DECISIONS_UPDATE_INTERVAL_S = 1.25
# The close codes that end a stream cleanly. Any other close, before the
# session has finished, is the connection failing.
CLEAN_CLOSE_CODES = frozenset({1000})


def _event_error(event: RealtimeServerEvent) -> APIError:
    """The APIError an `error` event describes, whatever shape it arrived in."""
    body = event.get("error")
    return APIError(body if isinstance(body, dict) else {})


class RealtimeConnection:
    """One ``/v1/realtime`` session: audio in, server events out.

    Open it through :meth:`AccelvoiceClient.connect_realtime`, which describes
    the arguments. Send audio with :meth:`send_pcm16` or :meth:`append_audio`,
    and read what comes back with :meth:`events` — see
    :mod:`accelvoice.events` for the shapes.
    """

    def __init__(
        self,
        client: AccelvoiceClient,
        *,
        session: RealtimeSessionConfig | None = None,
        heartbeat: float = 20.0,
        handshake_timeout_s: float = 30.0,
    ) -> None:
        self.client = client
        self._initial_session = session
        self._heartbeat = heartbeat
        self._handshake_timeout_s = handshake_timeout_s
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        # The error event that arrived last, kept only while nothing else has
        # arrived since: a close describes itself with the error just before it.
        self._last_error: dict[str, Any] | None = None
        self._finished = False
        self.session_created: RealtimeServerEvent | None = None
        self.session_updated: RealtimeServerEvent | None = None
        self.session_id: str | None = None
        self._sample_rate: SampleRate = PCM_SAMPLE_RATE
        self._started = False
        self._decisions_sent_at: float | None = None
        self._decisions_lock = asyncio.Lock()

    @property
    def ws(self) -> aiohttp.ClientWebSocketResponse:
        if self._ws is None or self._ws.closed:
            raise RuntimeError("RealtimeConnection is not open")
        return self._ws

    @property
    def sample_rate(self) -> SampleRate:
        """The rate this session's audio is sent at: what
        ``audio.input.format.rate`` was set to, or :data:`PCM_SAMPLE_RATE`.
        :meth:`send_pcm16` frames and paces by it."""
        return self._sample_rate

    @property
    def heartbeat(self) -> float:
        """Seconds between pings, as configured; 0 when the heartbeat is off.

        Unlike the Node client, there is no transport here that cannot ping:
        aiohttp sends them, so a configured value is always in effect.
        """
        return self._heartbeat

    @property
    def closed(self) -> bool:
        """Whether this connection is finished: closed, failed, or never opened.

        Public because the alternative is reading ``_ws``, and a liveness
        check written against a name that does not exist passes against a dead
        socket as happily as a live one.
        """
        return self._ws is None or self._ws.closed

    async def __aenter__(self) -> RealtimeConnection:
        path = "/v1/realtime"

        self._ws = await self.client._ws_connect(
            path,
            protocols=("realtime",),
            # aiohttp reads 0 as a ping due at once with no time to answer
            # it, and drops the socket; None is its "off".
            heartbeat=self._heartbeat or None,
        )
        try:
            created = await self._expect("session.created", timeout_s=self._handshake_timeout_s)
            self.session_created = created
            session_obj = created.get("session")
            if isinstance(session_obj, dict):
                self.session_id = session_obj.get("id")
            if self._initial_session is not None:
                await self.update_session(self._initial_session)
                self.session_updated = await self._expect("session.updated", timeout_s=self._handshake_timeout_s)
            return self
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def __await__(self):
        """``conn = await client.connect_realtime(...)``, for code that closes it itself.

        The same work as entering the ``with`` block; nothing closes the
        socket for you, so :meth:`close` is yours to call. A service that owns
        the connection for its whole lifetime wants this; a script wants the
        block.
        """
        return self.__aenter__().__await__()

    async def close(self) -> None:
        if self._ws is not None:
            if not self._ws.closed:
                await self._ws.close()
            self._ws = None

    async def _expect(self, expected_type: str, *, timeout_s: float) -> RealtimeServerEvent:
        event = await self.recv(timeout_s=timeout_s)
        if event is None:
            raise ConnectionError(f"Realtime stream closed before {expected_type}")
        if event.get("type") == "error":
            raise _event_error(event)
        if event.get("type") != expected_type:
            raise RuntimeError(f"Expected {expected_type}, received {event.get('type')!r}")
        return event

    async def send_event(self, event: dict[str, Any]) -> None:
        """Send a raw typed JSON client event."""
        await self.ws.send_json(event)

    async def update_session(
        self,
        session: RealtimeSessionConfig | RealtimeSessionUpdate,
        *,
        event_id: str | None = None,
    ) -> None:
        """Configure the session, or change its decisions once it has started.

        Before the first audio, anything may be set. After it, only
        ``decisions.questions`` and ``decisions.messages`` may change; any
        other field is refused with ``session_already_started``.

        The API takes at most one change of the decisions a second, so a
        second one sent sooner waits here for its turn rather than being
        refused. The ``session.updated`` that follows echoes what was applied.
        """
        payload: dict[str, Any] = {"type": "session.update", "session": session}
        if event_id is not None:
            payload["event_id"] = event_id
        if not self._started:
            body: dict[str, Any] = dict(session)
            audio: dict[str, Any] = body.get("audio") or {}
            fmt: dict[str, Any] = (audio.get("input") or {}).get("format") or {}
            if "rate" in fmt:
                self._sample_rate = fmt["rate"]
        if not session.get("decisions"):
            await self.send_event(payload)
            return
        async with self._decisions_lock:
            loop = asyncio.get_running_loop()
            if self._started and self._decisions_sent_at is not None:
                wait = self._decisions_sent_at + DECISIONS_UPDATE_INTERVAL_S - loop.time()
                if wait > 0:
                    await asyncio.sleep(wait)
            await self.send_event(payload)
            self._decisions_sent_at = loop.time()

    async def append_audio(self, audio: bytes | str, *, event_id: str | None = None) -> None:
        """Append one mono PCM16 frame at :attr:`sample_rate` (raw bytes or base64 string)."""
        if isinstance(audio, (bytes, bytearray, memoryview)):
            raw = bytes(audio)
            if len(raw) % 2:
                raise ValueError("PCM16 audio must have an even number of bytes")
            if len(raw) > MAX_APPEND_PCM_BYTES:
                raise ValueError(f"Audio frame exceeds {MAX_APPEND_PCM_BYTES} bytes")
            encoded = base64.b64encode(raw).decode("ascii")
        elif isinstance(audio, str):
            if len(audio) > 128_000:
                raise ValueError("Base64 audio frame exceeds 128000 characters")
            encoded = audio
        else:
            raise TypeError("audio must be bytes or base64 str")
        payload: dict[str, Any] = {"type": "input_audio_buffer.append", "audio": encoded}
        if event_id is not None:
            payload["event_id"] = event_id
        await self.send_event(payload)
        self._started = True

    async def send_pcm16(
        self,
        pcm: bytes,
        *,
        chunk_ms: float = 100.0,
        pace: bool = True,
    ) -> None:
        """Stream headerless PCM16 in chunks, optionally paced in real time.

        The audio must be at the session's :attr:`sample_rate`. Headerless PCM
        carries no rate, so nothing here can check it, and a buffer at another
        rate fails silently twice over: the service hears it at the wrong
        pitch, and it is framed and paced at the wrong speed — 16 kHz audio
        sent to a 24 kHz session streams 1.5x faster than real time. The decision and end-of-turn
        readings advance on audio, so the whole turn arrives compressed, readings
        land at the wrong offsets against the words, and any latency measured
        from it is meaningless. Set ``audio.input.format.rate`` to the rate
        the audio was captured at.
        """
        if len(pcm) % 2:
            raise ValueError("PCM16 audio must have an even number of bytes")
        if not math.isfinite(chunk_ms) or not (10.0 <= chunk_ms <= 2000.0):
            raise ValueError("chunk_ms must be between 10 and 2000")
        bytes_per_second = self._sample_rate * 2
        frame_bytes = max(2, int(chunk_ms * (bytes_per_second / 1000.0)) // 2 * 2)
        frame_bytes = min(frame_bytes, MAX_APPEND_PCM_BYTES)
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        for offset in range(0, len(pcm), frame_bytes):
            chunk = pcm[offset : offset + frame_bytes]
            await self.append_audio(chunk)
            if pace:
                deadline = max(deadline, loop.time()) + len(chunk) / bytes_per_second
                delay = deadline - loop.time()
                if delay > 0:
                    await asyncio.sleep(delay)

    async def commit_audio(self, *, event_id: str | None = None) -> None:
        """Close the audio heard so far: its transcript completes and its
        decisions give a final reading. Rarely needed; turn detection does
        this for you."""
        payload: dict[str, Any] = {"type": "input_audio_buffer.commit"}
        if event_id is not None:
            payload["event_id"] = event_id
        await self.send_event(payload)

    async def finish_session(self, *, event_id: str | None = None) -> None:
        payload: dict[str, Any] = {"type": "accelvoice.session.finish"}
        if event_id is not None:
            payload["event_id"] = event_id
        await self.send_event(payload)

    async def set_playback(self, active: bool, *, event_id: str | None = None) -> None:
        """Say whether your own audio is playing to the caller.

        While it is, a turn opens only once ``turn_detection.interruption_duration_ms`` of
        sustained speech has been heard, so a cough does not interrupt the
        reply. A burst that falls short is reported as
        ``accelvoice.interruption.rejected`` and nothing else of it is sent.
        """
        payload: dict[str, Any] = {"type": "accelvoice.playback", "active": bool(active)}
        if event_id is not None:
            payload["event_id"] = event_id
        await self.send_event(payload)

    async def recv(self, *, timeout_s: float = 120.0) -> RealtimeServerEvent | None:
        """The next server event, or None once the stream has ended cleanly.

        The stream ends cleanly after ``accelvoice.session.finished`` or on
        close code 1000. Any other close raises ``ConnectionError``, and a
        close the API made on purpose (4400-4599) raises
        :class:`~accelvoice.APIError`. Raises ``TimeoutError`` if nothing
        arrives within ``timeout_s``. The
        API is quiet when the caller is: a long silence is not a fault, so a
        timeout here is worth far more than the default on a session that is
        meant to idle.
        """
        if self._ws is None:
            return None
        try:
            msg = await self._ws.receive(timeout=timeout_s)
        except asyncio.TimeoutError as exc:
            # On 3.10 asyncio's TimeoutError is its own class; raise the
            # builtin so one `except TimeoutError` covers every version and
            # every timeout this SDK raises.
            raise TimeoutError(f"No realtime event within {timeout_s} s") from exc
        if msg.type == aiohttp.WSMsgType.TEXT:
            event = json.loads(msg.data)
            kind = event.get("type")
            body = event.get("error")
            self._last_error = body if kind == "error" and isinstance(body, dict) else None
            if kind == "accelvoice.session.finished":
                self._finished = True
            return event
        if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
            # 4400-4599: the API ended the session on purpose — an account
            # limit, a session too long or an idle socket. That is an error
            # the caller must see, not the end of a stream.
            code = self._ws.close_code
            if code is not None and 4400 <= code < 4600:
                raise closed_error(code, self._last_error)
            # A session that finished, or a clean close, is the end of the
            # stream. Anything else (a dropped connection, a server fault)
            # must not read as a session that ended on purpose.
            if self._finished or code in CLEAN_CLOSE_CODES:
                return None
            raise ConnectionError(f"Realtime connection closed unexpectedly (close code {code})")
        if msg.type == aiohttp.WSMsgType.ERROR:
            raise ConnectionError("Realtime WebSocket error") from self._ws.exception()
        raise ConnectionError(f"Unexpected WebSocket message type: {msg.type!r}")

    async def events(
        self,
        *,
        timeout_s: float = 120.0,
        raise_on_error: bool = False,
    ) -> AsyncIterator[RealtimeServerEvent]:
        """Every server event, until the socket closes or the session finishes.

        Stops on ``accelvoice.session.finished``, which is the last event of a
        session finished on purpose.

        An ``error`` event is yielded like any other, because it is not fatal:
        one rejected event or one reading that failed reports there and the
        session carries on. Pass ``raise_on_error=True`` to get an
        :class:`~accelvoice.APIError` instead, for code that would rather stop
        than read past a failure.

        When the API ends the session itself — an account limit, the session's
        maximum length (``session_duration_exceeded``) or no audio for too long
        (``input_idle_timeout``) — its ``error`` event is yielded, and then an
        :class:`~accelvoice.APIError` is raised with ``close_code`` set.
        A connection that drops before the session finishes raises
        ``ConnectionError``. Nothing reconnects: a new session is the
        caller's decision.
        """
        while True:
            event = await self.recv(timeout_s=timeout_s)
            if event is None:
                return
            if raise_on_error and event.get("type") == "error":
                raise _event_error(event)
            yield event
            if event.get("type") == "accelvoice.session.finished":
                return
