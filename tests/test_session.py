"""End-to-end test of a headless, offline reading session."""

from __future__ import annotations

import csv
import os
import socket
import warnings
from collections.abc import Callable
from pathlib import Path

import pytest

from readsync.export import log_to_csv
from readsync.markers import EyeLinkMarkerSink, Marker, MultiMarkerSink, NullMarkerSink
from readsync.security import OfflineViolation, new_data_key
from readsync.session import HeadlessPresenter, ReadingSession
from readsync.stimuli import Question, StimulusItem
from readsync.storage import EventLog
from readsync.text import FixedWidthLayout, InterestArea, Passage, Region
from readsync.trackers import EyeLinkTracker, GazeSample, NullTracker


def test_headless_session_records_an_auditable_log(tmp_path: Path) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    markers = NullMarkerSink()
    # Place the text where the NullTracker's synthetic gaze sweeps (screen mid),
    # so the run produces region-entry events as a real reading session would.
    session = ReadingSession(
        participant="p-anon-01",
        tracker=NullTracker(width=1920, height=1080),
        presenter=HeadlessPresenter(seconds_per_passage=0.5, rate_hz=30),
        log=log,
        marker_sink=markers,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    )
    passages = [Passage(id="p1", text="the cat sat on the mat"), Passage(id="p2", text="a dog ran")]
    result = session.run(passages)

    assert result.n_passages == 2
    events = log.events()  # also verifies the integrity chain
    types = {e["type"] for e in events}
    assert {"session_start", "passage_onset", "gaze", "passage_offset", "session_end"} <= types
    assert any(m.label == "passage_onset" for m in markers.markers)
    # the synthetic gaze should land on at least one word
    assert any(e["type"] == "word_enter" for e in events)


class _Dialling(NullTracker):
    """Opens an outbound connection when recording starts, as a telemetry call might."""

    def start_recording(self) -> None:
        super().start_recording()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.connect(("192.0.2.1", 80))  # TEST-NET-1, reserved for documentation


def _dialling_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **options: bool
) -> tuple[ReadingSession, list[object]]:
    # The real transport is replaced, so a session that has lost its guard
    # fails at once and never reaches the network.
    dialled: list[object] = []
    monkeypatch.setattr(socket.socket, "connect", lambda sock, address: dialled.append(address))
    session = ReadingSession(
        participant="p-anon-02",
        tracker=_Dialling(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        **options,
    )
    return session, dialled


@pytest.mark.parametrize(
    "start",
    [
        lambda session: session.run([Passage(id="p1", text="a")]),
        lambda session: session.run_items([StimulusItem(passage=Passage(id="p1", text="a"))]),
    ],
    ids=["run", "run_items"],
)
def test_a_session_blocks_outbound_connections_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start: Callable[[ReadingSession], object],
) -> None:
    session, dialled = _dialling_session(tmp_path, monkeypatch)
    with pytest.raises(OfflineViolation):
        start(session)
    assert dialled == []
    end = session.log.events()[-1]
    assert (end["status"], end["exception"]) == ("aborted", "OfflineViolation")


def test_a_session_can_run_without_the_offline_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, dialled = _dialling_session(tmp_path, monkeypatch, offline=False)
    session.run([Passage(id="p1", text="a")])
    assert dialled == [("192.0.2.1", 80)]


class _CheckedTracker(NullTracker):
    """A NullTracker that also offers the optional quality-check methods."""

    def __init__(self, **kwargs: int) -> None:
        super().__init__(**kwargs)
        self.last_calibration_message = "GOOD 0.31 deg"
        self.drift_calls = 0

    def drift_correct(self) -> float | None:
        self.drift_calls += 1
        return 0.4


def _annotated_item(question_position: str = "after") -> StimulusItem:
    passage = Passage(id="p1", text="the cat sat on the mat")
    return StimulusItem(
        passage=passage,
        regions=[
            Region(id="target", start=1, end=3, layer="decoding"),
            Region(id="control", start=4, end=6, layer="decoding", role="comparison"),
        ],
        questions=[
            Question(id="q1", text="Did the cat sit?", answer=True, region="target"),
            Question(id="q2", text="Was there a dog?", answer=False, kind="inferential"),
        ],
        question_position=question_position,
    )


def _annotated_session(
    tmp_path: Path, *, question_position: str = "after"
) -> tuple[ReadingSession, EventLog, _CheckedTracker]:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    tracker = _CheckedTracker(width=1920, height=1080)
    session = ReadingSession(
        participant="p-anon-03",
        tracker=tracker,
        presenter=HeadlessPresenter(
            seconds_per_passage=2.5,
            rate_hz=30,
            scripted_responses={"q1": True, "q2": True},
        ),
        log=log,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    )
    return session, log, tracker


def test_run_items_emits_region_events_with_their_layer(tmp_path: Path) -> None:
    session, log, _ = _annotated_session(tmp_path)
    session.run_items([_annotated_item()])
    events = log.events()
    enters = [e for e in events if e["type"] == "region_enter"]
    exits = [e for e in events if e["type"] == "region_exit"]
    assert {e["region"] for e in enters} == {"target", "control"}
    assert all(e["layer"] == "decoding" for e in enters)
    # every entered region is exited exactly once, at the latest when the
    # passage ends, and blinks or between-word gaze never churn extra pairs
    assert len(exits) == len(enters)


def test_run_items_scores_and_logs_the_responses(tmp_path: Path) -> None:
    session, log, _ = _annotated_session(tmp_path)
    session.run_items([_annotated_item()])
    responses = {e["question"]: e for e in log.events() if e["type"] == "response"}
    assert responses["q1"]["correct"] is True  # scripted yes, answer yes
    assert responses["q2"]["correct"] is False  # scripted yes, answer no
    assert responses["q1"]["region"] == "target"
    assert responses["q2"]["kind"] == "inferential"
    assert responses["q1"]["t"] > responses["q1"]["onset"]


def test_information_seeking_regime_shows_the_questions_first(tmp_path: Path) -> None:
    session, log, _ = _annotated_session(tmp_path, question_position="before")
    session.run_items([_annotated_item(question_position="before")])
    events = log.events()
    types = [e["type"] for e in events]
    assert types.index("prompt") < types.index("passage_onset")
    assert sum(1 for t in types if t == "prompt") == 2


def test_tracker_checks_are_logged_for_the_quality_report(tmp_path: Path) -> None:
    session, log, tracker = _annotated_session(tmp_path)
    session.run_items([_annotated_item()])
    events = log.events()
    assert any(
        e["type"] == "calibration" and "GOOD" in e["detail"] for e in events
    )
    drift = [e for e in events if e["type"] == "drift_check"]
    assert len(drift) == 1 and drift[0]["error"] == 0.4
    assert tracker.drift_calls == 1


class _ScriptedTracker:
    """Replays a fixed sequence of gaze samples, one per poll."""

    def __init__(self, script: list[GazeSample | None]) -> None:
        self._script = list(script)

    def connect(self) -> None:
        return None

    def calibrate(self) -> None:
        return None

    def start_recording(self) -> None:
        return None

    def stop_recording(self) -> None:
        return None

    def poll(self, t: float) -> GazeSample | None:
        if not self._script:
            return None
        sample = self._script.pop(0)
        if sample is None:
            return None
        return GazeSample(t=t, x=sample.x, y=sample.y, valid=sample.valid)

    def close(self) -> None:
        return None


def _at_word(x: float, *, valid: bool = True) -> GazeSample:
    return GazeSample(t=0.0, x=x, y=540.0, valid=valid)


def test_region_markers_fire_on_genuine_transitions_only(tmp_path: Path) -> None:
    # Layout: "the cat sat on the mat" at x0=50, char width 16. 'cat' (word 1,
    # region target) spans x 114-162; 'the' (word 4, region control) 290-338;
    # x=170 lands in the gap after 'cat'.
    script = [
        _at_word(120.0),                     # fixate 'cat': word_enter, enter target
        _at_word(120.0, valid=False),        # blink: everything holds
        _at_word(170.0),                     # gap between words: everything holds
        _at_word(125.0),                     # same word again: no new events
        _at_word(300.0),                     # 'the' (word 4): exit target, enter control
        _at_word(300.0),                     # steady: no new events
    ]
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p-anon-04",
        tracker=_ScriptedTracker(script),
        presenter=HeadlessPresenter(seconds_per_passage=0.2, rate_hz=30),
        log=log,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    )
    session.run_items([_annotated_item()])
    events = log.events()
    sequence = [
        (e["type"], e.get("word", e.get("region")))
        for e in events
        if e["type"] in ("word_enter", "region_enter", "region_exit")
    ]
    assert sequence == [
        ("word_enter", 1),
        ("region_enter", "target"),
        ("word_enter", 4),
        ("region_exit", "target"),
        ("region_enter", "control"),
        ("region_exit", "control"),  # emitted at passage end
    ]


class _OwnClockTracker(NullTracker):
    """Stamps samples on its own clock, 1000 s ahead of the session clock."""

    def poll(self, t: float) -> GazeSample | None:
        sample = super().poll(t)
        if sample is None:
            return None
        return GazeSample(t=t + 1000.0, x=sample.x, y=sample.y, valid=sample.valid)


def test_gaze_word_and_region_events_carry_the_samples_own_clock(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    item = StimulusItem(
        passage=Passage(id="p1", text="the cat sat on the mat"),
        regions=[Region(id="target", start=1, end=3, layer="decoding")],
    )
    ReadingSession(
        participant="p-anon-05",
        tracker=_OwnClockTracker(width=1920, height=1080),
        presenter=HeadlessPresenter(seconds_per_passage=2.5, rate_hz=30),
        log=log,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    ).run_items([item])
    stamped = [
        e
        for e in log.events()
        if e["type"] in ("gaze", "word_enter", "region_enter")
        or (e["type"] == "region_exit" and e["reason"] == "gaze")
    ]
    # The gaze sweeps from 'the' across 'cat' and 'sat' to 'on', so it enters
    # the region and leaves it.
    assert {e["type"] for e in stamped} == {"gaze", "word_enter", "region_enter", "region_exit"}
    assert all(e["tracker_t"] == pytest.approx(e["t"] + 1000.0) for e in stamped)


def test_questions_are_skipped_when_the_presenter_cannot_ask(tmp_path: Path) -> None:
    class _MutePresenter:
        """Implements only the core protocol, with no ask or show_prompt."""

        def start_passage(self, passage: object, areas: object) -> None:
            self._i = 0

        def tick(self) -> tuple[float, bool]:
            self._i += 1
            return self._i / 30.0, self._i >= 3

        def end_passage(self) -> None:
            return None

        def close(self) -> None:
            return None

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p-anon-06",
        tracker=NullTracker(),
        presenter=_MutePresenter(),
        log=log,
    )
    result = session.run_items([_annotated_item(question_position="before")])
    types = {e["type"] for e in log.events()}
    assert result.n_passages == 1
    assert "response" not in types
    assert "prompt" not in types


class _TrialTracker(NullTracker):
    """Records the order of tracker calls, and fails a drift check while recording."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def begin_trial(self, trial_id: str, areas: list[object]) -> None:
        self.calls.append(f"begin {trial_id} {len(areas)}")

    def end_trial(self, variables: dict[str, object]) -> None:
        self.calls.append(
            f"end {variables['passage']} {variables['condition']} {variables['status']}"
        )

    def drift_correct(self) -> float | None:
        assert not self._recording, "drift check while recording"
        self.calls.append("drift")
        return 0.2

    def start_recording(self) -> None:
        super().start_recording()
        self.calls.append("start")

    def stop_recording(self) -> None:
        super().stop_recording()
        self.calls.append("stop")


def test_each_passage_is_one_trial_recorded_after_its_drift_check(tmp_path: Path) -> None:
    tracker = _TrialTracker()
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    )
    items = [
        StimulusItem(passage=Passage(id="p1", text="a b c"), condition="high"),
        StimulusItem(passage=Passage(id="p2", text="d e"), condition="low"),
    ]
    session.run_items(items)
    assert tracker.calls == [
        "begin p1 3", "drift", "start", "stop", "end p1 high completed",
        "begin p2 2", "drift", "start", "stop", "end p2 low completed",
    ]


class _DriftFails(_TrialTracker):
    def drift_correct(self) -> float | None:
        raise RuntimeError("link lost")


class _NoEye(_TrialTracker):
    """Fails to start recording, as the EyeLink does when it records no eye."""

    def start_recording(self) -> None:
        raise RuntimeError("the EyeLink records no eye")


class _Interrupted(HeadlessPresenter):
    def tick(self) -> tuple[float, bool]:
        raise KeyboardInterrupt


@pytest.mark.parametrize(
    ("tracker_class", "presenter_class", "error", "calls"),
    [
        (_DriftFails, HeadlessPresenter, RuntimeError, ["begin p1 3", "end p1 high aborted"]),
        (_NoEye, HeadlessPresenter, RuntimeError, ["begin p1 3", "drift", "end p1 high aborted"]),
        (
            _TrialTracker,
            _Interrupted,
            KeyboardInterrupt,
            ["begin p1 3", "drift", "start", "stop", "end p1 high aborted"],
        ),
    ],
    ids=["drift check", "start of recording", "passage"],
)
def test_a_trial_that_stops_early_is_still_closed_as_aborted(
    tmp_path: Path,
    tracker_class: type[_TrialTracker],
    presenter_class: type[HeadlessPresenter],
    error: type[BaseException],
    calls: list[str],
) -> None:
    tracker = tracker_class()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p", tracker=tracker, presenter=presenter_class(), log=log
    )
    with pytest.raises(error):
        session.run_items([StimulusItem(passage=Passage(id="p1", text="a b c"), condition="high")])
    assert tracker.calls == calls
    # Closing the trial leaves the error that stopped the session on record.
    assert log.events()[-1]["exception"] == error.__name__


def test_session_events_carry_the_session_clock_and_a_completion_status(
    tmp_path: Path,
) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=_CheckedTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    )
    session.run([Passage(id="p1", text="a b c")])
    events = log.events()
    for kind in ("calibration", "session_start", "drift_check", "session_end"):
        event = next(e for e in events if e["type"] == kind)
        assert isinstance(event["t"], float), kind
    assert events[-1]["type"] == "session_end"
    assert events[-1]["status"] == "completed"


def test_a_crashed_session_is_closed_as_aborted(tmp_path: Path) -> None:
    class _Failing(HeadlessPresenter):
        def tick(self) -> tuple[float, bool]:
            raise RuntimeError("display lost")

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p", tracker=NullTracker(), presenter=_Failing(), log=log
    )
    with pytest.raises(RuntimeError, match="display lost"):
        session.run([Passage(id="p1", text="a b c")])
    end = log.events()[-1]
    assert (end["status"], end["exception"]) == ("aborted", "RuntimeError")


def test_session_start_names_the_session_and_its_plan(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    )
    result = session.run([Passage(id="p1", text="a"), Passage(id="p2", text="b")])
    start = log.events()[0]
    assert start["planned"] == ["p1", "p2"]
    assert start["session"] == result.session_id == log.events()[-1]["session"]
    assert result.log_head == log.head


def test_a_headless_session_records_its_presenter_settings(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1, rate_hz=30),
        log=log,
    )
    session.run([Passage(id="p1", text="a")])
    start = log.events()[0]
    assert start["presenter"] == {"presenter": "headless", "rate_hz": 30}


def test_each_passage_offset_records_the_frames_shown(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.5, rate_hz=30),
        log=log,
    )
    session.run([Passage(id="p1", text="a"), Passage(id="p2", text="b")])
    events = log.events()
    offsets = [e for e in events if e["type"] == "passage_offset"]
    assert [(e["passage"], e["frames"]) for e in offsets] == [("p1", 15), ("p2", 15)]
    # The NullTracker answers every poll, and the session polls once a frame.
    assert sum(e["type"] == "gaze" for e in events) == 30
    assert all("dropped_frames" not in e for e in offsets)


def test_the_passage_markers_carry_the_passage_only(tmp_path: Path) -> None:
    sent: list[str] = []

    class _Lines:
        def send(self, marker: Marker) -> None:
            sent.append(marker.message())

    ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        marker_sink=_Lines(),
    ).run([Passage(id="p1", text="a")])
    assert [m for m in sent if m.startswith("passage_")] == [
        "passage_onset passage=p1",
        "passage_offset passage=p1",
    ]


def test_a_passage_offset_records_the_frames_the_presenter_dropped(tmp_path: Path) -> None:
    class _Dropping(HeadlessPresenter):
        """Reports two dropped frames in p1, none in p2 and no count in p3."""

        def __init__(self) -> None:
            super().__init__(seconds_per_passage=0.1)
            self.calls: list[str] = []
            self.reports: list[int | None] = [2, 0, None]

        def start_passage(self, passage: Passage, areas: list[InterestArea]) -> None:
            super().start_passage(passage, areas)
            self.calls.append("start")

        def dropped_frames(self) -> int | None:
            self.calls.append("dropped")
            return self.reports.pop(0)

        def end_passage(self) -> None:
            self.calls.append("end")

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    presenter = _Dropping()
    session = ReadingSession(
        participant="p", tracker=NullTracker(), presenter=presenter, log=log
    )
    session.run(
        [Passage(id="p1", text="a"), Passage(id="p2", text="b"), Passage(id="p3", text="c")]
    )
    offsets = [e for e in log.events() if e["type"] == "passage_offset"]
    # A count of zero is recorded, so a display that dropped no frames differs
    # from a presenter that cannot tell.
    assert [e.get("dropped_frames", "absent") for e in offsets] == [2, 0, "absent"]
    # The count covers the passage's frames, read before the display is cleared.
    assert presenter.calls == ["start", "dropped", "end"] * 3


def test_a_log_that_already_holds_a_session_is_refused(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    log.append({"type": "note"})
    session = ReadingSession(
        participant="p", tracker=NullTracker(), presenter=HeadlessPresenter(), log=log
    )
    with pytest.raises(ValueError, match="own log file"):
        session.run([Passage(id="p1", text="a")])


class _WordTracker(NullTracker):
    """Returns gaze at the centre of a scripted word, one per poll."""

    def __init__(self, layout: FixedWidthLayout, passage: Passage, words: list[int]) -> None:
        super().__init__()
        from readsync.text import interest_areas

        self._areas = interest_areas(passage.words, layout)
        self._words = list(words)

    def poll(self, t: float) -> GazeSample | None:
        if not self._recording or not self._words:
            return None
        area = self._areas[self._words.pop(0)]
        return GazeSample(t=t, x=(area.x1 + area.x2) / 2, y=(area.y1 + area.y2) / 2)


def _region_events(
    tmp_path: Path, regions: list[Region], words: list[int]
) -> list[tuple[str, str, str]]:
    layout = FixedWidthLayout()
    passage = Passage(id="p1", text="w0 w1 w2 w3 w4 w5 w6 w7")
    log = EventLog(tmp_path / "regions.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=_WordTracker(layout, passage, words),
        presenter=HeadlessPresenter(seconds_per_passage=len(words) / 60 + 0.05),
        log=log,
        layout=layout,
    )
    session.run_items([StimulusItem(passage=passage, regions=regions)])
    events = [
        (e["type"], e["region"], e.get("reason", ""))
        for e in log.events()
        if e["type"] in ("region_enter", "region_exit")
    ]
    return events


def test_nested_regions_each_get_their_own_events(tmp_path: Path) -> None:
    sentence = Region(id="sent", start=0, end=8, layer="integration")
    target = Region(id="crit", start=3, end=5, layer="vocabulary")
    events = _region_events(tmp_path, [sentence, target], [1, 3, 4, 6])
    assert events == [
        ("region_enter", "sent", ""),
        ("region_enter", "crit", ""),
        ("region_exit", "crit", "gaze"),
        ("region_exit", "sent", "passage_end"),
    ]


def test_partially_overlapping_regions_do_not_exit_while_gaze_is_inside(
    tmp_path: Path,
) -> None:
    first = Region(id="a", start=2, end=5, layer="x")
    second = Region(id="b", start=0, end=3, layer="y")
    events = _region_events(tmp_path, [first, second], [1, 2, 4])
    assert events == [
        ("region_enter", "b", ""),
        ("region_enter", "a", ""),
        ("region_exit", "b", "gaze"),
        ("region_exit", "a", "passage_end"),
    ]


def test_an_escalated_drift_check_logs_the_calibration_even_if_its_message_repeats(
    tmp_path: Path,
) -> None:
    class _Escalating(_CheckedTracker):
        def drift_correct(self) -> float | None:
            self.drift_calls += 1
            return None  # aborted or escalated into a recalibration

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=_Escalating(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    )
    session.run([Passage(id="p1", text="a"), Passage(id="p2", text="b")])
    calibrations = [e for e in log.events() if e["type"] == "calibration"]
    assert len(calibrations) == 3  # the initial calibration and one per escalation


def test_a_tracker_frame_that_differs_from_the_window_is_refused(tmp_path: Path) -> None:
    class _Framed(NullTracker):
        screen_size = (1920, 1080)

    class _Windowed(HeadlessPresenter):
        size = (1280, 720)

    session = ReadingSession(
        participant="p",
        tracker=_Framed(),
        presenter=_Windowed(),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    )
    with pytest.raises(ValueError, match="would not line up"):
        session.run([Passage(id="p1", text="a")])


class _Recorder(NullTracker):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def connect(self) -> None:
        self.calls.append("connect")

    def close(self) -> None:
        self.calls.append("close")


def test_a_passage_that_does_not_fit_fails_before_the_tracker_connects(tmp_path: Path) -> None:
    class _Windowed(HeadlessPresenter):
        size = (400, 300)

    tracker = _Recorder()
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=_Windowed(),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        layout=FixedWidthLayout(x0=100, y0=100, char_width=16, max_chars_per_line=40),
    )
    with pytest.raises(ValueError, match="outside the 400x300 window"):
        session.run([Passage(id="p1", text="a fairly long sentence that runs off the side")])
    assert tracker.calls == []


def test_the_tracker_is_closed_when_the_log_cannot_be_synced(tmp_path: Path) -> None:
    class _FailingLog(EventLog):
        def sync(self) -> None:
            raise OSError("disk full")

    tracker = _Recorder()
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=_FailingLog(tmp_path / "s.log", key=new_data_key()),
    )
    with pytest.raises(OSError, match="disk full"):
        session.run([Passage(id="p1", text="a")])
    assert tracker.calls == ["connect", "close"]


def test_a_reported_drift_status_decides_whether_a_recalibration_is_logged(
    tmp_path: Path,
) -> None:
    class _Status(_CheckedTracker):
        def __init__(self) -> None:
            super().__init__()
            self.last_drift_status: int | None = None

        def drift_correct(self) -> float | None:
            self.drift_calls += 1
            # A successful check whose error could not be read.
            self.last_drift_status = 0
            return None

        def describe(self) -> dict[str, object]:
            return {"backend": "test"}

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=_Status(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    )
    session.run([Passage(id="p1", text="a")])
    events = log.events()
    assert [e["type"] for e in events].count("calibration") == 1
    assert next(e for e in events if e["type"] == "drift_check")["drift_status"] == 0
    assert next(e for e in events if e["type"] == "session_start")["tracker"] == {"backend": "test"}


def test_a_marker_sink_that_is_falsy_is_used_as_given(tmp_path: Path) -> None:
    class _Queue(list[Marker]):
        """A sink that holds its markers and is falsy until the first one."""

        def send(self, marker: Marker) -> None:
            self.append(marker)

    sink = _Queue()
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        marker_sink=sink,
    )
    session.run([Passage(id="p1", text="a")])
    assert session.marker_sink is sink
    assert sink[0].label == "passage_onset"


def test_a_layout_that_is_falsy_is_used_as_given(tmp_path: Path) -> None:
    class _Falsy(FixedWidthLayout):
        def __bool__(self) -> bool:
            return False

    layout = _Falsy(char_width=12)
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        layout=layout,
    )
    assert session.layout is layout


def test_a_marker_sink_without_send_is_refused_before_the_tracker_connects(
    tmp_path: Path,
) -> None:
    class _Forwarding:
        """Forwards every attribute to a sink, as a wrapper might."""

        def __init__(self, sink: NullMarkerSink) -> None:
            self._sink = sink

        def __getattr__(self, name: str) -> object:
            return getattr(self._sink, name)

    def session(sink: object) -> ReadingSession:
        return ReadingSession(
            participant="p",
            tracker=_Recorder(),
            presenter=HeadlessPresenter(),
            log=EventLog(tmp_path / "s.log", key=new_data_key()),
            marker_sink=sink,
        )

    class _Misconfigured:
        send = "lsl"

    class _Port:
        """A sink used as a class, as a module for a parallel port might be."""

        @staticmethod
        def send(marker: Marker) -> None:
            pass

    # A name, a sink class that was never instantiated and a sink whose send cannot be called.
    for wrong in ("eeg", NullMarkerSink, _Misconfigured()):
        with pytest.raises(TypeError, match="send"):
            session(wrong)
    session(_Forwarding(NullMarkerSink()))
    # The session accepts what MultiMarkerSink accepts.
    session(_Port)


def _eyelink_session(tmp_path: Path, sink: Callable[[EyeLinkTracker], object]) -> None:
    tracker = EyeLinkTracker(receive_to=str(tmp_path / "s.edf"))
    ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        marker_sink=sink(tracker),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    "sink",
    [
        lambda tracker: None,
        lambda tracker: MultiMarkerSink(NullMarkerSink(), MultiMarkerSink(NullMarkerSink())),
    ],
    ids=["default", "nested-without"],
)
def test_an_eyelink_session_without_an_eyelink_marker_sink_warns(
    tmp_path: Path, sink: Callable[[EyeLinkTracker], object]
) -> None:
    with pytest.warns(UserWarning, match="No EyeLinkMarkerSink is among the marker sinks"):
        _eyelink_session(tmp_path, sink)


@pytest.mark.parametrize(
    "sink",
    [
        EyeLinkMarkerSink,
        lambda tracker: MultiMarkerSink(
            NullMarkerSink(), MultiMarkerSink(EyeLinkMarkerSink(tracker))
        ),
    ],
    ids=["alone", "nested"],
)
def test_an_eyelink_marker_sink_at_any_depth_satisfies_an_eyelink_session(
    tmp_path: Path, sink: Callable[[EyeLinkTracker], object]
) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _eyelink_session(tmp_path, sink)


def test_other_trackers_need_no_eyelink_marker_sink(tmp_path: Path) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        ReadingSession(
            participant="p",
            tracker=NullTracker(),
            presenter=HeadlessPresenter(),
            log=EventLog(tmp_path / "s.log", key=new_data_key()),
        )


def test_each_event_csv_column_holds_one_kind_of_value(tmp_path: Path) -> None:
    class _Drifting(NullTracker):
        """Reports the status of its drift check, as the EyeLink backend does."""

        def drift_correct(self) -> float | None:
            self.last_drift_status = 0
            return 0.4

    class _Failing(HeadlessPresenter):
        def tick(self) -> tuple[float, bool]:
            raise RuntimeError("display lost")

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p", tracker=_Drifting(), presenter=_Failing(), log=log
    )
    with pytest.raises(RuntimeError, match="display lost"):
        session.run([Passage(id="p1", text="a")])
    with log_to_csv(log, tmp_path / "s.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    # The CSV merges fields by name, so a name shared by two events would put
    # a drift value and an exception's name in one column.
    columns = ("status", "error", "drift_status", "exception")
    assert {column: {row["type"] for row in rows if row[column]} for column in columns} == {
        "status": {"session_end"},
        "error": {"drift_check"},
        "drift_status": {"drift_check"},
        "exception": {"session_end"},
    }


def test_the_log_is_synced_to_disk_after_every_passage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    synced_at: list[int] = []  # the number of records written at each fsync
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        synced_at.append(len(log))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    ).run([Passage(id="p1", text="a"), Passage(id="p2", text="b")])
    types = [e["type"] for e in log.events()]
    offsets = [i + 1 for i, kind in enumerate(types) if kind == "passage_offset"]
    assert synced_at == [*offsets, len(types)]  # after each passage, then at the end


def test_each_trial_carries_its_item_pair_and_target_interest_area(tmp_path: Path) -> None:
    class _Variables(NullTracker):
        def __init__(self) -> None:
            super().__init__()
            self.trials: list[dict[str, object]] = []

        def end_trial(self, variables: dict[str, object]) -> None:
            self.trials.append(dict(variables))

    tracker = _Variables()
    designed = StimulusItem(
        passage=Passage(id="p01h", text="The cook carefully poured the water into a pan."),
        condition="high",
        target_index=5,
        properties={"pair": "p01"},
    )
    ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    ).run_items([designed, StimulusItem(passage=Passage(id="n01", text="a b c"))])
    # Data Viewer numbers interest areas from 1, so 'water', word 5, is area 6.
    assert tracker.trials == [
        {
            "passage": "p01h", "condition": "high", "pair": "p01", "target_ia": 6,
            "status": "completed",
        },
        {
            "passage": "n01", "condition": None, "pair": None, "target_ia": None,
            "status": "completed",
        },
    ]


def test_session_aborted_is_a_runtime_error_exported_by_the_package() -> None:
    import readsync
    from readsync.session import SessionAborted

    assert readsync.SessionAborted is SessionAborted
    assert "SessionAborted" in readsync.__all__
    assert issubclass(SessionAborted, RuntimeError)


def test_the_headless_presenter_stops_once_its_clock_reaches_abort_after_s() -> None:
    from readsync.session import SessionAborted

    presenter = HeadlessPresenter(rate_hz=10, abort_after_s=0.25)
    presenter.start_passage(Passage(id="p1", text="a"), [])
    assert [presenter.tick()[0] for _ in range(3)] == pytest.approx([0.1, 0.2, 0.3])
    question = Question(id="q1", text="Was it?", answer=True)
    calls = (presenter.tick, lambda: presenter.show_prompt("q"), lambda: presenter.ask(question))
    for call in calls:
        with pytest.raises(SessionAborted):
            call()


def test_the_headless_presenter_stops_when_its_clock_equals_abort_after_s() -> None:
    from readsync.session import SessionAborted

    presenter = HeadlessPresenter(rate_hz=10, abort_after_s=0.2)
    presenter.start_passage(Passage(id="p1", text="a"), [])
    assert [presenter.tick()[0] for _ in range(2)] == [0.1, 0.2]
    with pytest.raises(SessionAborted):
        presenter.tick()


def test_a_question_that_begins_before_the_abort_time_is_answered() -> None:
    presenter = HeadlessPresenter(seconds_per_question=1.0, abort_after_s=0.5)
    response = presenter.ask(Question(id="q1", text="One?", answer=True))
    assert (response.onset, response.response_time) == (0.0, 1.0)


def test_an_experimenter_abort_closes_the_trial_the_log_and_the_tracker(tmp_path: Path) -> None:
    from readsync.session import SessionAborted

    class _Closing(_TrialTracker):
        def close(self) -> None:
            self.calls.append("close")

    tracker = _Closing()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(abort_after_s=0.5),
        log=log,
    )
    with pytest.raises(SessionAborted):
        session.run_items([StimulusItem(passage=Passage(id="p1", text="a b c"), condition="high")])
    assert tracker.calls == ["begin p1 3", "drift", "start", "stop", "end p1 high aborted", "close"]
    end = log.events()[-1]
    assert (end["type"], end["status"], end["exception"]) == (
        "session_end", "aborted", "SessionAborted",
    )


def test_a_trial_stopped_at_its_prompt_is_still_closed_as_aborted(tmp_path: Path) -> None:
    from readsync.session import SessionAborted

    tracker = _TrialTracker()
    item = StimulusItem(
        passage=Passage(id="p1", text="a b c"),
        condition="high",
        questions=[Question(id="q1", text="One?", answer=True)],
        question_position="before",
    )
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(abort_after_s=0.0),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    )
    with pytest.raises(SessionAborted):
        session.run_items([item])
    assert tracker.calls == ["begin p1 3", "end p1 high aborted"]


def test_a_trial_stopped_during_its_questions_is_closed_as_aborted(tmp_path: Path) -> None:
    from readsync.session import SessionAborted

    tracker = _TrialTracker()
    item = StimulusItem(
        passage=Passage(id="p1", text="a b c"),
        condition="high",
        questions=[
            Question(id="q1", text="One?", answer=True),
            Question(id="q2", text="Two?", answer=True),
        ],
    )
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        # The first question begins at 0.1 s and the second at 1.1 s.
        presenter=HeadlessPresenter(seconds_per_passage=0.1, abort_after_s=0.5),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    )
    with pytest.raises(SessionAborted):
        session.run_items([item])
    assert tracker.calls == ["begin p1 3", "drift", "start", "stop", "end p1 high aborted"]
    assert sum(e["type"] == "response" for e in session.log.events()) == 1


def test_a_drift_check_that_the_tracker_asks_to_repeat_runs_again_before_recording(
    tmp_path: Path,
) -> None:
    class _Escaped(_TrialTracker):
        """Reports Escape at the first check, as the EyeLink does, then succeeds."""

        def __init__(self) -> None:
            super().__init__()
            self.last_calibration_message = "GOOD 0.31 deg"
            self.outcomes: list[tuple[int, float | None]] = [(27, None), (0, 0.3)]

        def drift_correct(self) -> float | None:
            super().drift_correct()
            self.last_drift_status, error = self.outcomes.pop(0)
            self.repeat_drift_check = self.last_drift_status == 27
            return error

    tracker = _Escaped()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
    ).run_items([StimulusItem(passage=Passage(id="p1", text="a b c"), condition="high")])
    assert tracker.calls == [
        "begin p1 3", "drift", "drift", "start", "stop", "end p1 high completed",
    ]
    checks = [
        (e["type"], e.get("drift_status"), e.get("error"))
        for e in log.events()
        if e["type"] in ("calibration", "drift_check")
    ]
    assert checks == [
        ("calibration", None, None),
        ("drift_check", 27, None),
        # The escaped check may have led to a recalibration, so the outcome is
        # logged even though its message repeats the first one.
        ("calibration", None, None),
        ("drift_check", 0, 0.3),
    ]


def test_session_markers_and_events_carry_the_default_trigger_codes(tmp_path: Path) -> None:
    sink = NullMarkerSink()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    # The text sits where the NullTracker's synthetic gaze sweeps, so words are entered.
    ReadingSession(
        participant="p",
        tracker=NullTracker(width=1920, height=1080),
        presenter=HeadlessPresenter(seconds_per_passage=0.5, rate_hz=30),
        log=log,
        marker_sink=sink,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    ).run([Passage(id="p1", text="the cat sat on the mat")])
    events = log.events()
    start = next(e for e in events if e["type"] == "session_start")
    assert start["trigger_codes"] == {
        "passage_onset": 10, "passage_offset": 11, "prompt": 20, "response": 30,
    }
    assert [(e["type"], e["code"]) for e in events if "code" in e] == [
        ("passage_onset", 10), ("passage_offset", 11),
    ]
    assert [(m.label, m.code) for m in sink.markers if m.code is not None] == [
        ("passage_onset", 10), ("passage_offset", 11),
    ]
    assert any(m.label == "word_enter" for m in sink.markers)
    with log_to_csv(log, tmp_path / "s.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [(row["type"], row["code"]) for row in rows if row["code"]] == [
        ("passage_onset", "10"), ("passage_offset", "11"),
    ]


def test_prompts_and_responses_carry_their_trigger_codes(tmp_path: Path) -> None:
    session, log, _ = _annotated_session(tmp_path, question_position="before")
    session.run_items([_annotated_item(question_position="before")])
    sent = session.marker_sink
    assert isinstance(sent, NullMarkerSink)
    expected = [
        ("prompt", "q1", 20), ("prompt", "q2", 20), ("response", "q1", 30), ("response", "q2", 30),
    ]
    assert [
        (e["type"], e["question"], e["code"])
        for e in log.events()
        if e["type"] in ("prompt", "response")
    ] == expected
    assert [
        (m.label, m.meta["question"], m.code)
        for m in sent.markers
        if m.label in ("prompt", "response")
    ] == expected


@pytest.mark.parametrize("off", [None, {}], ids=["None", "empty"])
def test_a_session_without_trigger_codes_sends_and_logs_none(
    tmp_path: Path, off: dict[str, int] | None
) -> None:
    sink = NullMarkerSink()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
        marker_sink=sink,
        trigger_codes=off,
    ).run([Passage(id="p1", text="a")])
    events = log.events()
    assert next(e for e in events if e["type"] == "session_start")["trigger_codes"] == {}
    assert all("code" not in e for e in events)
    assert [m.code for m in sink.markers] == [None, None]


@pytest.mark.parametrize(
    ("codes", "error", "message"),
    [
        ({"region_enter": 40}, ValueError, "'region_enter' cannot have a trigger code"),
        ({"passage_onset": 0}, ValueError, "must be an integer from 1 to 255, got 0"),
        # False is not a mapping, and None is the way to send no codes.
        (False, TypeError, "must be a mapping of marker labels to codes"),
    ],
    ids=["label", "code", "not a mapping"],
)
def test_a_bad_trigger_table_is_refused_before_the_tracker_connects(
    tmp_path: Path, codes: object, error: type[Exception], message: str
) -> None:
    tracker = _Recorder()
    with pytest.raises(error, match=message):
        ReadingSession(
            participant="p",
            tracker=tracker,
            presenter=HeadlessPresenter(),
            log=EventLog(tmp_path / "s.log", key=new_data_key()),
            trigger_codes=codes,  # type: ignore[arg-type]
        )
    assert tracker.calls == []


def test_a_session_keeps_the_trigger_table_it_checked(tmp_path: Path) -> None:
    codes = {"passage_onset": 1}
    sink = NullMarkerSink()
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
        marker_sink=sink,
        trigger_codes=codes,
    )
    codes.update(passage_onset=0, passage_offset=2)  # changed after the check
    with pytest.raises(TypeError):
        session.trigger_codes["passage_offset"] = 2  # type: ignore[index]
    session.run([Passage(id="p1", text="a")])
    assert [(m.label, m.code) for m in sink.markers] == [
        ("passage_onset", 1), ("passage_offset", None),
    ]
    start = next(e for e in log.events() if e["type"] == "session_start")
    assert start["trigger_codes"] == {"passage_onset": 1}
