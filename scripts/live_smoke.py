"""The four things a mock server cannot prove, against the live API.

    ACCELVOICE_API_KEY=... PYTHONPATH=src python scripts/live_smoke.py <24khz-mono-pcm16.wav>

The Python counterpart of the Node SDK's ``scripts/live-smoke.mjs``; what each
case proves, and what has to hold before a pass means anything, is in that
repository's ``scripts/README.md`` (accelvoice/accelvoice-node).

Exit codes are the contract: 0 every case passed, 1 a case failed, 2 a case
could not run (no key, no audio, or the service is not serving) -- a gate
that cannot reach its subject must not report success.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import time

from accelvoice import AccelvoiceClient, APIError

WAV = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SMOKE_WAV")

SESSION = {
    "audio": {"input": {
        "format": {"type": "audio/pcm", "rate": 24000},
        "transcription": {},
        "turn_detection": {"type": "semantic_vad"},
    }},
    "decisions": {"questions": [{
            "id": "reason",
            "question": "What is the caller calling about?",
            "options": [
                {"id": "connection", "text": "a connection that keeps failing"},
                {"id": "billing", "text": "a charge they question"},
                {"id": "unclear", "text": "something else, or not yet clear"},
            ],
        }]},
}


def pcm_from_canonical_wav(raw: bytes) -> bytes:
    """The audio preconditions, checked rather than trusted."""
    if raw[0:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    if raw[12:16] != b"fmt " or raw[36:40] != b"data":
        raise ValueError("not a canonical 44-byte header (extra chunks before `data`); re-encode it")
    channels, rate = struct.unpack_from("<HI", raw, 22)
    (bits,) = struct.unpack_from("<H", raw, 34)
    if (rate, channels, bits) != (24000, 1, 16):
        raise ValueError(f"need 24 kHz mono PCM16, got {rate} Hz, {channels} ch, {bits}-bit")
    return raw[44:]


async def handshake(client: AccelvoiceClient) -> str:
    async with client.connect_realtime(session=SESSION) as conn:
        print("  session_id:", conn.session_id)
        updated = conn.session_updated or {}
        print("  session_updated.type:", updated.get("type"))
        print("  server-normalized session keys:", ", ".join((updated.get("session") or {}).keys()))
        ok = isinstance(conn.session_id, str) and updated.get("type") == "session.updated"
    return "PASS" if ok else "FAIL no session.updated on connect"


async def heartbeat(client: AccelvoiceClient) -> str:
    async with client.connect_realtime(session=SESSION, heartbeat=3.0) as conn:
        print("  heartbeat running at:", conn.heartbeat, "s")
        await asyncio.sleep(12)  # four intervals, idle
        print("  after 12 s idle, closed:", conn.closed)
        if conn.closed is not False:
            return "FAIL the client closed a healthy connection"
        # The far end must answer: a local flag cannot tell us the server is alive.
        await conn.update_session(SESSION)
        echoed = await conn.recv(timeout_s=5)
        print("  server answered after the idle period:", (echoed or {}).get("type"))
        if (echoed or {}).get("type") == "error":
            err = echoed.get("error") or {}
            return f"FAIL the server refused the exchange: {err.get('message')} (code {err.get('code')})"
        if (echoed or {}).get("type") != "session.updated":
            return f"FAIL the server answered {(echoed or {}).get('type')} rather than session.updated"
    return "PASS"


async def timeout(client: AccelvoiceClient) -> str:
    async with client.connect_realtime(session=SESSION, heartbeat=0) as conn:
        try:
            event = await conn.recv(timeout_s=2)
        except TimeoutError as failed:
            print(f"  threw {type(failed).__name__}: {failed}")
            return "PASS"
        print("  recv returned instead of raising:", json.dumps(event)[:200])
        return "FAIL recv returned on an idle socket"


async def decision(client: AccelvoiceClient) -> str:
    if not WAV:
        return "SKIP no audio given: pass a 24 kHz mono PCM16 WAV as the first argument"
    with open(WAV, "rb") as f:
        pcm = pcm_from_canonical_wav(f.read())
    seen: dict = {"decision": None, "eot": None, "failures": []}

    async with client.connect_realtime(session=SESSION, heartbeat=0) as conn:
        async def read() -> None:
            async for event in conn.events(timeout_s=30):
                kind = event.get("type")
                if kind == "accelvoice.decision.updated":
                    if event.get("status") == "ready" and not seen["decision"]:
                        seen["decision"] = event
                    elif event.get("status") == "failed":
                        seen["failures"].append((event.get("error") or {}).get("message", "decision failed"))
                elif kind == "accelvoice.end_of_turn.updated" and not seen["eot"]:
                    seen["eot"] = event
                elif kind == "conversation.item.input_audio_transcription.failed":
                    seen["failures"].append((event.get("error") or {}).get("message", "transcription failed"))

        reader = asyncio.create_task(read())
        await conn.send_pcm16(pcm, chunk_ms=100, pace=True)
        # The heads advance on audio, not on time: trailing silence gives the
        # end-of-turn head something to decide on.
        await conn.send_pcm16(bytes(24_000 * 2 * 2), chunk_ms=100, pace=True)
        await conn.finish_session()
        try:
            await asyncio.wait_for(reader, 32)
        except (asyncio.TimeoutError, TimeoutError):
            reader.cancel()

    if not seen["decision"]:
        print("  no ready decision. the service said:", "; ".join(seen["failures"]) or "nothing")
        if seen["failures"]:
            return f"SKIP the service is not serving: {'; '.join(seen['failures'])}"
        return "FAIL no decision and no reason given"
    event = seen["decision"]
    print("  RAW accelvoice.decision.updated:\n" + json.dumps(event, indent=2))
    if seen["eot"]:
        print("  RAW accelvoice.end_of_turn.updated:\n" + json.dumps(seen["eot"], indent=2))
    results = event.get("results")
    if not isinstance(results, list) or not results:
        return "FAIL results is not a non-empty list at the top level"
    first = results[0]
    print("  results[0].id:", first.get("id"), "· probabilities list:", isinstance(first.get("probabilities"), list))
    numeric = all(isinstance(o.get("probability"), (int, float)) for o in first.get("options") or [])
    print("  every options[].probability numeric:", numeric)
    return "PASS" if numeric else "FAIL an options[].probability is not a number"


async def main() -> int:
    if not os.environ.get("ACCELVOICE_API_KEY"):
        print("ACCELVOICE_API_KEY is not set; nothing can be exercised against the live API.", file=sys.stderr)
        return 2
    if WAV:
        try:
            with open(WAV, "rb") as f:
                pcm_from_canonical_wav(f.read())
        except (OSError, ValueError) as failed:
            print(f"{WAV}: {failed}", file=sys.stderr)
            return 2

    results: dict[str, str] = {}
    # ACCELVOICE_BASE_URL points the run at another API endpoint.
    base = os.environ.get("ACCELVOICE_BASE_URL")
    async with AccelvoiceClient(**({"base_url": base} if base else {})) as client:
        for name, case in (("handshake", handshake), ("heartbeat", heartbeat),
                           ("timeout", timeout), ("decision", decision)):
            print(f"\n=== {name} ===")
            started = time.monotonic()
            try:
                results[name] = await case(client)
            except Exception as failed:  # a gate reports every failure, whatever its type
                detail = f"{failed} (code {failed.code})" if isinstance(failed, APIError) else str(failed)
                results[name] = f"FAIL {type(failed).__name__}: {detail}"
            print(f"  ({(time.monotonic() - started) * 1000:.0f} ms) -> {results[name]}")

    print("\n=== results ===")
    for name, verdict in results.items():
        print(f"  {name:<10} {verdict}")
    if any(v.startswith("FAIL") for v in results.values()):
        return 1
    if any(v.startswith("SKIP") for v in results.values()):
        print("\n  A case that could not run is not a case that passed; this gate has not cleared.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
