"""Unit and wire-protocol tests for the Accelvoice v1 Python SDK."""
from __future__ import annotations

import base64
import inspect
import json
import unittest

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

    def require_auth(request: web.Request) -> None:
        state["last_headers"] = dict(request.headers)
        if request.headers.get("Authorization") != "Bearer av_live_test":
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
                headers={"X-Request-ID": "req_auth_fail", "X-Accelvoice-Error-Code": "unauthorized"},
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
            elif kind == "input_audio_buffer.append":
                pcm = base64.b64decode(ev["audio"])
                await ws.send_json({"type": "accelvoice.decision.updated", "status": "ready", "bytes": len(pcm)})
            elif kind == "accelvoice.session.finish":
                await ws.send_json({"type": "accelvoice.session.finished", "request_event_id": ev.get("event_id"), "status": "completed"})
                await ws.close()
                break
        return ws

    app.router.add_get("/v1/realtime", realtime_ws)
    return app


class AccelvoicePythonSDKTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.app = make_mock_v1_app()
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.base_url = str(self.server.make_url("")).rstrip("/")

    async def asyncTearDown(self) -> None:
        await self.server.close()

    async def test_a_refused_key_is_an_api_error_with_its_code(self) -> None:
        async with AccelvoiceClient("wrong_key", base_url=self.base_url) as client:
            with self.assertRaises(APIError) as ctx:
                await client.connect_realtime(session=SESSION)
            self.assertEqual(ctx.exception.status, 401)
            self.assertEqual(ctx.exception.code, "unauthorized")
            self.assertEqual(ctx.exception.request_id, "req_auth_fail")
            self.assertEqual(str(ctx.exception), "Connection refused: HTTP 401, unauthorized")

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
