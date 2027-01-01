"""Unit and wire-protocol tests for the Accelvoice v1 Python SDK."""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import unittest
from unittest import mock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from accelvoice import APIError, AccelvoiceClient


SESSION: dict = {"audio": {"input": {"transcription": {}}}}


def make_mock_v1_app() -> web.Application:
    app = web.Application()
    state: dict = {
        "ws_received": [],
        "last_headers": {},
    }
    app["state"] = state

    # Keys that stand for an account in a given state, refused the way the
    # API refuses a socket handshake: no body reaches the client, only these
    # headers, so they are all the SDK has to go on.
    refusals = {
        "Bearer av_live_spent": (429, {
            "X-Accelvoice-Error-Code": "quota_exceeded",
            "X-Accelvoice-Error-Message": "Your audio credits are used up. Add credits at https://console.accelvoice.io/billing.",
            "X-Request-ID": "req_spent"}),
        "Bearer av_live_busy": (429, {
            "X-Accelvoice-Error-Code": "rate_limit",
            "X-Accelvoice-Error-Message": "Too many sessions started this minute.",
            "X-Request-ID": "req_busy", "Retry-After": "7"}),
        "Bearer av_live_full": (429, {
            "X-Accelvoice-Error-Code": "concurrency_limit",
            "X-Accelvoice-Error-Message": "Too many sessions are open at once.",
            "X-Request-ID": "req_full"}),
    }

    def require_auth(request: web.Request) -> None:
        state["last_headers"] = dict(request.headers)
        auth = request.headers.get("Authorization", "")
        if auth in refusals:
            status, headers = refusals[auth]
            assert status == 429
            raise web.HTTPTooManyRequests(headers=headers)
        if auth in ("Bearer av_live_idle", "Bearer av_live_cut", "Bearer av_live_crash", "Bearer av_live_stale",
                    "Bearer av_live_late"):
            return
        if auth != "Bearer av_live_test":
            raise web.HTTPUnauthorized(
                text=json.dumps({
                    "error": {
                        "message": "Invalid API key",
                        "type": "authentication_error",
                        "param": None,
                        "code": "unauthorized",
                    }
                }),
                content_type="application/json",
                headers={"X-Request-ID": "req_auth_fail", "X-Accelvoice-Error-Code": "unauthorized",
                         "X-Accelvoice-Error-Message": "Invalid API key"},
            )

    async def realtime_ws(request: web.Request) -> web.WebSocketResponse:
        require_auth(request)
        state["query"] = dict(request.query)
        ws = web.WebSocketResponse(protocols=("realtime",))
        await ws.prepare(request)
        await ws.send_json({
            "type": "session.created",
            "session": {
                "id": "sess_ws_1",
                "model": "accel1",
            },
        })
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            ev = json.loads(msg.data)
            state["ws_received"].append(ev)
            kind = ev["type"]
            if kind == "session.update":
                await ws.send_json({"type": "session.updated", "session": ev["session"]})
                auth = request.headers.get("Authorization")
                if auth == "Bearer av_live_idle":
                    # How the API ends a session it will not keep open: the
                    # error first, then a close code of 4000 + the status.
                    await ws.send_json({"type": "error", "event_id": "evt_1", "error": {
                        "code": "input_idle_timeout", "status": 408, "retryable": False,
                        "message": "No audio arrived for 30 seconds, so the session was closed.",
                        "request_id": "req_idle"}})
                    await ws.close(code=4408)
                    break
                if auth == "Bearer av_live_cut":
                    await ws.close(code=4408)
                    break
                if auth == "Bearer av_live_crash":
                    # A server fault: the socket closes without the session finishing.
                    await ws.close(code=1011)
                    break
                if auth == "Bearer av_live_stale":
                    # A refused event the session carries on past, then a close
                    # with no error of its own.
                    await ws.send_json({"type": "error", "error": {
                        "code": "invalid_request", "status": 400, "message": "An earlier refusal."}})
                    await ws.send_json({"type": "accelvoice.decision.updated", "status": "ready"})
                    await ws.close(code=4408)
                    break
            elif kind == "accelvoice.session.finish" and request.headers.get("Authorization") == "Bearer av_live_late":
                await ws.send_json({"type": "accelvoice.session.finished", "status": "completed"})
                await ws.close(code=1011)
                break
            elif kind == "input_audio_buffer.append":
                pcm = base64.b64decode(ev["audio"])
                await ws.send_json({"type": "accelvoice.decision.updated", "status": "ready", "bytes": len(pcm)})
            elif kind == "accelvoice.session.finish":
                await ws.send_json({"type": "accelvoice.session.finished", "request_event_id": ev.get("event_id"), "status": "completed"})
                await ws.close()
                break
        return ws

    async def client_secrets(request: web.Request) -> web.Response:
        state["last_headers"] = dict(request.headers)
        body = await request.json()
        state["ticket_body"] = body
        if request.headers.get("Authorization") != "Bearer av_live_test":
            return web.json_response({"error": {"code": "unauthorized", "message": "Invalid API key",
                                                "request_id": "req_t"}}, status=401)
        if body.get("origin") == "https://elsewhere.example":
            return web.json_response({"error": {"code": "invalid_request", "param": "origin",
                                                "message": "Browser origin is not allowed"}}, status=400)
        return web.json_response({"value": "ek_test", "expires_at": 1_700_000_060, "session": body["session"]})

    app.router.add_get("/v1/realtime", realtime_ws)
    app.router.add_post("/v1/realtime/client_secrets", client_secrets)
    return app


class AccelvoicePythonSDKTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.app = make_mock_v1_app()
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.base_url = str(self.server.make_url("")).rstrip("/")

    async def asyncTearDown(self) -> None:
        await self.server.close()

    async def test_a_browser_ticket_is_minted_with_the_key_for_an_origin(self) -> None:
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            ticket = await client.create_browser_ticket(
                origin="https://app.example", session=SESSION, expires_in=30)
        self.assertEqual(ticket["value"], "ek_test")
        self.assertEqual(ticket["session"], SESSION)
        state = self.app["state"]
        self.assertEqual(state["last_headers"]["Authorization"], "Bearer av_live_test")
        self.assertEqual(state["ticket_body"], {
            "origin": "https://app.example", "session": SESSION,
            "expires_after": {"anchor": "created_at", "seconds": 30}})

    async def test_a_ticket_left_to_the_api_default_sends_no_expiry(self) -> None:
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            await client.create_browser_ticket(origin="https://app.example", session=SESSION)
        self.assertNotIn("expires_after", self.app["state"]["ticket_body"])

    async def test_a_refused_ticket_is_an_api_error_with_its_code(self) -> None:
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.create_browser_ticket(origin="https://elsewhere.example", session=SESSION)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.code, "invalid_request")
        async with AccelvoiceClient("wrong_key", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.create_browser_ticket(origin="https://app.example", session=SESSION)
        self.assertEqual(ctx.exception.code, "unauthorized")

    async def test_a_refused_key_is_an_api_error_with_its_code(self) -> None:
        async with AccelvoiceClient("wrong_key", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            self.assertEqual(ctx.exception.status, 401)
            self.assertEqual(ctx.exception.code, "unauthorized")
            self.assertEqual(ctx.exception.request_id, "req_auth_fail")
            self.assertEqual(str(ctx.exception), "unauthorized: Invalid API key (request req_auth_fail)")

    async def test_a_refused_handshake_says_what_the_api_said(self) -> None:
        async with AccelvoiceClient("av_live_spent", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            spent = ctx.exception
            self.assertEqual(str(spent), "quota_exceeded: Your audio credits are used up. Add credits at "
                             "https://console.accelvoice.io/billing. (request req_spent)")
            self.assertEqual(spent.message, "Your audio credits are used up. Add credits at "
                             "https://console.accelvoice.io/billing.")
            self.assertEqual((spent.status, spent.code, spent.request_id), (429, "quota_exceeded", "req_spent"))
            self.assertFalse(spent.retryable)
            self.assertIsNone(spent.retry_after)

    async def test_a_rate_limit_is_retryable_after_the_seconds_the_api_gave(self) -> None:
        async with AccelvoiceClient("av_live_busy", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            self.assertEqual(ctx.exception.code, "rate_limit")
            self.assertTrue(ctx.exception.retryable)
            self.assertEqual(ctx.exception.retry_after, 7.0)

    async def test_too_many_open_sessions_is_not_retryable(self) -> None:
        async with AccelvoiceClient("av_live_full", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            self.assertEqual(ctx.exception.code, "concurrency_limit")
            self.assertFalse(ctx.exception.retryable)

    async def test_a_session_the_api_ends_raises_its_error_after_the_event(self) -> None:
        async with AccelvoiceClient("av_live_idle", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                seen = []
                with self.assertRaises(APIError) as ctx:
                    async for event in conn.events():
                        seen.append(event["type"])
                # The error event is still read like any other, then the close raises.
                self.assertEqual(seen, ["error"])
                ended = ctx.exception
                self.assertEqual((ended.code, ended.status, ended.close_code), ("input_idle_timeout", 408, 4408))
                self.assertFalse(ended.retryable)
                self.assertEqual(ended.request_id, "req_idle")
                self.assertTrue(conn.closed)

    async def test_a_close_code_alone_still_raises(self) -> None:
        async with AccelvoiceClient("av_live_cut", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                with self.assertRaises(APIError) as ctx:
                    await conn.recv(timeout_s=5)
                self.assertEqual((ctx.exception.status, ctx.exception.close_code), (408, 4408))
                self.assertFalse(ctx.exception.retryable)

    async def test_a_connection_that_drops_before_the_session_finishes_raises(self) -> None:
        async with AccelvoiceClient("av_live_crash", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                with self.assertRaises(ConnectionError) as ctx:
                    async for _ in conn.events():
                        pass
                self.assertIn("1011", str(ctx.exception))

    async def test_any_close_after_the_session_finished_ends_the_stream(self) -> None:
        async with AccelvoiceClient("av_live_late", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                await conn.finish_session()
                self.assertEqual((await conn.recv(timeout_s=5))["type"], "accelvoice.session.finished")
                self.assertIsNone(await conn.recv(timeout_s=5))

    async def test_a_close_is_not_described_by_an_older_error(self) -> None:
        async with AccelvoiceClient("av_live_stale", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                with self.assertRaises(APIError) as ctx:
                    async for _ in conn.events():
                        pass
                self.assertEqual((ctx.exception.code, ctx.exception.status, ctx.exception.close_code),
                                 ("session_closed", 408, 4408))
                self.assertNotIn("earlier", str(ctx.exception))

    async def test_a_refused_connection_does_not_carry_the_key(self) -> None:
        import traceback

        key = "av_live_secret_key"
        async with AccelvoiceClient(key, base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            failed = ctx.exception
            self.assertIsNone(failed.__cause__)
            self.assertIsNone(failed.__context__)
            told = [repr(failed), str(failed), repr(failed.__dict__),
                    "".join(traceback.format_exception(failed))]
            for text in told:
                self.assertNotIn(key, text)
            self.assertNotIn(key, repr(client))

    async def test_realtime_websocket_streaming(self) -> None:
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            async with client.connect_realtime(
                session=SESSION,
            ) as conn:
                self.assertEqual(conn.session_id, "sess_ws_1")
                self.assertEqual(conn.session_updated["type"], "session.updated")
                self.assertEqual(self.app["state"]["query"], {}, "the URL carries no query")

                # Stream 100 ms of 24 kHz mono PCM16 (4800 bytes) without sleeping
                await conn.send_pcm16(b"\x10\x00" * 2400, chunk_ms=100, pace=False)
                await conn.finish_session(event_id="fin_1")

                seen = [ev async for ev in conn.events()]
                types = [ev["type"] for ev in seen]
                self.assertEqual(
                    types,
                    ["accelvoice.decision.updated", "accelvoice.session.finished"],
                )
                self.assertEqual(seen[0]["bytes"], 4800)
                self.assertEqual(seen[1]["request_event_id"], "fin_1")

    async def test_audio_is_framed_and_paced_at_the_session_rate(self) -> None:
        """8 kHz audio paced as 24 kHz would arrive three times too fast."""
        session = {**SESSION, "audio": {"input": {"format": {"type": "audio/pcm", "rate": 8000}}}}
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            async with client.connect_realtime(session=session) as conn:
                self.assertEqual(conn.sample_rate, 8000)
                loop = asyncio.get_running_loop()
                started = loop.time()
                # 300 ms at 8 kHz, in 100 ms frames of 1600 bytes
                await conn.send_pcm16(b"\x00\x00" * 2400, chunk_ms=100)
                self.assertGreater(loop.time() - started, 0.28)
                await conn.finish_session()
                sizes = [ev["bytes"] for ev in [e async for e in conn.events()]
                         if ev["type"] == "accelvoice.decision.updated"]
                self.assertEqual(sizes, [1600, 1600, 1600])
                # The rate is the session's from its first audio on.
                await conn.update_session({"audio": {"input": {"format": {"type": "audio/pcm", "rate": 24000}}}})
                self.assertEqual(conn.sample_rate, 8000)

    async def test_decisions_change_mid_session_at_most_once_a_second(self) -> None:
        """A second change inside the second waits for it, rather than being refused."""
        question = {"id": "q", "question": "Is it?", "options": [{"id": "y", "text": "Yes"}]}
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                loop = asyncio.get_running_loop()
                # Before the first audio nothing is held back.
                started = loop.time()
                await conn.update_session({"decisions": {"questions": [question]}})
                await conn.update_session({"decisions": {"questions": [question]}})
                self.assertLess(loop.time() - started, 0.5)

                await conn.append_audio(b"\x00\x00" * 240)
                with mock.patch("accelvoice.realtime.DECISIONS_UPDATE_INTERVAL_S", 0.3):
                    started = loop.time()
                    await conn.update_session({"decisions": {"messages": [{"role": "user", "content": "hi"}]}})
                    await conn.update_session({"decisions": {"questions": [question]}})
                    await conn.update_session({"decisions": {"questions": [question]}})
                    self.assertGreaterEqual(loop.time() - started, 0.55)
                await asyncio.sleep(0.1)  # for the server to have read the last one
                sent = [ev["session"] for ev in self.app["state"]["ws_received"] if ev["type"] == "session.update"]
                self.assertEqual(len(sent), 6)

    async def test_a_session_ended_by_time_says_so(self) -> None:
        async with AccelvoiceClient("av_live_idle", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION) as conn:
                with self.assertRaises(APIError) as ctx:
                    async for _ in conn.events():
                        pass
        self.assertTrue(ctx.exception.session_ended)
        self.assertFalse(APIError({"code": "input_idle_timeout"}).session_ended, "no session was open")
        self.assertFalse(APIError({"code": "quota_exceeded"}, close_code=4429).session_ended)

    async def test_a_connection_can_be_awaited_and_closed_by_its_owner(self) -> None:
        """A service holding the connection for its lifetime has no block to be in."""
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            conn = await client.connect_realtime(session=SESSION)
            try:
                self.assertEqual(conn.session_id, "sess_ws_1")
            finally:
                await conn.close()

    async def test_a_connection_says_whether_it_is_alive_publicly(self) -> None:
        """A liveness check against a name that does not exist proves nothing.

        A live Node test asserted `!conn.closed` when the field was `_closed`,
        so it read `!undefined` and would have passed against a dead socket.
        Both SDKs expose it.
        """
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            conn = await client.connect_realtime(session=SESSION)
            self.assertIs(conn.closed, False)
            await conn.close()
            self.assertIs(conn.closed, True)

    async def test_heartbeat_zero_turns_the_heartbeat_off(self) -> None:
        """0 is documented as off; aiohttp reads it as a ping due at once.

        Passed through as 0, the socket died within a second with a bare
        "Realtime WebSocket error".
        """
        async with AccelvoiceClient("av_live_test", base_url=self.base_url) as client:
            async with client.connect_realtime(session=SESSION, heartbeat=0) as conn:
                with self.assertRaises(TimeoutError):
                    await conn.recv(timeout_s=1.5)
                self.assertIs(conn.closed, False)

    def test_connect_realtime_offers_exactly_the_connection_arguments(self) -> None:
        """Two signatures for one set of options; this is what keeps them one set."""
        from accelvoice import RealtimeConnection

        on_client = inspect.signature(AccelvoiceClient.connect_realtime).parameters
        on_connection = inspect.signature(RealtimeConnection.__init__).parameters
        self.assertEqual(
            [(n, p.default) for n, p in on_client.items() if n != "self"],
            [(n, p.default) for n, p in on_connection.items() if n not in ("self", "client")],
        )


if __name__ == "__main__":
    unittest.main()
