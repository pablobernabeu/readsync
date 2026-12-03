"""Tests for the CSV export, including the integrity-failure path."""

from __future__ import annotations

import csv
import dataclasses
import hashlib
from pathlib import Path

import pytest

from readsync.export import events_to_csv, log_to_csv
from readsync.security import new_data_key
from readsync.storage import EventLog, IntegrityError
from readsync.text import FixedWidthLayout, Passage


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
        assert list(csv.DictReader(fh)) == [{"type": "session_start", "participant": "p"}]
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    log.append(start)
    with log_to_csv(log, tmp_path / "b.csv").open(encoding="utf-8", newline="") as fh:
        assert list(csv.DictReader(fh)) == [{"type": "session_start", "participant": "p"}]
    out = log_to_csv(log, tmp_path / "c.csv", include_start_time=True)
    with out.open(encoding="utf-8", newline="") as fh:
        assert next(csv.DictReader(fh))["started_utc"] == "2026-12-03T09:15:00Z"


def _session_log(path: Path, layout: FixedWidthLayout, passages: list[Passage]) -> EventLog:
    """A log that opens as a session's does, recording the layout and passage hashes."""
    log = EventLog(path, key=new_data_key())
    log.append(
        {
            "type": "session_start",
            "layout": dataclasses.asdict(layout),
            "passages_sha256": {
                p.id: hashlib.sha256(p.text.encode("utf-8")).hexdigest() for p in passages
            },
        }
    )
    return log


def test_interest_areas_take_the_layout_from_the_session_log(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows, interest_areas_to_csv

    layout = FixedWidthLayout(char_width=10, x0=5)
    passage = Passage(id="p1", text="The cat")
    log = _session_log(tmp_path / "s.log", layout, [passage])
    rows = interest_area_rows([passage], log=log)
    assert rows == interest_area_rows([passage], layout)
    assert interest_area_rows([passage], layout, log=log) == rows  # the logged layout itself
    out = interest_areas_to_csv([passage], tmp_path / "ia.csv", log=log)
    with out.open(encoding="utf-8", newline="") as fh:
        assert [row["x1"] for row in csv.DictReader(fh)] == ["5", "45"]


def test_interest_areas_refuse_a_layout_or_passage_that_differs_from_the_log(
    tmp_path: Path,
) -> None:
    from readsync.export import interest_area_rows, interest_areas_to_csv

    passage = Passage(id="p1", text="The cat")
    log = _session_log(tmp_path / "s.log", FixedWidthLayout(char_width=10), [passage])
    wider = FixedWidthLayout(char_width=12)
    with pytest.raises(ValueError, match="char_width 12 given, 10 logged"):
        interest_areas_to_csv([passage], tmp_path / "ia.csv", wider, log=log)
    assert not (tmp_path / "ia.csv").exists()  # a refused export writes nothing
    edited = Passage(id="p1", text="The dog")
    for layout in (None, FixedWidthLayout(char_width=10)):  # logged or given
        with pytest.raises(ValueError, match="text of passage 'p1'"):
            interest_area_rows([edited], layout, log=log)
    with pytest.raises(ValueError, match="'p2' is not among"):
        interest_area_rows([Passage(id="p2", text="The cat")], log=log)


def test_interest_areas_refuse_a_log_that_records_no_usable_layout(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows

    passage = Passage(id="p1", text="The cat")
    older = EventLog(tmp_path / "older.log", key=new_data_key())
    older.append({"type": "session_start", "participant": "p"})  # from before layouts were logged
    with pytest.raises(ValueError, match="does not record the session's layout"):
        interest_area_rows([passage], log=older)
    unstarted = EventLog(tmp_path / "unstarted.log", key=new_data_key())
    unstarted.append({"type": "calibration", "detail": "GOOD"})  # stopped after calibration
    with pytest.raises(ValueError, match="no session_start"):
        interest_area_rows([passage], log=unstarted)
    partial = EventLog(tmp_path / "partial.log", key=new_data_key())
    partial.append({"type": "session_start", "layout": {"char_width": 10}, "passages_sha256": {}})
    with pytest.raises(ValueError, match="do not match FixedWidthLayout"):
        interest_area_rows([passage], log=partial)
    newer = EventLog(tmp_path / "newer.log", key=new_data_key())
    extra = {**dataclasses.asdict(FixedWidthLayout()), "font": "Consolas"}  # from a later version
    newer.append({"type": "session_start", "layout": extra, "passages_sha256": {}})
    with pytest.raises(ValueError, match="do not match FixedWidthLayout"):
        interest_area_rows([passage], log=newer)
    unhashed = EventLog(tmp_path / "unhashed.log", key=new_data_key())
    unhashed.append({"type": "session_start", "layout": dataclasses.asdict(FixedWidthLayout())})
    with pytest.raises(ValueError, match="'p1' is not among"):
        interest_area_rows([passage], log=unhashed)
    twice = _session_log(tmp_path / "twice.log", FixedWidthLayout(), [passage])
    twice.append(twice.events()[0])
    with pytest.raises(ValueError, match="2 session_start events"):
        interest_area_rows([passage], log=twice)


def test_every_item_is_checked_whatever_its_kind_and_with_a_layout(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows
    from readsync.stimuli import StimulusItem

    layout = FixedWidthLayout(char_width=10)
    shown = [Passage(id="p1", text="The cat"), Passage(id="p2", text="A dog ran")]
    log = _session_log(tmp_path / "s.log", layout, shown)
    edited = [
        StimulusItem(passage=shown[0]),
        StimulusItem(passage=Passage(id="p2", text="A dog sat")),
    ]
    with pytest.raises(ValueError, match="text of passage 'p2'"):
        interest_area_rows(edited, layout, log=log)


def test_a_log_that_evaluates_as_false_is_still_checked(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows

    # A log with no records has a length of 0, so it evaluates as false.
    path = tmp_path / "empty.log"
    path.touch()
    log = EventLog(path, key=new_data_key())
    with pytest.raises(ValueError, match="no session_start"):
        interest_area_rows([Passage(id="p1", text="The cat")], log=log)


def test_interest_areas_refuse_a_log_that_fails_verification(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows

    passage = Passage(id="p1", text="The cat")
    log = _session_log(tmp_path / "s.log", FixedWidthLayout(), [passage])
    log.append({"type": "gaze"})
    log.append({"type": "session_end"})
    lines = log.path.read_bytes().splitlines()
    # Two records swapped after the log was opened break the chain.
    log.path.write_bytes(b"\n".join([lines[0], lines[2], lines[1]]) + b"\n")
    with pytest.raises(IntegrityError):
        interest_area_rows([passage], log=log)


def test_a_generator_gives_the_same_rows_as_a_list(tmp_path: Path) -> None:
    from readsync.export import interest_area_rows, interest_areas_to_csv

    passages = [Passage(id="p1", text="The cat"), Passage(id="p2", text="A dog ran")]
    log = _session_log(tmp_path / "s.log", FixedWidthLayout(), passages)
    rows = interest_area_rows(passages, log=log)
    assert interest_area_rows((p for p in passages), log=log) == rows
    by_list = interest_areas_to_csv(passages, tmp_path / "list.csv", log=log)
    by_generator = interest_areas_to_csv((p for p in passages), tmp_path / "gen.csv", log=log)
    assert by_generator.read_text() == by_list.read_text()
    events = [{"type": "session_start", "started_utc": "2026-12-03T09:15:00Z"}, {"type": "gaze"}]
    for include in (False, True):
        by_list = events_to_csv(events, tmp_path / "list.csv", include_start_time=include)
        by_generator = events_to_csv(
            (event for event in events), tmp_path / "gen.csv", include_start_time=include
        )
        assert by_generator.read_text() == by_list.read_text()
