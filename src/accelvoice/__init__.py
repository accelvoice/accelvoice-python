"""Official Python SDK for the Accelvoice v1 realtime API.

    async with AccelvoiceClient() as client:
        async with client.connect_realtime(session=session) as conn:
            await conn.send_pcm16(audio)
            async for event in conn.events():
                ...

What a session asks for is in :mod:`accelvoice.types`; what comes back is in
:mod:`accelvoice.events`.
"""
from .client import DEFAULT_BASE_URL, SDK_VERSION, AccelvoiceClient
from .errors import SESSION_ENDED_CODES, APIError
from .events import (
    AnalysisFeatures,
    AnalysisStatus,
    AudioWindow,
    DecisionResult,
    DecisionUpdated,
    EndOfTurnUpdated,
    ErrorEvent,
    AudioCommitted,
    InterruptionPending,
    InterruptionRejected,
    SpeechStarted,
    SpeechStopped,
    TranscriptionFailed,
    RealtimeEvent,
    RealtimeServerEvent,
    ScoredOption,
    SessionCreated,
    SessionFinished,
    SessionUpdated,
    TranscriptionCompleted,
    TranscriptionDelta,
    TranscriptUpdated,
)
from .realtime import (
    CLEAN_CLOSE_CODES,
    DECISIONS_UPDATE_INTERVAL_S,
    MAX_APPEND_PCM_BYTES,
    PCM_BYTES_PER_SECOND,
    PCM_SAMPLE_RATE,
    PCM_SAMPLE_RATES,
    RealtimeConnection,
)
from .types import (
    AudioFormatConfig,
    BrowserTicket,
    ContextMessage,
    DecisionOption,
    DecisionQuestion,
    DecisionsConfig,
    DecisionsUpdate,
    RealtimeAudioConfig,
    RealtimeAudioInputConfig,
    RealtimeSessionConfig,
    RealtimeSessionUpdate,
    SampleRate,
    SemanticVADConfig,
    ServerVADConfig,
    TranscriptionConfig,
)

__version__ = SDK_VERSION

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "SDK_VERSION",
    "CLEAN_CLOSE_CODES",
    "DECISIONS_UPDATE_INTERVAL_S",
    "MAX_APPEND_PCM_BYTES",
    "PCM_BYTES_PER_SECOND",
    "PCM_SAMPLE_RATE",
    "PCM_SAMPLE_RATES",
    "APIError",
    "SESSION_ENDED_CODES",
    "AccelvoiceClient",
    "RealtimeConnection",
    # What comes back
    "AnalysisFeatures",
    "AnalysisStatus",
    "AudioWindow",
    "DecisionResult",
    "DecisionUpdated",
    "EndOfTurnUpdated",
    "ErrorEvent",
    "AudioCommitted",
    "InterruptionPending",
    "InterruptionRejected",
    "SpeechStarted",
    "SpeechStopped",
    "TranscriptionFailed",
    "RealtimeEvent",
    "RealtimeServerEvent",
    "ScoredOption",
    "SessionCreated",
    "SessionFinished",
    "SessionUpdated",
    "TranscriptUpdated",
    "TranscriptionCompleted",
    "TranscriptionDelta",
    # What a session asks for
    "AudioFormatConfig",
    "BrowserTicket",
    "ContextMessage",
    "DecisionOption",
    "DecisionQuestion",
    "DecisionsConfig",
    "DecisionsUpdate",
    "RealtimeAudioConfig",
    "RealtimeAudioInputConfig",
    "RealtimeSessionConfig",
    "RealtimeSessionUpdate",
    "SampleRate",
    "SemanticVADConfig",
    "ServerVADConfig",
    "TranscriptionConfig",
]
