"""Example: stream an 8, 16 or 24 kHz mono PCM16 WAV file to Accelvoice /v1/realtime.

Usage:
    export ACCELVOICE_API_KEY="av_live_..."
    python examples/realtime_analysis.py sample_24k.wav
"""
from __future__ import annotations

import argparse
import asyncio
import json
import wave

from accelvoice import PCM_SAMPLE_RATES, APIError, AccelvoiceClient, RealtimeSessionConfig


async def run(wav_path: str, base_url: str) -> None:
    with wave.open(wav_path, "rb") as wf:
        rate = wf.getframerate()
        if rate not in PCM_SAMPLE_RATES or (wf.getnchannels(), wf.getsampwidth(), wf.getcomptype()) != (
            1, 2, "NONE",
        ):
            raise ValueError(f"Expected uncompressed mono PCM16 WAV at one of {PCM_SAMPLE_RATES} Hz")
        pcm = wf.readframes(wf.getnframes())

    session: RealtimeSessionConfig = {
        "audio": {
            "input": {
                "format": {"type": "audio/pcm", "rate": rate},
                "transcription": {},
                # A pause closes the turn only when the caller sounds finished.
                "turn_detection": {"type": "semantic_vad"},
            },
        },
        "decisions": {
            "questions": [{
                "id": "cancel_intent",
                "question": "Does the caller want to cancel?",
                "options": [
                    {"id": "yes", "text": "Yes"},
                    {"id": "no", "text": "No"},
                ],
            }],
        },
    }

    async with AccelvoiceClient(base_url=base_url) as client:
        async with client.connect_realtime(session=session) as conn:
            print("Connected:", conn.session_id)

            async def sender() -> None:
                await conn.send_pcm16(pcm, chunk_ms=100, pace=True)
                await conn.finish_session()

            task = asyncio.create_task(sender())
            try:
                async for event in conn.events():
                    if event["type"] == "accelvoice.decision.updated" and event.get("status") == "ready":
                        for result in event.get("results", []):
                            best = max(result["options"], key=lambda option: option["probability"])
                            print(f"{result['id']}: {best['id']} ({best['probability']:.2f})")
                    else:
                        print(json.dumps(event))
                await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", help="Path to an 8, 16 or 24 kHz mono PCM16 WAV file")
    parser.add_argument("--base-url", default="https://api.accelvoice.io")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.wav, args.base_url))
    except APIError as err:
        raise SystemExit(f"APIError [{err.status}/{err.code}]: {err}") from None


if __name__ == "__main__":
    main()
