"""Tests for the CSV export, including the integrity-failure path."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from readsync.export import events_to_csv, log_to_csv
from readsync.security import new_data_key
from readsync.storage import EventLog, IntegrityError


def test_columns_put_common_keys_first_and_keep_the_rest(tmp_path: Path) -> None:
    events = [
        {"zeta": 1, "type": "gaze", "t": 0.1, "x": 3.0, "y": 4.0, "valid": True, "tracker_t": 0.09},
        {"type": "response", "t": 0.2, "passage": "p1", "correct": True},
    ]
    out = events_to_csv(events, tmp_path / "s.csv")
    with out.open(encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh))
    assert header[:7] == ["type", "t", "tracker_t", "passage", "x", "y", "valid"]
    assert set(header) == {
        "type", "t", "tracker_t", "passage", "x", "y", "valid", "zeta", "correct",
    }


def test_export_round_trips_values(tmp_path: Path) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    log.append({"type": "session_start", "participant": "p"})
    log.append({"type": "gaze", "t": 0.5, "x": 1.0, "y": 2.0, "valid": False})
    out = log_to_csv(log, tmp_path / "s.csv")
    with out.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["type"] == "session_start"
    assert rows[1]["valid"] == "False"


def test_export_refuses_a_tampered_log(tmp_path: Path) -> None:
    key = new_data_key()
    path = tmp_path / "s.log"
    log = EventLog(path, key=key)
    for index in range(3):
        log.append({"type": "gaze", "t": float(index)})
    lines = path.read_bytes().splitlines()
    # Remove an interior record, which breaks the hash chain on the next read.
    path.write_bytes(b"\n".join([lines[0], lines[2]]) + b"\n")
    with pytest.raises(IntegrityError):
        log_to_csv(log, tmp_path / "out.csv")


def test_interest_areas_export_one_row_per_word_with_regions(tmp_path: Path) -> None:
    from readsync.export import interest_areas_to_csv
    from readsync.stimuli import StimulusItem
    from readsync.text import FixedWidthLayout, Passage, Region

    layout = FixedWidthLayout(char_width=10, line_height=30, max_chars_per_line=12, x0=5, y0=7)
    item = StimulusItem(
        passage=Passage(id="p1", text="The cat sat on the mat."),
        regions=[Region(id="target", start=1, end=3, layer="vocabulary")],
    )
    plain = Passage(id="p2", text="Hello")
    out = interest_areas_to_csv([item, plain], tmp_path / "ia.csv", layout)
    with out.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["passage"] for r in rows] == ["p1"] * 6 + ["p2"]
    assert rows[0] == {
        "passage": "p1", "word": "0", "text": "The", "line": "0",
        "x1": "5", "y1": "7", "x2": "35", "y2": "37",
        "region": "", "layer": "", "role": "",
    }
    assert (rows[1]["region"], rows[1]["layer"], rows[1]["role"]) == (
        "target", "vocabulary", "target",
    )
    assert rows[3]["line"] == "1"  # 'on' wraps to the second line
    assert rows[6]["region"] == ""


def test_lists_are_exported_as_json(tmp_path: Path) -> None:
    import json

    out = events_to_csv([{"type": "session_start", "planned": ["p1", "p 2"]}], tmp_path / "s.csv")
    with out.open(encoding="utf-8", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert json.loads(row["planned"]) == ["p1", "p 2"]


def test_a_layout_that_evaluates_as_false_is_still_used() -> None:
    from readsync.export import interest_area_rows
    from readsync.text import FixedWidthLayout, Passage

    class _Falsy(FixedWidthLayout):
        def __bool__(self) -> bool:
            return False

    # Only a missing layout is replaced by the default.
    layout = _Falsy(char_width=20)
    row = interest_area_rows([Passage(id="p1", text="cat")], layout)[0]
    assert (row["x1"], row["x2"]) == (layout.x0, layout.x0 + 3 * 20)


def test_nested_values_are_exported_as_json(tmp_path: Path) -> None:
    import json

    # Python's None must become JSON's null.
    tracker = {"backend": "eyelink", "screen_size": [1920, 1080], "edf": None}
    out = events_to_csv([{"type": "session_start", "tracker": tracker}], tmp_path / "s.csv")
    with out.open(encoding="utf-8", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert json.loads(row["tracker"]) == tracker


def test_the_start_time_is_left_out_of_the_event_csv_unless_asked(tmp_path: Path) -> None:
    start = {"type": "session_start", "participant": "p", "started_utc": "2026-12-03T09:15:00Z"}
    with events_to_csv([start], tmp_path / "a.csv").open(encoding="utf-8", newline="") as fh:
        assert "started_utc" not in next(csv.reader(fh))
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    log.append(start)
    with log_to_csv(log, tmp_path / "b.csv").open(encoding="utf-8", newline="") as fh:
        assert "started_utc" not in next(csv.reader(fh))
    out = log_to_csv(log, tmp_path / "c.csv", include_start_time=True)
    with out.open(encoding="utf-8", newline="") as fh:
        assert next(csv.DictReader(fh))["started_utc"] == "2026-12-03T09:15:00Z"
