"""Running a reading session.

``ReadingSession`` ties the pieces together. It presents passages, polls the
tracker for gaze, sends markers at word, region and passage boundaries, asks the
comprehension questions and writes everything to the encrypted event log. By
default, the run happens inside a ``NetworkGuard``, which blocks outbound
connections from Python code while a participant is recorded (see SECURITY.md
for what it does not cover).

Presentation is handled through a ``Presenter`` protocol. On each frame, the session
calls ``presenter.tick``, which draws the current passage, returns the session
time and reports whether the reader has asked to move on. ``PsychoPyPresenter``
(see ``readsync.presenters``) runs sessions on a screen, and ``HeadlessPresenter``
advances a virtual clock with no display, which lets the session be tested
without PsychoPy.

Events are stamped with ``t`` on the presenter's session clock, so one log has a
single time base. Gaze events also carry the sample's time on the tracker's own
clock as ``tracker_t``, for cross-checking against the tracker's data file. The
session polls the tracker once per frame. Each ``passage_offset`` gives the
number of frames in the passage as ``frames`` and, where the presenter reports
them, the frames it dropped as ``dropped_frames``. Passage onsets and offsets,
prompts and responses carry the trigger code of their label as ``code``, where
the session's table of codes gives one, and so do their markers.

``session_start`` records the readsync and Python versions and the platform,
the time in UTC at which the session started, the layout from which the word
boxes are computed, the trigger codes and a SHA-256 digest of each passage's
text, so that the log shows which software and materials produced it. It also
records the physical set-up when a :class:`SetupRecord` is given.

Each passage is one tracker trial. Recording starts at the passage and stops at
its end, and the drift check runs before recording starts, while the tracker is
idle, which is the order SR Research's trial structure requires.

Questions, drift checks and trial messages are optional capabilities,
discovered on the collaborators at run time. A presenter that implements
``ask`` collects responses, and one that implements ``show_prompt`` shows the
questions before the passage under the information-seeking regime. A tracker
that implements ``drift_correct`` is checked before each passage, and checked
again for as long as it sets ``repeat_drift_check``. One that implements
``begin_trial`` and ``end_trial`` is told where each trial starts and ends,
which is how the EyeLink data file receives its trial and interest-area
messages. ``end_trial`` receives the trial's variables: the passage, the
trial's condition and pair, the target word's interest-area number and the
trial's status. The interest-area number is the word's index plus one, as Data
Viewer numbers interest areas from 1. Backends without these methods run
without them.
"""

from __future__ import annotations

import hashlib
import platform
import uuid
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Literal, Protocol, runtime_checkable

from ._version import __version__
from .markers import (
    DEFAULT_TRIGGER_CODES,
    EyeLinkMarkerSink,
    Marker,
    MarkerSink,
    NullMarkerSink,
    _check_sink,
    _holds,
    check_trigger_codes,
)
from .security import NetworkGuard
from .stimuli import Question, StimulusItem
from .storage import EventLog
from .text import (
    FixedWidthLayout,
    InterestArea,
    Passage,
    Region,
    interest_areas,
    locate,
    regions_at,
)
from .trackers import EyeLinkTracker, Tracker

__all__ = [
    "Presenter",
    "HeadlessPresenter",
    "QuestionResponse",
    "ReadingSession",
    "SessionAborted",
    "SessionResult",
    "SetupRecord",
]


class SessionAborted(RuntimeError):
    """Raised by a presenter when the experimenter stops the session.

    The session then closes as it does after any other error. Recording
    stops if it was running, and the open trial is closed as aborted.
    ``session_end`` is logged with the status ``aborted`` and the exception
    ``SessionAborted``. The tracker and the presenter are closed, and the
    EyeLink's data file is received as the tracker closes. The exception is
    then raised again for the script to handle.
    """


@runtime_checkable
class Presenter(Protocol):
    """Shows a passage frame by frame until the reader advances.

    ``start_passage`` prepares a passage and its interest areas for display.
    ``tick`` renders one frame and returns ``(t, finished)``, where ``t`` is the
    time in seconds from the start of the session and ``finished`` is true once
    the reader has signalled that they have finished the passage. ``end_passage``
    clears the display. ``close`` releases any resources.

    Further members are optional and looked up at run time, outside this
    protocol. ``now()`` returns the session clock, so that events outside a
    passage, such as calibration and the session boundaries, are stamped on the
    same clock. ``ask(question)`` presents a yes/no comprehension question and
    returns a :class:`QuestionResponse`. ``show_prompt(text)`` displays a
    question before its passage, for the information-seeking regime, and
    returns the time at which the reader moved on. ``describe()`` returns the
    settings recorded with ``session_start``. ``dropped_frames()`` returns the
    number of frames dropped since ``start_passage``, or ``None`` when the
    presenter cannot tell, and is recorded with the passage's offset. ``size``
    is the window's ``(width, height)`` in pixels. Without it, the session can
    check neither that each passage fits the window nor that the tracker's
    ``screen_size`` matches it.

    ``tick``, ``ask`` and ``show_prompt`` may raise :class:`SessionAborted`
    when the experimenter stops the session.
    """

    def start_passage(self, passage: Passage, areas: list[InterestArea]) -> None: ...
    def tick(self) -> tuple[float, bool]: ...
    def end_passage(self) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class QuestionResponse:
    """A reader's answer to one question. ``onset`` is when the question
    appeared and ``response_time`` when the answer was given, both in seconds
    from session start."""

    onset: float
    response_time: float
    response: bool


class HeadlessPresenter:
    """A no-display presenter driven by a virtual clock.

    Each passage is shown for ``seconds_per_passage`` of virtual time, advanced in
    steps of ``1 / rate_hz``. The clock runs continuously across passages, so
    event times are monotonic. Deterministic, so tests are stable. Questions take
    ``seconds_per_question`` each and are answered from ``scripted_responses`` by
    question id, defaulting to yes, so response handling is testable end to end.
    With ``abort_after_s``, the first frame, prompt or question that begins once
    the virtual clock has reached that many seconds raises
    :class:`SessionAborted`, as an experimenter's quit key does on a screen. A
    script's handling of a stopped session can then be tested without a
    display.
    """

    def __init__(
        self,
        *,
        seconds_per_passage: float = 2.0,
        rate_hz: int = 60,
        seconds_per_question: float = 1.0,
        scripted_responses: dict[str, bool] | None = None,
        abort_after_s: float | None = None,
    ) -> None:
        self.seconds_per_passage = seconds_per_passage
        self.rate_hz = rate_hz
        self.seconds_per_question = seconds_per_question
        self.scripted_responses = dict(scripted_responses or {})
        self.abort_after_s = abort_after_s
        self._clock = 0.0
        self._frames = 0
        self._i = 0

    def _check_abort(self) -> None:
        """Raise :class:`SessionAborted` once the clock reaches ``abort_after_s``."""
        if self.abort_after_s is not None and self._clock >= self.abort_after_s:
            raise SessionAborted(
                f"stopped at {self._clock:.3f} s of virtual time, as abort_after_s asks"
            )

    def start_passage(self, passage: Passage, areas: list[InterestArea]) -> None:
        self._frames = max(1, int(self.seconds_per_passage * self.rate_hz))
        self._i = 0

    def tick(self) -> tuple[float, bool]:
        self._check_abort()
        self._clock += 1.0 / self.rate_hz
        self._i += 1
        return self._clock, self._i >= self._frames

    def end_passage(self) -> None:
        return None

    def now(self) -> float:
        return self._clock

    def show_prompt(self, text: str) -> float:
        self._check_abort()
        self._clock += self.seconds_per_question
        return self._clock

    def ask(self, question: Question) -> QuestionResponse:
        self._check_abort()
        onset = self._clock
        self._clock += self.seconds_per_question
        response = self.scripted_responses.get(question.id, True)
        return QuestionResponse(onset=onset, response_time=self._clock, response=response)

    def describe(self) -> dict[str, object]:
        """The settings the session records with its start."""
        return {"presenter": "headless", "rate_hz": self.rate_hz}

    def close(self) -> None:
        return None


@dataclass(frozen=True)
class SessionResult:
    """Summary of a completed session.

    ``log_head`` is the number of records in the log and the chain hash of the
    last one. Storing it apart from the log lets a later reader confirm that the
    log is complete and unaltered.
    """

    participant: str
    session_id: str
    n_passages: int
    n_events: int
    log_path: str
    log_head: tuple[int, str]


_LIGHTING = ("dark", "moderate", "light")


def _check_length(name: str, value: object) -> None:
    """Raise ``ValueError`` unless ``value`` is a plausible length in metres."""
    # Screens and viewing distances in reading studies are well under 5 m, and
    # a value typed in centimetres, such as 60 for 0.6 m, is above that.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 5:
        raise ValueError(
            f"{name} must be a length in metres, greater than 0 and less than 5, got {value!r}"
        )


@dataclass(frozen=True)
class SetupRecord:
    """The physical set-up of a session, recorded with ``session_start``.

    Every field is optional. ``viewing_distance_m`` is the distance from the
    eyes to the screen and ``screen_size_m`` the width and height of the
    screen's visible area, all in metres. ``head_support`` names the chin rest
    or other support, in at most 60 characters. ``lighting`` is the room's
    lighting, ``dark``, ``moderate`` or ``light``, in the wording of item A8 of
    the minimal reporting guideline for eye-tracking research (Dunn et al.,
    2024). Each length must be greater than 0 and less than 5, so that a value
    typed in centimetres is refused. A value outside these limits raises
    ``ValueError``.

    The record has no field for notes, because the event CSV is not encrypted,
    and notes about a participant do not belong in it.
    """

    viewing_distance_m: float | None = None
    screen_size_m: tuple[float, float] | None = None
    head_support: str | None = None
    lighting: Literal["dark", "moderate", "light"] | None = None

    def __post_init__(self) -> None:
        if self.viewing_distance_m is not None:
            _check_length("viewing_distance_m", self.viewing_distance_m)
        size = self.screen_size_m
        if size is not None:
            if isinstance(size, str) or not isinstance(size, Sequence) or len(size) != 2:
                raise ValueError(
                    f"screen_size_m must be a (width, height) pair in metres, got {size!r}"
                )
            for length in size:
                _check_length("screen_size_m", length)
            # A list would stay open to changes after these checks.
            object.__setattr__(self, "screen_size_m", tuple(size))
        support = self.head_support
        if support is not None and (not isinstance(support, str) or len(support) > 60):
            raise ValueError("head_support must be text of at most 60 characters")
        if self.lighting is not None and self.lighting not in _LIGHTING:
            raise ValueError(
                f"lighting must be one of {', '.join(_LIGHTING)}, got {self.lighting!r}"
            )


class ReadingSession:
    """Run a reading session and record it to an encrypted log.

    Parameters
    ----------
    participant:
        A pseudonym, not a direct identifier. Pseudonymise upstream with
        :func:`readsync.security.pseudonymise`.
    tracker, presenter, log:
        Injected collaborators, so the session is testable without hardware.
    marker_sink:
        Where word, region and passage markers are sent. Defaults to in-memory.
        An object without a callable ``send`` method raises ``TypeError``. The
        markers reach an :class:`~readsync.trackers.EyeLinkTracker`'s data file
        only through an ``EyeLinkMarkerSink``, so with that tracker a
        ``UserWarning`` is raised when the sink is not one and holds none.
    trigger_codes:
        The trigger code of each coded marker label, as a mapping from the
        label to an integer from 1 to 255. Events with such a label carry the
        code as ``code``, and so do their markers. ``EyeLinkMarkerSink`` sends
        the codes to the eye-tracker's data file, and ``LSLCodeSink`` and
        ``TTLMarkerSink`` send them to the EEG. The default,
        :data:`readsync.markers.DEFAULT_TRIGGER_CODES`, gives ``passage_onset``
        10, ``passage_offset`` 11, ``prompt`` 20 and ``response`` 30, and
        ``None`` or an empty mapping sends no codes. ``session_start`` records
        the table as ``trigger_codes``. The table is checked with
        :func:`readsync.markers.check_trigger_codes` when the session is
        created, so a label other than those four, a code that is not an
        integer from 1 to 255 or a code given to two labels raises
        ``ValueError``. Anything but a mapping or ``None`` raises ``TypeError``.
    layout:
        The fixed-width layout used to compute word interest areas. The presenter
        draws each word at the matching position, so the on-screen geometry and
        the analysis interest areas agree.
    setup:
        The physical set-up, recorded with ``session_start`` when given. A
        value that is neither ``None`` nor a :class:`SetupRecord` raises
        ``TypeError``.
    offline:
        When true (the default), the run is wrapped in a ``NetworkGuard``.
    """

    def __init__(
        self,
        *,
        participant: str,
        tracker: Tracker,
        presenter: Presenter,
        log: EventLog,
        marker_sink: MarkerSink | None = None,
        trigger_codes: Mapping[str, int] | None = DEFAULT_TRIGGER_CODES,
        layout: FixedWidthLayout | None = None,
        setup: SetupRecord | None = None,
        offline: bool = True,
    ) -> None:
        self.participant = participant
        self.tracker = tracker
        self.presenter = presenter
        self.log = log
        self.marker_sink = marker_sink if marker_sink is not None else NullMarkerSink()
        # Checked here, so that a wrong sink fails before the participant is
        # calibrated and not at the first marker.
        _check_sink(self.marker_sink, "marker_sink")
        # Without the sink, the missing markers would come to light only when
        # the data file is analysed. A warning leaves room for a sink of the
        # lab's own that writes to the tracker.
        if isinstance(tracker, EyeLinkTracker) and not _holds(
            self.marker_sink, EyeLinkMarkerSink
        ):
            warnings.warn(
                "No EyeLinkMarkerSink is among the marker sinks, so the EyeLink data file "
                "will mark each trial but hold none of the session's markers, such as "
                "passage_onset. Pass EyeLinkMarkerSink(tracker), on its own or in a "
                "MultiMarkerSink.",
                UserWarning,
                stacklevel=2,
            )
        # Checked here for the same reason, and kept as a read-only copy, so
        # that the codes sent are the codes checked and recorded.
        self.trigger_codes: Mapping[str, int] = MappingProxyType(
            check_trigger_codes({} if trigger_codes is None else trigger_codes)
        )
        self.layout = layout if layout is not None else FixedWidthLayout()
        # A mapping could carry free-form notes about a participant into the
        # unencrypted CSV export, so only the closed record is accepted.
        if setup is not None and not isinstance(setup, SetupRecord):
            raise TypeError(
                f"setup must be a SetupRecord or None, got an object of type {type(setup).__name__}"
            )
        self.setup = setup
        self.offline = offline
        self._last_calibration: str | None = None

    def _emit(self, marker: Marker, event: dict[str, object]) -> None:
        """Send ``marker`` and log ``event``, with the trigger code of the label if it has one."""
        code = self.trigger_codes.get(marker.label)
        if code is not None:
            marker = replace(marker, code=code)
            event = {**event, "code": code}
        self.marker_sink.send(marker)
        self.log.append(event)

    def _region_event(
        self, kind: str, t: float, passage_id: str, region: Region, **detail: object
    ) -> None:
        where = {"passage": passage_id, "region": region.id, "layer": region.layer}
        self._emit(Marker(kind, t, where), {"type": kind, "t": t, **where, **detail})

    def _run_passage(
        self, passage: Passage, regions: list[Region], areas: list[InterestArea]
    ) -> None:
        self.presenter.start_passage(passage, areas)
        current_word: int | None = None
        # The regions that contain the current word, in annotation order.
        # Tracking all of them lets nested and overlapping regions, for example
        # a target word inside a sentence-level region, each get their events.
        active: list[Region] = []
        onset_logged = False
        frames = 0
        try:
            while True:
                t, finished = self.presenter.tick()
                frames += 1
                if not onset_logged:
                    self._emit(
                        Marker("passage_onset", t, {"passage": passage.id}),
                        {"type": "passage_onset", "t": t, "passage": passage.id},
                    )
                    onset_logged = True
                sample = self.tracker.poll(t)
                if sample is not None:
                    self.log.append(
                        {
                            "type": "gaze",
                            "t": t,
                            "tracker_t": sample.t,
                            "x": round(sample.x, 1),
                            "y": round(sample.y, 1),
                            "valid": sample.valid,
                        }
                    )
                    area = locate(areas, sample.x, sample.y) if sample.valid else None
                    word_index = area.word.index if area is not None else None
                    # A sample that resolves to no word, during a blink, in the
                    # space between words or off the text, holds the current
                    # word and regions, so enter and exit events fire only when
                    # the gaze lands on another word.
                    if word_index is not None and word_index != current_word:
                        where = {"passage": passage.id, "word": word_index}
                        self._emit(
                            Marker("word_enter", t, where),
                            {"type": "word_enter", "t": t, **where, "tracker_t": sample.t},
                        )
                        current_word = word_index
                        here = regions_at(regions, word_index)
                        for region in active:
                            if region not in here:
                                self._region_event(
                                    "region_exit", t, passage.id, region,
                                    reason="gaze", tracker_t=sample.t,
                                )
                        for region in here:
                            if region not in active:
                                self._region_event(
                                    "region_enter", t, passage.id, region, tracker_t=sample.t
                                )
                        active = here
                if finished:
                    for region in active:
                        self._region_event(
                            "region_exit", t, passage.id, region, reason="passage_end"
                        )
                    offset: dict[str, object] = {
                        "type": "passage_offset", "t": t, "passage": passage.id, "frames": frames
                    }
                    dropped_frames = getattr(self.presenter, "dropped_frames", None)
                    dropped = dropped_frames() if dropped_frames is not None else None
                    if dropped is not None:
                        offset["dropped_frames"] = dropped
                    self._emit(Marker("passage_offset", t, {"passage": passage.id}), offset)
                    break
        finally:
            self.presenter.end_passage()

    def _drift_check(self, passage_id: str) -> None:
        """Run the tracker's drift check before a passage, as often as it asks.

        A tracker asks for another attempt through ``repeat_drift_check``, as
        the EyeLink does when Escape opens its Setup menu, so recording starts
        only after a check that was not escaped. Each attempt is logged as its
        own ``drift_check`` event.
        """
        drift = getattr(self.tracker, "drift_correct", None)
        if drift is None:
            return
        while True:
            self._drift_attempt(drift, passage_id)
            if not getattr(self.tracker, "repeat_drift_check", False):
                return

    def _drift_attempt(self, drift: Callable[[], float | None], passage_id: str) -> None:
        """Run one drift check and log it, with any calibration it led to."""
        error = drift()
        event: dict[str, object] = {
            "type": "drift_check", "t": self._now(), "passage": passage_id, "error": error
        }
        # A tracker may report the check's status, non-zero when it was aborted
        # or escalated into a recalibration. Without one, a check that reports
        # no error is taken to have been aborted or escalated.
        status = getattr(self.tracker, "last_drift_status", None)
        if status is not None:
            event["drift_status"] = status
        self.log.append(event)
        escalated = status != 0 if status is not None else error is None
        # The calibration outcome is logged after an escalated check and whenever
        # the tracker's message changes, so every recalibration shows in the
        # quality report even when its message repeats an earlier one.
        message = getattr(self.tracker, "last_calibration_message", None)
        if message is not None and (escalated or str(message) != self._last_calibration):
            self._last_calibration = str(message)
            self.log.append(
                {"type": "calibration", "t": self._now(), "detail": self._last_calibration}
            )

    def _show_prompts(self, item: StimulusItem) -> None:
        show = getattr(self.presenter, "show_prompt", None)
        if show is None:
            return
        for question in item.questions:
            t = float(show(question.text))
            where = {"passage": item.passage.id, "question": question.id}
            self._emit(Marker("prompt", t, where), {"type": "prompt", "t": t, **where})

    def _ask_questions(self, item: StimulusItem) -> None:
        ask = getattr(self.presenter, "ask", None)
        if ask is None:
            return
        for question in item.questions:
            result = ask(question)
            where = {"passage": item.passage.id, "question": question.id}
            self._emit(
                Marker("response", result.response_time, where),
                {
                    "type": "response",
                    "t": result.response_time,
                    "onset": result.onset,
                    **where,
                    "kind": question.kind,
                    "region": question.region,
                    "response": result.response,
                    "correct": result.response == question.answer,
                },
            )

    def _now(self) -> float | None:
        """The presenter's session clock, where the presenter exposes one."""
        now = getattr(self.presenter, "now", None)
        return float(now()) if now is not None else None

    def _lay_out(self, items: list[StimulusItem]) -> list[list[InterestArea]]:
        """Lay out every passage before the tracker connects.

        A word too long for a line, or a passage that does not fit the
        presenter's window, then fails before the participant is calibrated.
        """
        size = getattr(self.presenter, "size", None)
        layouts = []
        for item in items:
            areas = interest_areas(item.passage.words, self.layout)
            if size is not None:
                for area in areas:
                    if area.x1 < 0 or area.y1 < 0 or area.x2 > size[0] or area.y2 > size[1]:
                        raise ValueError(
                            f"passage {item.passage.id!r}: the word {area.word.text!r} falls "
                            f"outside the {size[0]}x{size[1]} window"
                        )
            layouts.append(areas)
        return layouts

    def _record(self, items: list[StimulusItem]) -> dict[str, object]:
        """What ``session_start`` records about the software, materials and set-up.

        Computed before the tracker connects, so that a passage id given to two
        different texts fails before the participant is calibrated.
        """
        hashes: dict[str, str] = {}
        for item in items:
            passage = item.passage
            digest = hashlib.sha256(passage.text.encode("utf-8")).hexdigest()
            if hashes.setdefault(passage.id, digest) != digest:
                raise ValueError(
                    f"the passage id {passage.id!r} is given to two different texts, so the "
                    "log could not say which one its events refer to"
                )
        record: dict[str, object] = {
            "passages_sha256": hashes,
            "layout": asdict(self.layout),
            "trigger_codes": dict(self.trigger_codes),
            "software": {
                "readsync": __version__,
                "python": platform.python_version(),
                # The platform string names the operating system and its
                # release and, on Linux and macOS, the machine's architecture.
                # It never names the computer or its user.
                "platform": platform.platform(),
            },
        }
        if self.setup is not None:
            record["setup"] = asdict(self.setup)
        return record

    def _describe(self) -> dict[str, object]:
        """The settings that the tracker and presenter report, for the record."""
        settings: dict[str, object] = {}
        for name, part in (("tracker", self.tracker), ("presenter", self.presenter)):
            describe = getattr(part, "describe", None)
            if describe is not None:
                settings[name] = describe()
        return settings

    def _trial_variables(self, item: StimulusItem, status: str) -> dict[str, object]:
        """The variables that close an item's trial in the tracker's data file.

        A Data Viewer interest-area report can keep the rows whose interest
        area is ``target_ia``, or ``target_ia + 1`` for the word after the
        target, and ``pair`` identifies the item across its conditions.
        Variables that an item does not define are ``None``.
        """
        target = item.target_index
        return {
            "passage": item.passage.id,
            "condition": item.condition,
            "pair": item.properties.get("pair"),
            # Data Viewer numbers interest areas from 1 (see readsync.dataviewer).
            "target_ia": None if target is None else target + 1,
            "status": status,
        }

    def _run_item(self, item: StimulusItem, areas: list[InterestArea]) -> None:
        """Run one item as one tracker trial.

        The order follows SR Research's trial structure: the trial is opened,
        the drift check runs while the tracker is idle, recording covers the
        passage only, and the trial is closed after the questions. An item that
        stops early has its trial closed at once. The trial's variables include
        its ``status``, which is ``completed``, or ``aborted`` for an item that
        stopped early.
        """
        passage = item.passage
        begin_trial = getattr(self.tracker, "begin_trial", None)
        end_trial = getattr(self.tracker, "end_trial", None)
        if begin_trial is not None:
            begin_trial(passage.id, areas)
        status = "aborted"
        try:
            if item.question_position == "before":
                self._show_prompts(item)
            self._drift_check(passage.id)
            self.tracker.start_recording()
            try:
                self._run_passage(passage, item.regions, areas)
            finally:
                self.tracker.stop_recording()
                self.log.sync()
            self._ask_questions(item)
            status = "completed"
        finally:
            # A trial that was opened is closed whatever happened, so the
            # tracker's data file never holds a trial without its result.
            if end_trial is not None:
                end_trial(self._trial_variables(item, status))

    def _run(self, items: list[StimulusItem]) -> SessionResult:
        if len(self.log):
            raise ValueError(
                f"the log at {self.log.path} already holds {len(self.log)} records; "
                "give each session its own log file"
            )
        tracker_size = getattr(self.tracker, "screen_size", None)
        window_size = getattr(self.presenter, "size", None)
        if (
            tracker_size is not None
            and window_size is not None
            and tuple(tracker_size) != tuple(window_size)
        ):
            raise ValueError(
                f"the tracker reports gaze in a {tracker_size[0]}x{tracker_size[1]} "
                f"frame but the presenter's window is {window_size[0]}x{window_size[1]}, "
                "so gaze would not line up with the words"
            )
        layouts = self._lay_out(items)
        record = self._record(items)
        session_id = uuid.uuid4().hex
        end: dict[str, object] = {"status": "aborted"}
        started = False
        try:
            # Reading the clock opens a presenter's window, so its size is
            # checked before the tracker connects.
            self._now()
            self.tracker.connect()
            self.tracker.calibrate()
            calibration = getattr(self.tracker, "last_calibration_message", None)
            if calibration is not None:
                self._last_calibration = str(calibration)
                self.log.append(
                    {"type": "calibration", "t": self._now(), "detail": self._last_calibration}
                )
            self.log.append(
                {
                    "type": "session_start",
                    "t": self._now(),
                    "participant": self.participant,
                    "session": session_id,
                    "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "planned": [item.passage.id for item in items],
                    **record,
                    **self._describe(),
                }
            )
            started = True
            for item, areas in zip(items, layouts, strict=True):
                self._run_item(item, areas)
            end = {"status": "completed"}
        except BaseException as exc:
            end["exception"] = type(exc).__name__
            raise
        finally:
            # Each step runs even if an earlier one fails, so the tracker's data
            # file is closed and received whatever happened to the log.
            try:
                if started:
                    self.log.append(
                        {
                            "type": "session_end",
                            "t": self._now(),
                            "participant": self.participant,
                            "session": session_id,
                            **end,
                        }
                    )
                self.log.sync()
            finally:
                try:
                    self.tracker.close()
                finally:
                    self.presenter.close()
        return SessionResult(
            participant=self.participant,
            session_id=session_id,
            n_passages=len(items),
            n_events=len(self.log),
            log_path=str(self.log.path),
            log_head=self.log.head,
        )

    def run(self, passages: list[Passage]) -> SessionResult:
        """Run the session over plain passages, offline by default."""
        return self.run_items([StimulusItem(passage=passage) for passage in passages])

    def run_items(self, items: list[StimulusItem]) -> SessionResult:
        """Run the session over annotated stimulus items, offline by default.

        Items carry the region annotation and the comprehension questions, so
        this is the entry point for an experiment loaded with
        :func:`readsync.stimuli.load_stimulus_set`. Region enter and exit
        markers are emitted as gaze moves through annotated regions. Where the
        presenter implements ``ask``, each item's questions are asked after its
        passage and every response is scored and logged. Where it implements
        ``show_prompt``, items under the information-seeking regime also show
        their questions before the passage. A presenter without ``ask``
        produces no response events.
        """
        if self.offline:
            with NetworkGuard():
                return self._run(items)
        return self._run(items)
