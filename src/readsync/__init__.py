"""readsync: a toolkit for synchronised reading experiments.

readsync presents annotated reading materials, turns gaze into word and region
events, sends event markers to the eye-tracker's data file and to an EEG
recording, and keeps the session in an encrypted, tamper-evident log. It uses
PsychoPy for presentation and leaves analysis to established tools. See
ARCHITECTURE.md for the design and SECURITY.md for the data protection.
"""

from __future__ import annotations

from ._version import __version__
from .export import events_to_csv, interest_areas_to_csv, log_to_csv
from .markers import (
    CODED_LABELS,
    DEFAULT_TRIGGER_CODES,
    TRIGGER_KEYWORD,
    EyeLinkMarkerSink,
    LSLCodeSink,
    LSLMarkerSink,
    Marker,
    MarkerSink,
    MultiMarkerSink,
    NullMarkerSink,
    TTLMarkerSink,
    check_trigger_codes,
)
from .presenters import PsychoPyPresenter
from .quality import (
    PassageQuality,
    QualityReport,
    log_quality,
    quality_to_json,
    session_quality,
)
from .security import (
    DecryptionError,
    NetworkGuard,
    OfflineViolation,
    decrypt,
    encrypt,
    new_data_key,
    pseudonymise,
    read_key_file,
    write_key_file,
)
from .session import (
    HeadlessPresenter,
    Presenter,
    QuestionResponse,
    ReadingSession,
    SessionAborted,
    SessionResult,
    SetupRecord,
)
from .stimuli import (
    BUNDLED_SETS,
    Question,
    StimulusItem,
    StimulusSet,
    load_bundled_set,
    load_passages,
    load_stimulus_set,
)
from .storage import EventLog, IntegrityError, recover_events
from .text import (
    FixedWidthLayout,
    InterestArea,
    Passage,
    Region,
    Word,
    interest_areas,
    locate,
    region_at,
    regions_at,
    tokenise,
)
from .trackers import EyeLinkTracker, GazeSample, NullTracker, Tracker
from .webcam import WebcamTracker

__all__ = [
    "__version__",
    # security
    "pseudonymise",
    "new_data_key",
    "write_key_file",
    "read_key_file",
    "encrypt",
    "decrypt",
    "DecryptionError",
    "NetworkGuard",
    "OfflineViolation",
    # storage and export
    "EventLog",
    "IntegrityError",
    "recover_events",
    "events_to_csv",
    "interest_areas_to_csv",
    "log_to_csv",
    # stimuli
    "Passage",
    "Word",
    "InterestArea",
    "FixedWidthLayout",
    "Region",
    "region_at",
    "regions_at",
    "tokenise",
    "interest_areas",
    "locate",
    "load_passages",
    "load_stimulus_set",
    "load_bundled_set",
    "BUNDLED_SETS",
    "Question",
    "StimulusItem",
    "StimulusSet",
    # trackers and markers
    "Tracker",
    "NullTracker",
    "EyeLinkTracker",
    "GazeSample",
    "Marker",
    "MarkerSink",
    "NullMarkerSink",
    "MultiMarkerSink",
    "LSLMarkerSink",
    "EyeLinkMarkerSink",
    "LSLCodeSink",
    "TTLMarkerSink",
    "TRIGGER_KEYWORD",
    "CODED_LABELS",
    "DEFAULT_TRIGGER_CODES",
    "check_trigger_codes",
    "WebcamTracker",
    # session
    "ReadingSession",
    "SessionAborted",
    "SessionResult",
    "SetupRecord",
    "Presenter",
    "HeadlessPresenter",
    "PsychoPyPresenter",
    "QuestionResponse",
    # quality
    "PassageQuality",
    "QualityReport",
    "session_quality",
    "quality_to_json",
    "log_quality",
]
