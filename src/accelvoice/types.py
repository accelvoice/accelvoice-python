"""What the v1 API is asked for: session and analysis configuration.

Every field is optional and the server fills the rest in, so a configuration
says what this code wants and stays quiet about the rest. The bounds noted
here are the server's; it refuses a value outside them rather than clamping
it. What comes *back* is in :mod:`accelvoice.events`.
"""
from __future__ import annotations

from typing import Literal, TypedDict


class DecisionOption(TypedDict):
    """One answer a question may be given, and the words for it.

    ``id`` is unique within its question.
    """

    id: str
    text: str


class DecisionQuestion(TypedDict):
    """One question, asked of the audio on every update.

    The question's wording is its whole specification — there is no tool name
    and no schema behind it — so the wording is the lever that moves results.

    A question is answered from the audio, not from a transcript of it, so it
    may be about what was said or about how it was said: the caller's intent,
    or whether they sound hesitant, hurried or upset.

    ``id`` is unique within the session and does not start with
    ``__accelvoice``. Between 2 and 26 ``options``.
    """

    id: str
    question: str
    options: list[DecisionOption]


class ContextMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class _DecisionsRequired(TypedDict):
    questions: list[DecisionQuestion]


class DecisionsConfig(_DecisionsRequired, total=False):
    """The questions asked of the audio, and how they are read.

    Off when left out or ``None``. ``questions`` is required: 1 to 10 of
    them, and 3000 characters between them, counting every question's text
    and every option's text together.

    ``messages`` is the conversation so far, up to 6 of them and 2000
    characters in all, which is what makes "yes" an answer to something. It is
    read exactly as given: each list sent replaces the last.
    ``window_ms`` is how far back in the audio a reading looks: 2000 to 60000,
    30000 by default.
    ``interval_ms`` is how often a reading is reported: 250 to 1000, 250 by
    default.
    ``audio`` is which audio the questions are read on. ``"speech"``, the
    default, reads them only while someone is speaking. ``"all"`` reads them
    on all of the audio, including music and other sounds between speech: set
    it for a question about anything other than the voice. It is fixed once
    audio starts.

    A reading looks back ``window_ms`` whatever turns that covers, so an
    answer given in one turn can still be read in the next.
    ``reset_each_turn`` starts every turn's readings with no memory of the
    audio before it, false by default. It needs ``turn_detection``: without
    it there are no turns to reset on, and the setting is refused.
    """

    messages: list[ContextMessage]
    window_ms: int
    interval_ms: int
    audio: Literal["speech", "all"]
    reset_each_turn: bool


class DecisionsUpdate(TypedDict, total=False):
    """What an open session takes after its first audio: new questions, the
    conversation as it now stands, or both. Whichever is left out stays as it was.
    """

    questions: list[DecisionQuestion]
    messages: list[ContextMessage]


class RealtimeSessionUpdate(TypedDict):
    """A ``session.update`` sent after the first audio. Only ``decisions`` may change."""

    decisions: DecisionsUpdate


class TranscriptionConfig(TypedDict, total=False):
    """Transcription for the session: off when left out or ``None``, on with ``{}``.

    ``language`` is the caller's, as a two-letter code, when you know it. One
    of ``ar``, ``de``, ``el``, ``en``, ``es``, ``fr``, ``he``, ``it``, ``ja``,
    ``ko``, ``nl``, ``pl``, ``pt``, ``ru``, ``vi``, ``zh``. ``"auto"``, or
    leaving it out, detects whichever of them is spoken; the two are the same
    setting. ``session.updated`` echoes the one in force, as two letters, or
    ``"auto"`` when detecting. Either way, each transcript event names the
    language it was transcribed in.

    ``interim_results`` reports interim transcripts — the turn's transcript as
    it grows, before it is final — in ``accelvoice.transcript.updated``.
    """

    language: str
    interim_results: bool


class _ServerVADRequired(TypedDict):
    type: Literal["server_vad"]


class ServerVADConfig(_ServerVADRequired, total=False):
    """Silence closes the turn, whether or not the caller had finished.

    ``silence_duration_ms`` is how much of it: 800 to 5000, 800 by default.
    ``threshold`` is how sure the voice detector must be that a sound is
    speech: 0 to 1, 0.5
    by default. ``prefix_padding_ms`` is how much audio before the speech
    belongs to the turn: 0 to 2000, 320 by default. No end-of-turn reading is
    reported.

    ``interruption_duration_ms`` is 160 to 480 in steps of 80, 320 by default:
    the speech it takes to open a turn while your audio is playing.
    """

    threshold: float
    prefix_padding_ms: int
    silence_duration_ms: int
    interruption_duration_ms: int


class _SemanticVADRequired(TypedDict):
    type: Literal["semantic_vad"]


class SemanticVADConfig(_SemanticVADRequired, total=False):
    """A pause closes the turn only when the caller sounds finished.

    When the caller goes quiet, the end-of-turn reading decides. A pause that
    does not sound finished is held open: speech that resumes continues the
    same turn and the same transcript. ``eagerness`` sets how sure the reading
    must be and how long a pause is held at most: ``high`` closes soonest and
    holds up to 1.5 s, ``medium`` up to 2.5 s, ``low`` waits for more
    certainty and holds up to 4 s. ``auto``, the default, is ``medium``.

    ``interruption_duration_ms`` is 160 to 480 in steps of 80, 320 by default:
    the speech it takes to open a turn while your audio is playing.

    This is the one mode that reports ``accelvoice.end_of_turn.updated``.
    """

    eagerness: Literal["low", "medium", "high", "auto"]
    interruption_duration_ms: int


SampleRate = Literal[8000, 16000, 24000]


class AudioFormatConfig(TypedDict):
    """Mono PCM16 at 8, 16 or 24 kHz; 24 kHz when left out.

    Send audio at the rate it was captured at rather than resampling it
    first: telephone audio is 8 kHz, and sent as it is it costs a third of
    the bandwidth and loses nothing."""

    type: Literal["audio/pcm"]
    rate: SampleRate


class RealtimeAudioInputConfig(TypedDict, total=False):
    """What is done with the audio as it arrives.

    ``transcription`` and ``turn_detection`` are each off when left out or
    ``None``. With turn detection off nothing is reported about turns: no
    ``speech_started``/``speech_stopped`` and no end-of-turn reading."""

    format: AudioFormatConfig
    transcription: TranscriptionConfig | None
    turn_detection: ServerVADConfig | SemanticVADConfig | None


class RealtimeAudioConfig(TypedDict, total=False):
    input: RealtimeAudioInputConfig


class RealtimeSessionConfig(TypedDict, total=False):
    """A session, as the API takes it: audio in, readings out.

    Three features, each off until it is named: ``audio.input.transcription``,
    ``audio.input.turn_detection`` and ``decisions``.
    """

    # Optional: accel1 is the only model, and what a session gets when none is named.
    model: Literal["accel1"]
    audio: RealtimeAudioConfig
    decisions: DecisionsConfig | None


class BrowserTicket(TypedDict):
    """A one-use ticket a browser opens one realtime session with.

    ``value`` is the ticket itself; hand only that to the page.
    ``expires_at`` is in Unix seconds. ``session`` is the session the ticket
    carries, as the API will apply it.
    """

    value: str
    expires_at: int
    session: RealtimeSessionConfig
