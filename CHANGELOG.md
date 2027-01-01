# Changelog

## Unreleased

- A connection that closes before the session finishes now raises
  `ConnectionError`, instead of ending `events()` as if the session had
  finished. Only close code 1000 (`CLEAN_CLOSE_CODES`), or any close after
  `accelvoice.session.finished`, ends the stream quietly. A close the API
  makes on purpose (4400-4599) still raises `APIError`.
- The `APIError` for such a close is described by the `error` event just
  before it, never by an older one the session had carried on past.
- `lease_expired` is retryable: the machine serving the session was taken
  away, and a new session is served by another.
- `SESSION_ENDED_CODES`, `DECISIONS_UPDATE_INTERVAL_S`, `CLEAN_CLOSE_CODES`
  and `AnalysisFeatures` are importable from `accelvoice`.

## 1.3.0

- `decisions.audio` chooses which audio the questions are read on.
  `"speech"`, the default, reads them only while someone is speaking, as
  before. `"all"` reads them on all of the audio, including music and other
  sounds between speech. It is fixed once audio starts.
- `client.create_browser_ticket(origin=..., session=..., expires_in=...)`
  mints a one-use ticket for a browser to open one realtime session with,
  so the API key stays on your server.

## 1.2.0

The first release. Earlier versions were withdrawn before anyone relied on
them.

### What this covers

The realtime API: one socket that takes a caller's audio and returns a
transcript, the answers to questions you write, and whether the caller has
finished their turn. Barge-in is here too: `turn_detection.interruption_duration_ms`
and `set_playback` set how much sustained speech opens a turn while your own
audio is playing.

### The API

- `client.connect_realtime(...)` opens a `/v1/realtime` session. Await it when
  the caller owns the connection for its lifetime, or use it as an async
  context manager when a block should close it.
- The session configuration is typed in `accelvoice.types`. The bounds in
  those docstrings are the server's: it refuses a value outside them rather
  than clamping it. `schema/realtime-session.schema.json` is the API's own
  definition of a session, and the tests hold the types and the README to it.
- Audio is mono PCM16 at 8, 16 or 24 kHz, set in `audio.input.format.rate`.
  `conn.sample_rate` is the session's rate, and `send_pcm16` frames and paces
  by it. `PCM_SAMPLE_RATES` lists the three rates and `PCM_SAMPLE_RATE` is the
  default.
- `transcription.interim_results` streams the turn's text while the caller
  speaks. Every transcript event carries `language`: the one set in
  `transcription.language`, or the one detected when it is `"auto"` or left
  out.
- The decisions change during a call: `update_session({"decisions": ...})`
  sends new questions, the conversation as it now stands, or both. A change
  sent within a second of the last waits for its turn.
- What comes back is in `accelvoice.events`, one type per event, narrowed on
  `type`.
- `APIError` carries `code`, `message`, `request_id`, `retryable`,
  `retry_after` and `close_code`. A session the API ends itself yields its
  `error` event and then raises; `session_ended` says it ended the way
  sessions end, so the call can go on in a new one. Nothing reconnects for
  you.
- Every wait raises the built-in `TimeoutError`: `recv` and `events`.

### Known limits

- Audio settings are fixed once the first audio is sent; the decisions are
  the part of a session that changes during a call.
- Tested on CPython 3.10 and 3.13.
