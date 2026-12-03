"""Tests of what a session records about its software, materials and set-up."""

from __future__ import annotations

import dataclasses
import hashlib
import math
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import readsync
from readsync.security import new_data_key
from readsync.session import HeadlessPresenter, ReadingSession, SetupRecord
from readsync.stimuli import StimulusItem
from readsync.storage import EventLog
from readsync.text import FixedWidthLayout, Passage
from readsync.trackers import NullTracker


def _session_start(
    tmp_path: Path, passages: list[Passage], **options: object
) -> dict[str, Any]:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
        **options,
    )
    session.run(passages)
    return next(e for e in log.events() if e["type"] == "session_start")


def test_session_start_records_the_software_that_ran_the_session(tmp_path: Path) -> None:
    start = _session_start(tmp_path, [Passage(id="p1", text="a")])
    assert start["software"] == {
        "readsync": readsync.__version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }


def test_session_start_records_when_the_session_started_in_utc(tmp_path: Path) -> None:
    before = datetime.now(timezone.utc).replace(microsecond=0)
    start = _session_start(tmp_path, [Passage(id="p1", text="a")])
    after = datetime.now(timezone.utc)
    started = datetime.strptime(start["started_utc"], "%Y-%m-%dT%H:%M:%SZ")
    assert before <= started.replace(tzinfo=timezone.utc) <= after


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset is available only on Unix")
def test_started_utc_does_not_follow_the_local_time_zone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a machine set to UTC, as CI runners are, local time would pass the test above.
    monkeypatch.setenv("TZ", "JST-9")  # POSIX form of UTC+9, which needs no time zone database
    time.tzset()
    try:
        test_session_start_records_when_the_session_started_in_utc(tmp_path)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_session_start_records_the_layout_that_defines_the_word_boxes(tmp_path: Path) -> None:
    layout = FixedWidthLayout(char_width=12, line_height=30, max_chars_per_line=60, x0=200, y0=400)
    start = _session_start(tmp_path, [Passage(id="p1", text="a")], layout=layout)
    assert FixedWidthLayout(**start["layout"]) == layout


def test_session_start_records_a_hash_of_each_passage_text(tmp_path: Path) -> None:
    # A passage shown twice is recorded once.
    passages = [
        Passage(id="p1", text="the cat sat"),
        Passage(id="p2", text="a dog ran"),
        Passage(id="p1", text="the cat sat"),
    ]
    start = _session_start(tmp_path, passages)
    assert start["passages_sha256"] == {
        "p1": hashlib.sha256(b"the cat sat").hexdigest(),
        "p2": hashlib.sha256(b"a dog ran").hexdigest(),
    }


def test_the_digest_is_of_the_raw_text_in_utf8(tmp_path: Path) -> None:
    text = "  Ça coûte 5 €.\n"
    start = _session_start(tmp_path, [Passage(id="p1", text=text)])
    assert start["passages_sha256"] == {"p1": hashlib.sha256(text.encode("utf-8")).hexdigest()}


class _Recorder(NullTracker):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def connect(self) -> None:
        self.calls.append("connect")

    def close(self) -> None:
        self.calls.append("close")


def test_one_passage_id_with_two_texts_is_refused_before_the_tracker_connects(
    tmp_path: Path,
) -> None:
    tracker = _Recorder()
    session = ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
    )
    items = [
        StimulusItem(passage=Passage(id="p1", text="the cat sat")),
        StimulusItem(passage=Passage(id="p1", text="the cat sat down")),
    ]
    with pytest.raises(ValueError, match="'p1'"):
        session.run_items(items)
    assert tracker.calls == []


def test_session_start_records_the_setup_when_one_is_given(tmp_path: Path) -> None:
    setup = SetupRecord(
        viewing_distance_m=0.6, screen_size_m=(0.53, 0.3), head_support="chin rest",
        lighting="moderate",
    )
    start = _session_start(tmp_path, [Passage(id="p1", text="a")], setup=setup)
    assert start["setup"] == {
        "viewing_distance_m": 0.6,
        "screen_size_m": [0.53, 0.3],
        "head_support": "chin rest",
        "lighting": "moderate",
    }
    assert "setup" not in _session_start(tmp_path / "none", [Passage(id="p1", text="a")])


def test_setup_record_is_exported_by_the_package() -> None:
    assert readsync.SetupRecord is SetupRecord
    assert "SetupRecord" in readsync.__all__


def test_a_setup_record_may_leave_every_field_unset() -> None:
    assert SetupRecord() == SetupRecord(
        viewing_distance_m=None, screen_size_m=None, head_support=None, lighting=None
    )


def test_a_setup_record_cannot_be_changed_after_its_checks() -> None:
    setup = SetupRecord(viewing_distance_m=0.6)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setup.viewing_distance_m = 60  # type: ignore[misc]


def test_a_screen_size_given_as_a_list_is_kept_as_a_pair() -> None:
    # A list inside the frozen record could be changed after it was checked.
    assert SetupRecord(screen_size_m=[0.53, 0.3]).screen_size_m == (0.53, 0.3)


@pytest.mark.parametrize(
    "fields",
    [
        {"viewing_distance_m": 60},  # centimetres typed as metres
        {"viewing_distance_m": 5.0},
        {"viewing_distance_m": 0},
        {"viewing_distance_m": -0.6},
        {"viewing_distance_m": math.nan},
        {"viewing_distance_m": True},
        {"viewing_distance_m": "0.6"},
        {"screen_size_m": (53.0, 30.0)},
        {"screen_size_m": (0.53, 0.0)},
        {"screen_size_m": (0.53,)},
        {"screen_size_m": (0.53, 0.3, 0.1)},
        {"screen_size_m": 0.53},
        {"head_support": "x" * 61},
        {"head_support": 1},
        {"lighting": "dim"},
    ],
    ids=lambda fields: f"{next(iter(fields))}={next(iter(fields.values()))!r}"[:40],
)
def test_a_setup_record_refuses_a_value_outside_its_limits(fields: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=next(iter(fields))):
        SetupRecord(**fields)


def test_a_head_support_of_sixty_characters_is_accepted() -> None:
    assert SetupRecord(head_support="x" * 60).head_support == "x" * 60


def test_a_setup_that_is_not_a_setup_record_is_refused(tmp_path: Path) -> None:
    # A mapping could carry free-form notes about a participant into the
    # unencrypted CSV export.
    with pytest.raises(TypeError, match="SetupRecord or None, got an object of type dict$"):
        ReadingSession(
            participant="p",
            tracker=NullTracker(),
            presenter=HeadlessPresenter(),
            log=EventLog(tmp_path / "s.log", key=new_data_key()),
            setup={"viewing_distance_m": 0.6, "notes": "tired"},
        )
