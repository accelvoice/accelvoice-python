# Accelvoice Python SDK (`accelvoice`)

Documentation: [accelvoice.io/docs/python](https://accelvoice.io/docs/python)

Official Python 3.10+ async SDK for the **Accelvoice v1 realtime API**.

One socket carries a caller's audio in and three things out, while they are
still speaking: a transcript, the answer to questions you author, and whether
they have finished their turn.

## Installation

```bash
pip install accelvoice
```

Or from a checkout of this repository:

```bash
pip install .
```

## Quickstart

Audio goes in as mono PCM16 at 8, 16 or 24 kHz. Readings come back several
times a second.

```python
import asyncio
from accelvoice import AccelvoiceClient

SESSION = {
    # Three features, each off until it is named.
    "audio": {
        "input": {
            # 8000, 16000 or 24000: the rate your audio was captured at.
            "format": {"type": "audio/pcm", "rate": 24000},
            # Add "language": "fr" when you know it, or "auto" to detect it. Leave it out for no transcript.
            "transcription": {},
            # A pause closes the turn only when the caller sounds finished.
            # Leave it out and nothing is reported about turns.
            "turn_detection": {"type": "semantic_vad"},
        },
    },
    "decisions": {
        "questions": [{
            "id": "cancel",
            "question": "Does the caller want to cancel?",
            "options": [{"id": "yes", "text": "Yes"}, {"id": "no", "text": "No"}],
        }],
    },
}

async def main():
    # Reads ACCELVOICE_API_KEY from the environment by default
    async with AccelvoiceClient() as client:
        async with client.connect_realtime(session=SESSION) as conn:
            await conn.send_pcm16(pcm_24khz_bytes, chunk_ms=100, pace=True)
            await conn.finish_session()

            async for event in conn.events():
                if event["type"] == "accelvoice.decision.updated" and event["status"] == "ready":
                    for result in event["results"]:
                        best = max(result["options"], key=lambda option: option["probability"])
                        print(f"{result['id']}: {best['id']} ({best['probability']:.2f})")
                elif event["type"] == "accelvoice.end_of_turn.updated" and event["status"] == "eot":
                    print("the caller has finished")
                elif event["type"] == "conversation.item.input_audio_transcription.completed":
                    print("transcript:", event["transcript"])

asyncio.run(main())
```

Set `rate` to the rate the audio was captured at, and send it as it is:
telephone audio is 8 kHz, and resampling it first adds nothing. Headerless
PCM carries no rate, so the SDK cannot check it: audio at a rate other than
the session's is heard at the wrong pitch *and* paced at the wrong speed, so
a 16 kHz buffer in a 24 kHz session streams 1.5x fast and every reading lands
at the wrong point in the sentence. `conn.sample_rate` is the rate
`send_pcm16` paces by.

Each transcript event — `accelvoice.transcript.updated` and
`conversation.item.input_audio_transcription.completed` — carries
`language`, the two-letter code it was transcribed in. With `transcription.language` set to a
language, that is the language you set. Set to `"auto"`, or left out, it is
the one detected, which can change as the caller goes on. The language in
force is echoed in `session.updated` as `transcription.language`: the two
letters you set, or `"auto"`.

Every event shape is in [`accelvoice/events.py`](./src/accelvoice/events.py),
and everything a session can ask for in
[`accelvoice/types.py`](./src/accelvoice/types.py).

## Questions

A question is answered from the audio, not from a transcript of it. So it can
be about **what** was said — what the caller wants — or about **how** it was
said: whether they sound hesitant, hurried or upset. The wording of the
question and of its options is the whole specification.

Limits the API enforces:

| | |
| --- | --- |
| Questions on a session | up to 10 |
| Question and option text | 3000 characters in all, across every question on the session |
| Options on a question | 2 to 26 |
| Ids | a question's `id` is unique in the session, an option's within its question; none starts with `__accelvoice` |
| `decisions.window_ms` | 2000 to 60000, 30000 by default |
| `decisions.messages` | up to 6, and 2000 characters in all |
| `decisions.interval_ms` | 250 to 1000, 250 by default |
| `decisions.audio` | `"speech"` or `"all"`, `"speech"` by default; fixed once audio starts |
| `decisions.reset_each_turn` | `true` or `false`, false by default; needs `turn_detection` |
| `turn_detection.silence_duration_ms` (`server_vad`) | 800 to 5000, 800 by default |
| `turn_detection.threshold` (`server_vad`) | 0 to 1, 0.5 by default |
| `turn_detection.prefix_padding_ms` (`server_vad`) | 0 to 2000, 320 by default |
| `turn_detection.interruption_duration_ms` | 160 to 480 in steps of 80, 320 by default |
| One audio frame | at most 2000 ms |

A value outside a limit is refused, not clamped.

### During the call

After the first audio, only the decisions change: new questions, the
conversation as it now stands, or both, in one `update_session`. The list of
messages you send replaces the last one, so send the whole conversation each
time, its last six turns at most. Nothing of the conversation is sent unless
you send it.

```python
await conn.update_session({"decisions": {
    "questions": questions,
    "messages": [
        {"role": "assistant", "content": "Would you like to cancel?"},
        {"role": "user", "content": "Yes"},
    ],
}})
```

The API takes one such change a second; a second call sooner waits for its
turn. Any other field is refused with `session_already_started`.

## Turns

`turn_detection` is the one place that decides what closes a turn:

- Left out, or `None` — off. The transcript and decisions you asked for still stream, but
  nothing is reported about turns: no `speech_started` / `speech_stopped`
  and no end-of-turn reading.
- `{"type": "server_vad"}` — silence closes the turn, finished or not.
  `silence_duration_ms` is how much: 800 to 5000, 800 by default.
- `{"type": "semantic_vad"}` — a pause closes the turn only when the caller
  sounds finished. A pause in mid-thought is held open, and speech that
  resumes continues the same turn and the same transcript.
  `accelvoice.end_of_turn.updated` reports the reading (`eot` or `hold`).
  `eagerness` sets how quickly a pause closes: `high` holds a pause up to
  1.5 s, `medium` 2.5 s, `low` 4 s and needs more certainty; `auto`, the
  default, is `medium`.

The end-of-turn reading, and `features.end_of_turn` in
`accelvoice.session.finished`, come only with `semantic_vad`.

A decision reads the last `decisions.window_ms` of audio, whatever turns that
covers, so an answer given in one turn can still be read in the next. Set
`decisions.reset_each_turn` and every turn's readings start with no memory of
the audio before it. It needs `turn_detection` to know where a turn starts.

Decisions are read while someone is speaking. To ask about music or any
other sound between speech, set `decisions.audio` to `"all"` before the first
audio, and the questions are read on all of it. Turn detection and the
transcript are unchanged.

## Barge-in

If your application plays audio to the caller, say when:

```python
await conn.set_playback(True)    # your reply starts
await conn.set_playback(False)   # it ends
```

While audio is playing, a turn opens only after `turn_detection.interruption_duration_ms`
(320 by default) of sustained speech, so a cough does not interrupt the
reply. A burst that falls short arrives as `accelvoice.interruption.rejected`.

## Browser tickets

A browser connects to the realtime API with a one-use ticket, never with the
API key. Mint the ticket on your server and give the page only its value:

```python
ticket = await client.create_browser_ticket(
    origin="https://app.example.com",  # the page's exact origin
    session=session,                    # the whole session the page will have
    expires_in=30,                      # seconds, 10 to 60; 60 when left out
)
# respond with ticket["value"] only, with Cache-Control: no-store
```

A ticket opens one connection, only from its origin, and only for a short
time; mint a new one for each connection. It carries the whole session; the
page may change only `decisions.questions` and `decisions.messages`. The page connects with the JavaScript SDK
(`npm install accelvoice`): `connectRealtime({ ticket })`.

## Two ways to hold a connection

```python
# A script: the block closes it.
async with client.connect_realtime(session=SESSION) as conn:
    ...

# A service that holds it open for its whole life: close it yourself.
conn = await client.connect_realtime(session=SESSION)
```

## Errors and timeouts

A connection the API refuses raises `APIError`, which carries the `code`, the
`request_id` to quote when asking about it, and `retryable` — whether trying
again can work at all. Any wait that runs out raises the built-in
`TimeoutError`.

```python
from accelvoice import APIError

try:
    conn = await client.connect_realtime(session=SESSION)
except APIError as failed:
    if failed.retryable:
        await asyncio.sleep(failed.retry_after or 1)
    else:
        raise
```

An `error` event on the socket is not fatal — one refused event reports there
and the session carries on. Its `error.code` says what kind of thing was
wrong (`unknown_field`, `out_of_range`, `too_many_items`, `duplicate_id`, …)
and `error.param` says where. Pass `events(raise_on_error=True)` for code
that would rather stop.

A session the API ends itself — `session_duration_exceeded` when it reached
its maximum length, `input_idle_timeout` when no audio came for too long,
or an account limit — sends its `error` event and closes the socket;
`events()` then raises `APIError` with `close_code` set (4408 for those two).
Nothing reconnects for you. `session_ended` is true when the session ended the
way sessions end — by time, by silence, or closed with no reason given — so
the call can go on in a new session.

A connection that drops before the session finishes — a network fault, or a
server that stopped answering — raises the built-in `ConnectionError`. Only
close code 1000, or any close after `accelvoice.session.finished`, ends
`events()` quietly.

`retryable` is true only for `rate_limit`, `capacity_exceeded`,
`service_unavailable` and `lease_expired` (the machine serving the session
was taken away; a new session is served by another). A spent allowance
(`quota_exceeded`) or too many open sessions (`concurrency_limit`) needs
something other than waiting.

**Keep your API key on your server.** It is an account credential; do not
ship it in a browser or a mobile app.

## Examples

Runnable scripts are in [`examples/`](examples/). `realtime_analysis.py` streams
a mono PCM16 WAV file at 8, 16 or 24 kHz to `/v1/realtime` and prints what comes back.
They are in this repository only, and are not part of the installed package.

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

Apache-2.0. This licence covers this client library; use of the Accelvoice API
itself is governed by the [Accelvoice terms of service](https://accelvoice.io).
