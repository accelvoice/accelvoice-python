"""The events the v1 realtime socket sends, as the shapes they arrive in.

A server event that the API adds after this release still arrives — it is a
``RealtimeEvent`` with its ``type`` and whatever else it carries. Narrow on
``type`` to get one of the shapes below.
"""
from __future__ import annotations

from typing import Any, Literal, TypedDict


class ScoredOption(TypedDict, total=False):
    """One option of an authored question, with the score it was given.

    ``probability`` is present on every option of a ``ready`` reading.
    ``text`` is echoed back for the options that were authored with one.
    """

    id: str
    text: str
    probability: float


class DecisionResult(TypedDict, total=False):
    """One authored question's answer, scored across its options.

    ``options`` carries the score beside the option it belongs to;
    ``probabilities`` is the same numbers in the order the options were
    authored, for code that would rather index than look up. A live payload
    carries both, with identical values in the same order — use whichever
    reads better, not both.

    ``selected_option_id`` is the service's own argmax. Reading it saves
    computing one, at the cost of trusting the service's tie-breaking rather
    than your own.
    """

    id: str
    options: list[ScoredOption]
    probabilities: list[float]
    selected_option_id: str


class AudioWindow(TypedDict):
    """The stretch of input audio a reading was made over."""

    start_ms: int
    end_ms: int


# `ready` is the only status whose results are worth reading. `pending` is the
# model warming up and `no_input` is silence. A reading the model could not
# make is skipped, not reported.
AnalysisStatus = Literal["ready", "pending", "no_input"]


class _DecisionUpdatedTag(TypedDict):
    type: Literal["accelvoice.decision.updated"]


class DecisionUpdated(_DecisionUpdatedTag, total=False):
    """``accelvoice.decision.updated`` — the answer so far.

    Sent on every update while a turn is open, long before the transcript is
    final. ``results`` is empty unless ``status`` is ``ready``. ``final`` is
    true on the one reading made as the turn closes, over the whole of it.
    """

    status: AnalysisStatus
    results: list[DecisionResult]
    final: bool
    window: AudioWindow
    item_id: str
    elapsed_ms: float
    event_id: str


class _EndOfTurnUpdatedTag(TypedDict):
    type: Literal["accelvoice.end_of_turn.updated"]


class EndOfTurnUpdated(_EndOfTurnUpdatedTag, total=False):
    """``accelvoice.end_of_turn.updated`` — has the caller finished, or only paused?

    Reported only under ``semantic_vad``, where it decides when a turn closes:
    ``status`` is ``eot`` when ``probability`` has reached ``threshold`` and
    ``hold`` while a pause is held open. ``threshold`` is the bar
    ``eagerness`` picked: 0.5 for ``high``, 0.6 for ``medium`` and ``auto``,
    0.75 for ``low``.

    It matters most when the caller goes quiet. The reading at that moment
    tells a finished sentence from a pause in the middle of one, which a
    silence timer cannot.
    """

    status: Literal["eot", "hold"]
    probability: float
    threshold: float
    item_id: str
    window: AudioWindow
    event_id: str


class _TranscriptUpdatedTag(TypedDict):
    type: Literal["accelvoice.transcript.updated"]


class TranscriptUpdated(_TranscriptUpdatedTag, total=False):
    """``accelvoice.transcript.updated`` — an interim transcript: the turn's text as it grows.

    ``status`` is ``provisional`` until ``final`` is true. Opt in with
    ``audio.input.transcription.interim_results``.

    ``language`` is the two-letter code the text was transcribed in: the one
    set in ``transcription.language``, or the one detected, which can change
    as the caller goes on. ``language_confidence`` is how sure the API is of
    it, 0 to 1; 1 when it was set.
    """

    status: Literal["provisional", "completed", "failed"]
    text: str
    final: bool
    view: str
    segment_id: str
    item_id: str
    window: AudioWindow
    language: str
    language_confidence: float
    event_id: str


class AnalysisFeatures(TypedDict, total=False):
    """How each feature finished, one entry per feature that was asked for."""

    transcription: str
    # "failed" when at least one decision in the session was lost; the
    # session itself still completed.
    decisions: str
    # Only under semantic_vad.
    end_of_turn: str


class _SessionFinishedTag(TypedDict):
    type: Literal["accelvoice.session.finished"]


class SessionFinished(_SessionFinishedTag, total=False):
    """``accelvoice.session.finished`` — the last event on the socket.

    Answers ``accelvoice.session.finish``. ``events()`` stops when it arrives.
    ``features`` says how each feature that was asked for finished.
    """

    status: Literal["completed", "failed"]
    request_event_id: str
    through_audio_ms: int
    features: AnalysisFeatures
    event_id: str


class _TranscriptionDeltaTag(TypedDict):
    type: Literal["conversation.item.input_audio_transcription.delta"]


class TranscriptionDelta(_TranscriptionDeltaTag, total=False):
    """``conversation.item.input_audio_transcription.delta`` — new text only.

    ``delta`` is the text added since the last one, not the transcript so far.
    """

    delta: str
    item_id: str
    content_index: int
    event_id: str


class _TranscriptionCompletedTag(TypedDict):
    type: Literal["conversation.item.input_audio_transcription.completed"]


class TranscriptionCompleted(_TranscriptionCompletedTag, total=False):
    """``conversation.item.input_audio_transcription.completed`` — the turn's text.

    ``language`` is the two-letter code the turn was transcribed in: the one
    set in ``transcription.language``, or the one detected.
    ``language_confidence`` is how sure the API is of it, 0 to 1; 1 when it
    was set.
    """

    transcript: str
    item_id: str
    content_index: int
    language: str
    language_confidence: float
    event_id: str


class _SessionCreatedTag(TypedDict):
    type: Literal["session.created"]


class SessionCreated(_SessionCreatedTag, total=False):
    """``session.created`` — the first event, carrying the session's id."""

    session: dict[str, Any]
    event_id: str


class _SessionUpdatedTag(TypedDict):
    type: Literal["session.updated"]


class SessionUpdated(_SessionUpdatedTag, total=False):
    """``session.updated`` — the session as the server normalized it.

    Worth reading: the server fills in every default and this is what it
    chose, not what was sent.
    """

    session: dict[str, Any]
    event_id: str


class _ErrorEventTag(TypedDict):
    type: Literal["error"]


class ErrorEvent(_ErrorEventTag, total=False):
    """``error`` — one request was refused. The session stays open.

    ``error.code`` says what kind of thing was wrong and is the field to
    branch on: ``unknown_field``, ``out_of_range``, ``too_many_items``, ``nothing_requested``,
    ``duplicate_id``, ``unsupported_event``, ``session_already_started``,
    ``input_audio_buffer_commit_empty`` and the rest. ``error.param`` says
    where, and ``error.message`` is for a person.

    Some end the session: ``session_duration_exceeded`` (the session reached
    its maximum length) and ``input_idle_timeout`` (no audio for too long)
    arrive with status 408 and the socket then closes with 4408; an account
    limit closes it with 4000 plus its status. ``events()`` raises after them.

    It is about something the client sent, and it is not fatal: the socket
    goes on. A decision the model could not compute is not reported here; it
    is skipped, and the next reading arrives as usual. ``events(raise_on_error=True)`` turns it into an
    :class:`~accelvoice.APIError` for code that would rather stop.
    """

    error: dict[str, Any]
    event_id: str


class _SpeechStartedTag(TypedDict):
    type: Literal["input_audio_buffer.speech_started"]


class SpeechStarted(_SpeechStartedTag, total=False):
    """``input_audio_buffer.speech_started`` — a turn opened.

    ``audio_start_ms`` is where in the session's audio the speech began.
    """

    event_id: str
    item_id: str
    audio_start_ms: int


class _SpeechStoppedTag(TypedDict):
    type: Literal["input_audio_buffer.speech_stopped"]


class SpeechStopped(_SpeechStoppedTag, total=False):
    """``input_audio_buffer.speech_stopped`` — the turn's speech ended.

    ``audio_end_ms`` is where in the session's audio it ended.
    """

    event_id: str
    item_id: str
    audio_end_ms: int


class _AudioCommittedTag(TypedDict):
    type: Literal["input_audio_buffer.committed"]


class AudioCommitted(_AudioCommittedTag, total=False):
    """``input_audio_buffer.committed`` — the audio heard so far was closed as one item."""

    event_id: str
    item_id: str


class _TranscriptionFailedTag(TypedDict):
    type: Literal["conversation.item.input_audio_transcription.failed"]


class TranscriptionFailed(_TranscriptionFailedTag, total=False):
    """``conversation.item.input_audio_transcription.failed`` — no transcript for this item.

    ``error`` says why, in the shape of an ``error`` event's.
    """

    event_id: str
    item_id: str
    content_index: int
    error: dict[str, Any]


class _InterruptionPendingTag(TypedDict):
    type: Literal["accelvoice.interruption.pending"]


class InterruptionPending(_InterruptionPendingTag, total=False):
    """``accelvoice.interruption.pending`` — the caller started speaking over your audio.

    Sent while playback is active; the turn opens only if the speech lasts
    ``turn_detection.interruption_duration_ms``.
    """

    event_id: str
    item_id: str
    audio_start_ms: int


class _InterruptionRejectedTag(TypedDict):
    type: Literal["accelvoice.interruption.rejected"]


class InterruptionRejected(_InterruptionRejectedTag, total=False):
    """``accelvoice.interruption.rejected`` — speech over your audio that did not open a turn.

    ``reason`` says why it fell short.
    """

    event_id: str
    item_id: str
    reason: str


class RealtimeEvent(TypedDict, total=False):
    """Any server event at all: its ``type``, and the keys it carries.

    The loose shape, kept out of :data:`RealtimeServerEvent` on purpose: a
    member whose ``type`` is a plain ``str`` matches every literal, and a type
    checker then narrows nothing in the union. Cast to this to read an event
    the API added after this release.
    """

    type: str
    event_id: str
    item_id: str
    item: dict[str, Any]
    status: str
    delta: str
    session: dict[str, Any]
    error: dict[str, Any]


RealtimeServerEvent = (
    DecisionUpdated
    | EndOfTurnUpdated
    | TranscriptUpdated
    | SessionFinished
    | TranscriptionDelta
    | TranscriptionCompleted
    | SessionCreated
    | SessionUpdated
    | ErrorEvent
    | SpeechStarted
    | SpeechStopped
    | AudioCommitted
    | TranscriptionFailed
    | InterruptionPending
    | InterruptionRejected
)
"""Anything the socket sends. Narrow on ``type`` to get one of the shapes above.

Every event type the API sends today is in this union, each with its fields.
"""
