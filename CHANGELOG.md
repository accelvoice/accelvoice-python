# Changelog

## 1.0.0

First published release.

### What this covers

The realtime API: one socket that takes a caller's audio and returns a
transcript, the answer to authored questions, and whether the caller has
finished their turn. Barge-in is here too — `turn_detection.interruption_duration_ms` and
`set_playback` set how much sustained speech opens a turn while your own audio is playing.

### The API

- `client.connect_realtime(...)` opens a `/v1/realtime` session. Await it when
  the caller owns the connection for its lifetime, or use it as an async
  context manager when a block should close it.
- A session configuration is in `accelvoice.types`; every field is optional
  and the server fills the rest in. The bounds in those docstrings are the
  server's — it refuses a value outside them rather than clamping it.
- What comes back is in `accelvoice.events`, one shape per event, narrowed on
  `type`.
- `APIError` carries `code`, `request_id`, `retryable` and `retry_after`.
- Every wait raises the built-in `TimeoutError`: `recv` and `events`.
- `PCM_SAMPLE_RATE`, `PCM_BYTES_PER_SECOND` and `MAX_APPEND_PCM_BYTES` state
  the one audio format the realtime interface takes.

### Known limits

- The realtime interface accepts 24 kHz mono PCM16 only; audio captured at
  another rate has to be resampled before it is sent.
- A session is configured before its first audio and not after.
- Tested on CPython 3.10 and 3.13.
