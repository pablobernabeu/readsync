"""Tests of what a session records about its software and materials."""

from __future__ import annotations

import hashlib
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import readsync
from readsync.security import new_data_key
from readsync.session import HeadlessPresenter, ReadingSession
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
