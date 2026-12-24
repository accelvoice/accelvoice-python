"""The promises this SDK makes that the Node one makes too.

Two SDKs for one API diverge quietly: a default on one side only, an error
type that differs, a required field one of them lets through. Each test here
is one of those, and the Node suite has its counterpart in
``tests/contract.test.mjs``.
"""
from __future__ import annotations

import asyncio
import inspect
import re
import unittest
from pathlib import Path
from typing import get_args, get_type_hints

import accelvoice
from accelvoice import AccelvoiceClient, APIError
from accelvoice.errors import api_error


class HeadersStub(dict):
    """A response's headers, as aiohttp hands them over: case-insensitive."""

    def get(self, name, default=None):  # noqa: A003 - matching Mapping.get
        for key, value in self.items():
            if key.lower() == name.lower():
                return value
        return default


class ContractTest(unittest.TestCase):
    def test_a_refused_request_reports_the_same_code_whichever_route_refused_it(self):
        """One builder for every route, so a 429 is a 429 wherever it came from."""
        for status, code in ((401, "unauthorized"), (403, "forbidden"),
                             (429, "rate_limit"), (503, "service_unavailable")):
            with self.subTest(status=status):
                err = api_error(status, HeadersStub())
                self.assertEqual(err.code, code)
                self.assertEqual(err.status, status)
        self.assertTrue(api_error(429, HeadersStub()).retryable)
        self.assertFalse(api_error(400, HeadersStub()).retryable)
        spent = api_error(429, HeadersStub({"X-Accelvoice-Error-Code": "quota_exceeded"}))
        self.assertFalse(spent.retryable)

        with_retry = api_error(503, HeadersStub({"Retry-After": "12", "X-Request-ID": "req_7"}))
        self.assertEqual(with_retry.retry_after, 12.0)
        self.assertEqual(with_retry.request_id, "req_7")

        # What the API itself said wins over anything inferred from the status.
        told = api_error(429, HeadersStub(), {"error": {"code": "concurrency_limit", "message": "slow down"}})
        self.assertEqual(told.code, "concurrency_limit")
        self.assertEqual(str(told), "concurrency_limit: slow down")
        self.assertFalse(told.retryable)

        # Exactly three codes are worth retrying; every other is not.
        for code in ("rate_limit", "capacity_exceeded", "service_unavailable"):
            self.assertTrue(APIError({"code": code}).retryable, code)
        for code in ("quota_exceeded", "concurrency_limit", "entitlement_expired", "account_suspended",
                     "session_duration_exceeded", "input_idle_timeout", "lease_expired", "unauthorized"):
            self.assertFalse(APIError({"code": code}).retryable, code)
        # The server's own word on it wins, either way.
        self.assertFalse(APIError({"code": "rate_limit", "retryable": False}).retryable)
        self.assertTrue(APIError({"code": "something_new", "retryable": True}).retryable)

        # A handshake that was refused without a code of its own says so.
        self.assertEqual(
            api_error(500, HeadersStub(), default_code="handshake_failed").code,
            "handshake_failed",
        )

    def test_a_session_names_three_features_and_each_is_set_in_one_place(self):
        """The whole of what a session can ask for, so an addition is a decision."""
        self.assertEqual(
            set(accelvoice.RealtimeSessionConfig.__annotations__),
            {"model", "audio", "decisions"},
        )
        self.assertEqual(
            get_args(get_type_hints(accelvoice.RealtimeSessionConfig)["model"]), ("accel1",))
        self.assertEqual(set(accelvoice.RealtimeAudioConfig.__annotations__), {"input"})
        self.assertEqual(
            set(accelvoice.RealtimeAudioInputConfig.__annotations__),
            {"format", "transcription", "turn_detection"},
        )
        self.assertEqual(set(accelvoice.TranscriptionConfig.__annotations__), {"language", "interim_results"})
        # Everything about decisions is in `decisions`; asking is what turns it on.
        self.assertEqual(
            set(get_type_hints(accelvoice.DecisionsConfig)),
            {"questions", "messages", "window_ms", "interval_ms", "reset_each_turn"},
        )
        self.assertEqual(accelvoice.DecisionsConfig.__required_keys__, {"questions"})
        self.assertEqual(
            set(accelvoice.ServerVADConfig.__annotations__),
            {"type", "threshold", "prefix_padding_ms", "silence_duration_ms", "interruption_duration_ms"},
        )
        self.assertEqual(
            set(accelvoice.SemanticVADConfig.__annotations__),
            {"type", "eagerness", "interruption_duration_ms"},
        )
        # Barge-in sets how much speech opens a turn while audio plays, which
        # a cascade running its own text-to-speech needs.
        self.assertIn("set_playback", dir(accelvoice.RealtimeConnection))
        # Nothing private is exported. `__version__` is a dunder, not a
        # private name, so it is not what this is looking for.
        self.assertEqual(
            [name for name in accelvoice.__all__
             if name.startswith("_") and not name.startswith("__")],
            [],
        )

    def test_the_version_is_the_package_version_not_a_copy_of_it(self):
        self.assertEqual(accelvoice.__version__, accelvoice.SDK_VERSION)
        client = AccelvoiceClient("k")
        self.assertEqual(
            client._headers["User-Agent"], f"accelvoice-python/{accelvoice.SDK_VERSION}"
        )

    def test_a_base_url_that_would_send_the_key_unencrypted_is_refused(self):
        for base_url in ("http://api.example.com", "ws://api.example.com", "api.example.com"):
            with self.assertRaises(ValueError):
                AccelvoiceClient("k", base_url=base_url)
        for base_url in ("https://api.example.com", "http://localhost:8080",
                         "http://127.0.0.1:8080", "http://[::1]:8080"):
            AccelvoiceClient("k", base_url=base_url)

    def test_one_timeout_type_covers_every_wait(self):
        """`recv` raised asyncio's own TimeoutError on 3.10, which the builtin does not catch there."""
        source = inspect.getsource(accelvoice.RealtimeConnection.recv)
        self.assertIn("raise TimeoutError(", source)
        self.assertIn("except asyncio.TimeoutError", source)

    def test_the_sample_rate_is_exported_and_not_a_number_to_be_retyped(self):
        self.assertEqual(accelvoice.PCM_SAMPLE_RATE, 24_000)
        self.assertEqual(accelvoice.PCM_BYTES_PER_SECOND, 48_000)
        self.assertEqual(accelvoice.MAX_APPEND_PCM_BYTES, 96_000)

    def test_both_sdks_know_the_same_events(self):
        """One API, so one list. Each SDK typing its own subset is how they drift."""
        node_dts = Path(__file__).resolve().parents[2] / "nodejs-sdk" / "src" / "index.d.ts"
        if not node_dts.exists():
            self.skipTest("accelvoice-node is not checked out beside this repository (as nodejs-sdk/)")
        text = node_dts.read_text()

        def node_literals(after: str) -> set[str]:
            block = text.split(after, 1)[1].split(";", 1)[0]
            return set(re.findall(r"'([a-z_0-9.]+)'", block))

        self.assertEqual(
            node_literals("export type OtherRealtimeEventType ="),
            set(get_args(accelvoice.OtherRealtimeEventType)),
        )

        # And the shapes each spells out, named the same thing on both sides.
        # `from __future__ import annotations` leaves these as strings until
        # get_type_hints resolves them.
        named_here = {
            get_args(get_type_hints(event)["type"])[0]
            for event in (accelvoice.DecisionUpdated, accelvoice.EndOfTurnUpdated,
                          accelvoice.TranscriptUpdated, accelvoice.SessionFinished,
                          accelvoice.TranscriptionDelta, accelvoice.TranscriptionCompleted,
                          accelvoice.SessionCreated, accelvoice.SessionUpdated,
                          accelvoice.ErrorEvent)
        }
        # Only the events half: a session's own `type: 'server_vad'` is a
        # discriminator too, and not an event.
        events_half = text.split("// What comes back", 1)[1]
        named_there = set(re.findall(r"^  type: '([a-z_0-9.]+)';$", events_half, re.M))
        self.assertEqual(named_here, named_there)

    def test_every_event_carries_its_type_as_a_required_literal(self):
        """What makes the union narrow, and what it shipped without.

        A type checker narrows a union of TypedDicts only on a tag it knows is
        always present, and only when no member's tag is a plain `str`. With
        `total=False` throughout and a `type: str` fallback in the union,
        nothing narrowed at all: `event["results"]` after a check on
        `event["type"]` was an error against every shape.
        """
        events = (accelvoice.DecisionUpdated, accelvoice.EndOfTurnUpdated,
                  accelvoice.TranscriptUpdated, accelvoice.SessionFinished,
                  accelvoice.TranscriptionDelta, accelvoice.TranscriptionCompleted,
                  accelvoice.SessionCreated, accelvoice.SessionUpdated,
                  accelvoice.ErrorEvent, accelvoice.OtherRealtimeEvent)
        for event in events:
            with self.subTest(event=event.__name__):
                self.assertIn("type", event.__required_keys__)
                tag = get_type_hints(event)["type"]
                self.assertTrue(get_args(tag), f"{event.__name__}.type must be a Literal")

        # The loose shape stays out of the union: its `str` tag matches every
        # literal, which is what stopped the narrowing before.
        members = get_args(accelvoice.RealtimeServerEvent)
        self.assertIn(accelvoice.OtherRealtimeEvent, members)
        self.assertNotIn(accelvoice.RealtimeEvent, members)
        self.assertEqual(len(members), len(events))

    def test_the_sample_rate_is_the_literal_the_config_accepts(self):
        """A plain int would not typecheck in `AudioFormatConfig.rate`."""
        tag = get_type_hints(accelvoice.AudioFormatConfig)["rate"]
        self.assertEqual(get_args(tag), (8000, 16000, 24000))
        self.assertEqual(accelvoice.PCM_SAMPLE_RATES, get_args(tag))
        self.assertEqual(accelvoice.PCM_SAMPLE_RATE, 24000)

    def test_a_reading_is_typed_by_its_named_fields(self):
        decision = set(accelvoice.DecisionUpdated.__annotations__)
        self.assertIn("status", decision)
        self.assertIn("results", decision)
        # A reading carries its scores beside the option and positionally, and
        # the service's own argmax beside them. All three are in one live
        # payload; `selected_option_id` was undocumented until one was read.
        self.assertEqual(
            set(accelvoice.DecisionResult.__annotations__),
            {"id", "options", "probabilities", "selected_option_id"},
        )
        self.assertIn("probability", accelvoice.ScoredOption.__annotations__)


if __name__ == "__main__":
    unittest.main()

