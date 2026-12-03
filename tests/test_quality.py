"""Tests for the per-session data-quality report."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from readsync.quality import log_quality, quality_to_json, session_quality
from readsync.security import new_data_key
from readsync.session import HeadlessPresenter, ReadingSession
from readsync.storage import EventLog
from readsync.text import FixedWidthLayout, Passage
from readsync.trackers import GazeSample, NullTracker


def _recorded_log(tmp_path: Path) -> EventLog:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p-anon-q",
        tracker=NullTracker(width=1920, height=1080),
        presenter=HeadlessPresenter(seconds_per_passage=1.0, rate_hz=30),
        log=log,
        layout=FixedWidthLayout(
            char_width=16, line_height=40, max_chars_per_line=80, x0=50, y0=525
        ),
    )
    session.run([Passage(id="p1", text="the cat sat"), Passage(id="p2", text="a dog ran")])
    return log


def test_report_summarises_a_recorded_session(tmp_path: Path) -> None:
    report = log_quality(_recorded_log(tmp_path), expected_rate_hz=30)
    assert report.participant == "p-anon-q"
    assert report.n_passages == 2
    assert report.n_samples > 0
    assert report.invalid_proportion == 0.0  # the NullTracker never blinks
    # the headless clock polls at the expected rate, so loss is near zero
    assert report.sample_loss is not None and report.sample_loss < 0.1
    assert len(report.passages) == 2
    assert all(p.duration > 0 for p in report.passages)


def test_report_counts_checks_and_responses() -> None:
    events = [
        {"type": "session_start", "participant": "p"},
        {"type": "calibration", "detail": "GOOD 0.3 deg"},
        {"type": "drift_check", "passage": "p1", "error": 0.5},
        {"type": "drift_check", "passage": "p2", "error": None},
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 0.5, "x": 2.0, "y": 1.0, "valid": False},
        {"type": "gaze", "t": 1.0, "x": 3.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 1.0, "passage": "p1"},
        {"type": "response", "t": 2.0, "onset": 1.5, "passage": "p1", "question": "q1",
         "kind": "literal", "region": None, "response": True, "correct": True},
        {"type": "response", "t": 3.0, "onset": 2.5, "passage": "p1", "question": "q2",
         "kind": "literal", "region": None, "response": False, "correct": False},
        {"type": "session_end", "participant": "p"},
    ]
    report = session_quality(events, expected_rate_hz=2)
    assert report.calibration == ["GOOD 0.3 deg"]
    assert report.drift_errors == [0.5, None]
    assert report.n_responses == 2 and report.n_correct == 1
    assert report.passages[0].n_samples == 3
    assert report.passages[0].invalid_proportion == round(1 / 3, 4)
    assert report.passages[0].largest_gap == 0.5
    assert report.observed_rate_hz == 2.0
    assert report.sample_loss == 0.0


def test_report_writes_json(tmp_path: Path) -> None:
    report = session_quality([], expected_rate_hz=None)
    out = quality_to_json(report, tmp_path / "sub" / "quality.json")
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["n_passages"] == 0
    assert data["sample_loss"] is None


def test_unterminated_passage_is_reported_incomplete() -> None:
    events = [
        {"type": "session_start", "participant": "p"},
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 0.5, "x": 2.0, "y": 1.0, "valid": True},
    ]
    report = session_quality(events)
    assert report.n_passages == 1
    assert report.n_samples == 2
    assert report.passages[0].complete is False
    assert report.passages[0].duration == 0.5


def test_single_sample_passage_cannot_zero_the_session_rate() -> None:
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 0.0, "passage": "p1"},
        {"type": "passage_onset", "t": 1.0, "passage": "p2"},
        {"type": "gaze", "t": 1.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 1.5, "x": 2.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 2.0, "x": 3.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 2.0, "passage": "p2"},
    ]
    report = session_quality(events, expected_rate_hz=2)
    # Two intervals over one second of passage time, and every expected sample
    # arrived, including the single sample of the instantaneous first passage.
    assert report.observed_rate_hz == 2.0
    assert report.sample_loss == 0.0
    assert report.passages[0].n_samples == 1
    assert report.passages[0].duration == 0.0


def test_loss_counts_samples_missing_at_the_end_of_a_passage() -> None:
    # The link delivers 60 Hz samples for the first second of a ten-second
    # passage and nothing after that.
    gaze = [
        {"type": "gaze", "t": i / 60, "tracker_t": i / 60, "x": 1.0, "y": 1.0, "valid": True}
        for i in range(61)
    ]
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *gaze,
        {"type": "passage_offset", "t": 10.0, "passage": "p1"},
    ]
    report = session_quality(events, expected_rate_hz=60)
    passage = report.passages[0]
    assert passage.duration == 10.0
    assert passage.largest_gap == 9.0
    assert passage.sample_loss == pytest.approx(0.9, abs=0.002)
    assert report.sample_loss == pytest.approx(0.9, abs=0.002)


def test_a_passage_without_samples_counts_as_lost_and_stale_samples_are_counted() -> None:
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "passage_offset", "t": 2.0, "passage": "p1"},
        {"type": "passage_onset", "t": 3.0, "passage": "p2"},
        {"type": "gaze", "t": 3.0, "tracker_t": 100.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 4.0, "tracker_t": 100.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 5.0, "tracker_t": 100.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 5.0, "passage": "p2"},
    ]
    report = session_quality(events, expected_rate_hz=1)
    assert report.passages[0].sample_loss == 1.0
    assert report.passages[0].largest_gap == 2.0
    assert report.passages[1].n_stale == 2
    assert report.n_stale == 2
    # The repeats are not new samples, so p2 received one sample in three
    # and has no new sample after its onset.
    assert report.passages[1].largest_gap == 2.0
    assert report.sample_loss == pytest.approx(1 - 1 / 6, abs=1e-4)


def test_invalid_count_sums_raw_counts_not_rounded_proportions() -> None:
    # 10,001 samples with one invalid: the rounded per-passage proportion would
    # reconstruct zero invalid samples, so the report must carry raw counts.
    gaze = [
        {"type": "gaze", "t": i / 1000.0, "x": 1.0, "y": 1.0, "valid": i != 0}
        for i in range(10_001)
    ]
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *gaze,
        {"type": "passage_offset", "t": 11.0, "passage": "p1"},
    ]
    report = session_quality(events)
    assert report.passages[0].n_invalid == 1
    assert report.invalid_proportion > 0.0


@pytest.mark.parametrize("rate", [0, -60, float("nan"), float("inf")])
def test_expected_rate_must_be_positive_and_finite(rate: float) -> None:
    # A NaN rate would otherwise report no loss and an infinite one total loss.
    with pytest.raises(ValueError, match="positive"):
        session_quality([], expected_rate_hz=rate)


def test_report_carries_the_session_status_and_plan() -> None:
    events = [
        {"type": "session_start", "participant": "p", "session": "s1", "planned": ["a", "b"]},
        {"type": "passage_onset", "t": 0.0, "passage": "a"},
        {"type": "passage_offset", "t": 1.0, "passage": "a"},
        {"type": "session_end", "participant": "p", "session": "s1", "status": "aborted"},
    ]
    report = session_quality(events)
    assert (report.session, report.status, report.n_planned, report.n_passages) == (
        "s1", "aborted", 2, 1,
    )
    assert session_quality(events[:-1]).status is None


def test_samples_that_repeat_the_tracker_time_do_not_count_as_received() -> None:
    # The link stops delivering new samples one second into a ten-second
    # passage, and every later poll returns the last sample again.
    gaze = [
        {
            "type": "gaze", "t": i / 60, "tracker_t": min(i, 60) / 60,
            "x": 1.0, "y": 1.0, "valid": True,
        }
        for i in range(601)
    ]
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *gaze,
        {"type": "passage_offset", "t": 10.0, "passage": "p1"},
    ]
    report = session_quality(events, expected_rate_hz=60)
    passage = report.passages[0]
    assert (passage.n_samples, passage.n_stale) == (601, 540)
    assert passage.sample_loss == report.sample_loss == pytest.approx(1 - 61 / 601, abs=1e-4)
    assert passage.largest_gap == 9.0
    assert passage.observed_rate_hz == report.observed_rate_hz == 6.0


def _polled_passage(
    passage: str, onset: float, seconds: float, step: int
) -> list[dict[str, object]]:
    """A passage polled at 144 Hz whose tracker answers every ``step``th poll."""
    frames = int(seconds * 144)
    return [
        {"type": "passage_onset", "t": onset, "passage": passage},
        *[
            {
                "type": "gaze", "t": onset + i / 144, "tracker_t": onset + i / 144,
                "x": 1.0, "y": 1.0, "valid": True,
            }
            for i in range(0, frames + 1, step)
        ],
        {"type": "passage_offset", "t": onset + frames / 144, "passage": passage},
    ]


def test_an_expected_rate_below_the_rate_of_new_samples_is_refused() -> None:
    events = _polled_passage("p1", 0.0, 10.0, 2)  # 72 new samples a second
    with pytest.raises(ValueError, match="expected_rate_hz=60"):
        session_quality(events, expected_rate_hz=60)
    report = session_quality(events, expected_rate_hz=144)
    assert report.sample_loss == pytest.approx(0.5, abs=0.01)


def test_one_passage_is_enough_to_refuse_a_low_rate() -> None:
    # Across the session, new samples arrive at under 60 Hz, but the first
    # passage received them at 144 Hz.
    events = _polled_passage("p1", 0.0, 5.0, 1) + _polled_passage("p2", 10.0, 30.0, 4)
    with pytest.raises(ValueError, match="'p1'"):
        session_quality(events, expected_rate_hz=60)


def test_frame_jitter_at_the_right_rate_is_not_refused() -> None:
    # A short passage whose frames ran 1% fast, with the last one early.
    times = [i / 60.6 for i in range(7)]
    times[-1] -= 0.004
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *[
            {"type": "gaze", "t": t, "tracker_t": t, "x": 1.0, "y": 1.0, "valid": True}
            for t in times
        ],
        {"type": "passage_offset", "t": times[-1], "passage": "p1"},
    ]
    assert session_quality(events, expected_rate_hz=60).sample_loss == 0.0


def _passage_at(rate_hz: float, seconds: float) -> list[dict[str, object]]:
    """A passage whose every frame, at ``rate_hz``, brought a new sample."""
    times = [i / rate_hz for i in range(round(seconds * rate_hz) + 1)]
    return [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *[
            {"type": "gaze", "t": t, "tracker_t": t, "x": 1.0, "y": 1.0, "valid": True}
            for t in times
        ],
        {"type": "passage_offset", "t": times[-1], "passage": "p1"},
    ]


def test_a_display_running_slightly_fast_is_not_refused_over_a_long_passage() -> None:
    # A minute at 60.3 Hz, half a per cent above the nominal 60 Hz.
    assert session_quality(_passage_at(60.3, 60.0), expected_rate_hz=60).sample_loss == 0.0
    # A display 5% faster than the rate given is beyond the allowance.
    with pytest.raises(ValueError, match="expected_rate_hz=60"):
        session_quality(_passage_at(63.0, 60.0), expected_rate_hz=60)


def test_repeats_between_new_samples_do_not_make_a_right_rate_too_low() -> None:
    # Polled at 144 Hz, with a new sample at every third poll, so 48 Hz.
    gaze = [
        {
            "type": "gaze", "t": i / 144, "tracker_t": (i // 3) * 3 / 144,
            "x": 1.0, "y": 1.0, "valid": True,
        }
        for i in range(1441)
    ]
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *gaze,
        {"type": "passage_offset", "t": 10.0, "passage": "p1"},
    ]
    assert session_quality(events, expected_rate_hz=48).sample_loss == pytest.approx(0.0, abs=0.01)


def test_a_passage_left_open_by_the_next_onset_is_reported_incomplete() -> None:
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "tracker_t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_onset", "t": 1.0, "passage": "p2"},
        {"type": "passage_offset", "t": 2.0, "passage": "p2"},
    ]
    report = session_quality(events)
    assert [(p.passage, p.complete) for p in report.passages] == [("p1", False), ("p2", True)]
    assert report.n_samples == 1


def test_a_passage_left_open_by_the_next_onset_is_measured_against_a_given_rate() -> None:
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "tracker_t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 1.0, "tracker_t": 1.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_onset", "t": 2.0, "passage": "p2"},
        {"type": "passage_offset", "t": 3.0, "passage": "p2"},
    ]
    report = session_quality(events, expected_rate_hz=2)
    assert report.passages[0].sample_loss == pytest.approx(1 - 2 / 3, abs=1e-4)


def test_a_passage_cut_short_can_show_a_given_rate_to_be_too_low() -> None:
    # A session that crashed in its only passage, which received 144 new samples a second.
    events = [
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *[
            {"type": "gaze", "t": i / 144, "tracker_t": i / 144, "x": 1.0, "y": 1.0, "valid": True}
            for i in range(721)
        ],
    ]
    with pytest.raises(ValueError, match="expected_rate_hz=60"):
        session_quality(events, expected_rate_hz=60)


def test_events_from_two_sessions_are_refused() -> None:
    # A session that crashed in p2 and its restart, in a log of its own.
    crashed = [
        {"type": "session_start", "participant": "p", "session": "s1", "planned": ["p1", "p2"]},
        {"type": "passage_onset", "t": 0.0, "passage": "p2"},
    ]
    restart = [
        {"type": "session_start", "participant": "p", "session": "s2", "planned": ["p2"]},
        {"type": "passage_onset", "t": 0.0, "passage": "p2"},
        {"type": "passage_offset", "t": 1.0, "passage": "p2"},
        {"type": "session_end", "participant": "p", "session": "s2", "status": "completed"},
    ]
    with pytest.raises(ValueError, match="more than one session"):
        session_quality(crashed + restart)
    assert session_quality(restart).session == "s2"


def test_a_log_from_0_1_0_that_holds_two_sessions_is_still_reported() -> None:
    # readsync 0.1.0 appended each session of a participant to one log and
    # recorded no session identifier.
    one = [
        {"type": "session_start", "participant": "P01"},
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "passage_offset", "t": 1.0, "passage": "p1"},
        {"type": "session_end", "participant": "P01"},
    ]
    two = [{**e, "passage": "p2"} if "passage" in e else e for e in one]
    assert [p.passage for p in session_quality(one + two).passages] == ["p1", "p2"]
    other = [{**e, "participant": "P02"} if "participant" in e else e for e in two]
    with pytest.raises(ValueError, match="more than one session"):
        session_quality(one + other)
    # A session with an identifier is never reported with one without, in either order.
    with_id = [{**e, "session": "s1"} if "participant" in e else e for e in one]
    for joined in (with_id + two, two + with_id):
        with pytest.raises(ValueError, match="more than one session"):
            session_quality(joined)


_EYELINK = {"backend": "eyelink", "sample_rate": 1000}
# What NullTracker.describe records, which marks a tracker with a new sample on every frame.
_NULL_TRACKER = {"backend": "null", "synthetic": True}


def _framed_session(tracker: dict[str, object] | None) -> list[dict[str, object]]:
    """A session that records ``tracker``, with a new sample on every other of ten frames."""
    start: dict[str, object] = {"type": "session_start", "participant": "p"}
    if tracker is not None:
        start["tracker"] = tracker
    return [
        start,
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        *[
            {"type": "gaze", "t": i / 60, "tracker_t": i / 60, "x": 1.0, "y": 1.0, "valid": True}
            for i in range(0, 10, 2)
        ],
        {"type": "passage_offset", "t": 9 / 60, "passage": "p1", "frames": 10,
         "dropped_frames": 1},
    ]


def test_without_a_rate_the_loss_is_measured_against_the_frames_polled() -> None:
    events = _framed_session(_EYELINK)
    report = session_quality(events)
    passage = report.passages[0]
    assert (passage.n_frames, passage.dropped_frames) == (10, 1)
    no_drops = [*events[:-1], {**events[-1], "dropped_frames": 0}]
    assert session_quality(no_drops).passages[0].dropped_frames == 0
    assert passage.sample_loss == report.sample_loss == 0.5
    # A rate, where given, decides the samples expected.
    by_rate = session_quality(events, expected_rate_hz=30)
    assert by_rate.passages[0].sample_loss == pytest.approx(1 - 5 / 5.5, abs=1e-4)
    assert by_rate.sample_loss == pytest.approx(1 - 5 / 5.5, abs=1e-4)


@pytest.mark.parametrize(
    ("tracker", "loss"),
    [
        (_EYELINK, 0.5),
        (_NULL_TRACKER, 0.5),
        ({"backend": "webcam", "max_rate_hz": 30.0}, None),
        (None, None),
    ],
    ids=["eyelink", "null", "webcam", "no tracker entry"],
)
def test_without_a_rate_only_trackers_as_fast_as_the_display_expect_a_sample_per_frame(
    tracker: dict[str, object] | None, loss: float | None
) -> None:
    # A webcam that delivers 30 samples a second has a new sample on every
    # other frame of a 60 Hz display without losing any.
    report = session_quality(_framed_session(tracker))
    assert report.passages[0].n_frames == 10
    assert report.passages[0].sample_loss == report.sample_loss == loss
    by_rate = session_quality(_framed_session(tracker), expected_rate_hz=30)
    assert by_rate.sample_loss == pytest.approx(1 - 5 / 5.5, abs=1e-4)


class _LosingTracker(NullTracker):
    """Returns no sample on every other poll, as a link that loses half its samples would."""

    def __init__(self) -> None:
        super().__init__()
        self._polls = 0

    def poll(self, t: float) -> GazeSample | None:
        self._polls += 1
        return super().poll(t) if self._polls % 2 else None

    def describe(self) -> dict[str, object]:
        """Record the tracker as a NullTracker, which has a new sample on every frame."""
        return _NULL_TRACKER


def test_a_recorded_session_reports_its_loss_without_a_rate(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=_LosingTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=1.0, rate_hz=120),
        log=log,
    )
    session.run([Passage(id="p1", text="the cat sat")])
    report = log_quality(log)
    assert report.passages[0].n_frames == 120
    assert report.sample_loss == 0.5


class _StallingTracker(NullTracker):
    """Returns its newest sample again once the link stalls, as getNewestSample does."""

    def __init__(self, stall_after: int) -> None:
        super().__init__()
        self.stall_after = stall_after
        self._polls = 0
        self._last: GazeSample | None = None

    def poll(self, t: float) -> GazeSample | None:
        self._polls += 1
        if self._polls > self.stall_after and self._last is not None:
            return self._last
        self._last = super().poll(t)
        return self._last

    def describe(self) -> dict[str, object]:
        """Record the tracker as a NullTracker, which has a new sample on every frame."""
        return _NULL_TRACKER


def test_a_stalled_link_shows_as_loss_without_a_rate(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    ReadingSession(
        participant="p",
        tracker=_StallingTracker(stall_after=12),
        presenter=HeadlessPresenter(seconds_per_passage=1.0, rate_hz=60),
        log=log,
    ).run([Passage(id="p1", text="the cat sat")])
    report = log_quality(log)
    passage = report.passages[0]
    assert (passage.n_frames, passage.n_stale) == (60, 48)
    assert passage.sample_loss == pytest.approx(0.8)
    assert report.sample_loss == pytest.approx(0.8)


def test_a_log_without_frame_counts_still_gives_a_report() -> None:
    # A log written before passage offsets recorded their frames.
    events = [
        {"type": "session_start", "participant": "p"},
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "gaze", "t": 1.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 1.0, "passage": "p1"},
        {"type": "session_end", "participant": "p", "status": "completed"},
    ]
    report = session_quality(events)
    passage = report.passages[0]
    assert (passage.n_frames, passage.dropped_frames, passage.sample_loss) == (None, None, None)
    assert (report.n_samples, report.observed_rate_hz, report.sample_loss) == (2, 1.0, None)
    assert session_quality(events, expected_rate_hz=1).sample_loss == 0.0


def test_without_a_rate_a_passage_cut_short_is_left_out_of_the_session_loss() -> None:
    events = [
        {"type": "session_start", "participant": "p", "tracker": _EYELINK},
        {"type": "passage_onset", "t": 0.0, "passage": "p1"},
        {"type": "gaze", "t": 0.0, "tracker_t": 0.0, "x": 1.0, "y": 1.0, "valid": True},
        {"type": "passage_offset", "t": 0.05, "passage": "p1", "frames": 4},
        {"type": "passage_onset", "t": 1.0, "passage": "p2"},
        {"type": "gaze", "t": 1.0, "tracker_t": 1.0, "x": 1.0, "y": 1.0, "valid": True},
    ]
    report = session_quality(events)
    assert [p.sample_loss for p in report.passages] == [0.75, None]
    assert report.sample_loss == 0.75
