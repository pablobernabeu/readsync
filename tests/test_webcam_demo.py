"""Tests of examples/webcam_live_demo.py, driven by scripted frames and signals.

The demo needs OpenCV and NumPy, which come with the ``webcam`` extra, so these
tests are skipped without them. The window calls are replaced by stand-ins that
record what would have been drawn. web-demo/test/record.test.mjs checks the
browser demo on the cases that both demos share.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import platform
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone, tzinfo
from importlib.resources import files
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from readsync import EventLog, __version__, load_bundled_set, load_stimulus_set, new_data_key
from readsync.text import Passage
from readsync.webcam import GazeSignals

_DEMO = Path(__file__).resolve().parent.parent / "examples" / "webcam_live_demo.py"
_TEXT = "the cat sat on the mat by the door"


@pytest.fixture(scope="module")
def demo() -> ModuleType:
    pytest.importorskip("cv2")
    pytest.importorskip("numpy")
    spec = importlib.util.spec_from_file_location("webcam_live_demo", _DEMO)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gaze(nx: float, ny: float, *, drift: float = 0.0, openness: float = 0.3) -> GazeSignals:
    """Signals that :class:`_Model` maps to ``(nx, ny)``, with the given drift.

    The iris feature is kept plausible, and the screen position and the drift
    travel in the head-pose fields, which the demo passes to the model unread.
    """
    return GazeSignals(fx=0.5, fy=0.0, yaw=nx, pitch=ny, roll=drift, openness=openness)


class _Model:
    """Maps each frame to the screen position that its signals carry."""

    def map(self, signals: GazeSignals) -> tuple[float, float]:
        return signals.yaw, signals.pitch

    def pose_drift_degrees(self, signals: GazeSignals) -> float:
        return signals.roll


class _Camera:
    """A camera that always returns a small blank frame."""

    def __init__(self, np: Any) -> None:
        self._frame = np.zeros((8, 8, 3), np.uint8)

    def read(self) -> tuple[bool, Any]:
        return True, self._frame.copy()


class _Reader:
    """Gives one scripted frame's signals per call.

    A frame is the index of a word on the passage on screen, which gives gaze at
    that word's centre, or the signals themselves, or ``None`` for no face. The
    words' boxes are those the demo computed for the passage, as captured by
    :func:`_read`.
    """

    def __init__(self, frames: list[object], areas: list[list[Any]], size: tuple[int, int]):
        self._frames = list(frames)
        self._areas = areas
        self._size = size

    def signals(self, rgb: Any) -> GazeSignals | None:
        frame = self._frames.pop(0)
        if not isinstance(frame, int):
            return frame  # type: ignore[return-value]
        area = self._areas[-1][frame]
        width, height = self._size
        return _gaze((area.x1 + area.x2) / 2 / (width - 1), (area.y1 + area.y2) / 2 / (height - 1))


class _Reading:
    """What one run of ``run_reading`` logged and drew."""

    def __init__(self, status: str, events: list[dict[str, Any]], dots: list[list[Any]],
                 notes: list[list[str]], areas: list[list[Any]]) -> None:
        self.status = status
        self.events = events
        self.dots = dots  # per passage, the centre of the gaze dot in each frame
        self.notes = notes  # per passage, the note shown in each frame, or ""
        self.areas = areas  # per passage, the word boxes

    def of_type(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]


def _read(
    demo: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    passages: list[list[object]],
) -> _Reading:
    """Run ``run_reading`` over one passage per list of frames.

    SPACE is pressed on the last frame of each passage, so each frame is read
    and shown once.
    """
    areas: list[list[Any]] = []
    dots: list[list[Any]] = []
    notes: list[list[str]] = []
    real_areas = demo.interest_areas

    def interest_areas(words: Any, layout: Any) -> list[Any]:
        areas.append(real_areas(words, layout))
        dots.append([])
        notes.append([])
        return areas[-1]

    real_circle = demo.cv2.circle

    def circle(canvas: Any, centre: Any, radius: int, *args: Any) -> Any:
        if radius == 9:  # the gaze dot
            dots[-1].append(centre)
        return real_circle(canvas, centre, radius, *args)

    real_text = demo.cv2.putText
    note = [""]

    def put_text(canvas: Any, text: str, origin: Any, *args: Any) -> Any:
        if origin == (40, 60):  # the note
            note[0] = text
        return real_text(canvas, text, origin, *args)

    keys = iter([key for frames in passages for key in [255] * (len(frames) - 1) + [32]])

    def wait_key(delay: int) -> int:
        # The demo waits for a key once per frame, after drawing it.
        notes[-1].append(note[0])
        note[0] = ""
        return next(keys)

    monkeypatch.setattr(demo, "interest_areas", interest_areas)
    monkeypatch.setattr(demo.cv2, "circle", circle)
    monkeypatch.setattr(demo.cv2, "putText", put_text)
    monkeypatch.setattr(demo.cv2, "imshow", lambda *args: None)
    monkeypatch.setattr(demo.cv2, "waitKey", wait_key)
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    status, _ = demo.run_reading(
        _Camera(demo.np),
        _Reader([f for frames in passages for f in frames], areas, (demo.WIDTH, demo.HEIGHT)),
        _Model(),
        [Passage(id=f"p{i + 1}", text=_TEXT) for i in range(len(passages))],
        log,
        clock=time.perf_counter(),
    )
    return _Reading(status, log.events(), dots, notes, areas)


def _centre(demo: ModuleType, area: Any) -> tuple[float, float]:
    """The point in window pixels that gaze at the centre of a word's box maps to."""
    width, height = demo.WIDTH, demo.HEIGHT
    nx = (area.x1 + area.x2) / 2 / (width - 1)
    ny = (area.y1 + area.y2) / 2 / (height - 1)
    return nx * (width - 1), ny * (height - 1)


def _at_word(demo: ModuleType, word: int, *, drift: float = 0.0) -> GazeSignals:
    """Signals whose gaze falls on the centre of a word of the passage, with the given drift."""
    area = demo.interest_areas(Passage(id="p1", text=_TEXT).words, demo.LAYOUT)[word]
    nx, ny = _centre(demo, area)
    return _gaze(nx / (demo.WIDTH - 1), ny / (demo.HEIGHT - 1), drift=drift)


def _logged(demo: ModuleType, area: Any) -> tuple[float, float]:
    x, y = _centre(demo, area)
    return round(x, 1), round(y, 1)


def _drawn(demo: ModuleType, area: Any) -> tuple[int, int]:
    x, y = _centre(demo, area)
    return int(x), int(y)


def test_gaze_rows_and_word_entries_take_each_frames_own_estimate(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reading = _read(demo, monkeypatch, tmp_path, [[0, 0, 5]])
    words = reading.areas[0]
    logged = [(e["x"], e["y"]) for e in reading.of_type("gaze")]
    assert logged == [_logged(demo, words[0]), _logged(demo, words[0]), _logged(demo, words[5])]
    assert [e["word"] for e in reading.of_type("word_enter")] == [0, 5]
    # The dot is smoothed, so it lags behind the reader's jump to word 5.
    assert reading.dots[0][2][0] < _drawn(demo, words[5])[0]


def test_the_highlighted_word_follows_the_smoothed_dot(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    boxes: list[tuple[Any, Any]] = []
    real_rectangle = demo.cv2.rectangle

    def rectangle(canvas: Any, corner: Any, opposite: Any, colour: Any, *args: Any) -> Any:
        if colour == (0, 215, 255):  # the highlight
            boxes.append((corner, opposite))
        return real_rectangle(canvas, corner, opposite, colour, *args)

    monkeypatch.setattr(demo.cv2, "rectangle", rectangle)
    reading = _read(demo, monkeypatch, tmp_path, [[0, 0, 5]])
    under_dot = next(area for area in reading.areas[0] if area.contains(*reading.dots[0][2]))
    assert len(boxes) == 3
    assert boxes[2] == ((under_dot.x1, under_dot.y1), (under_dot.x2, under_dot.y2))
    # The dot lags behind the reader's jump, so the box is not yet on word 5.
    assert under_dot.word.index != 5


def test_the_smoothing_starts_afresh_with_each_passage(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reading = _read(demo, monkeypatch, tmp_path, [[5, 5, 5], [0, 0]])
    assert reading.dots[1][0] == _drawn(demo, reading.areas[1][0])
    second_passage = [e for e in reading.of_type("word_enter") if e["passage"] == "p2"]
    assert [e["word"] for e in second_passage] == [0]


def test_every_frame_gives_a_gaze_row_with_the_reason_when_it_gives_no_estimate(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    implausible = GazeSignals(fx=5.0, fy=0.0, yaw=0.5, pitch=0.5, roll=0.0, openness=0.3)
    frames = [None, _gaze(0.5, 0.5, openness=0.05), implausible, _gaze(math.nan, 0.5), 0]
    reading = _read(demo, monkeypatch, tmp_path, [frames])
    rows = [(e["valid"], e.get("detail")) for e in reading.of_type("gaze")]
    assert rows == [
        (False, "no face"),
        (False, "blink"),
        (False, "implausible feature"),
        (False, "non-finite estimate"),
        (True, None),
    ]


def test_gaze_beyond_the_edge_of_the_window_is_invalid(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reading = _read(demo, monkeypatch, tmp_path, [[_gaze(1.3, 0.5)]])
    (row,) = reading.of_type("gaze")
    assert (row["x"], row["valid"]) == (demo.WIDTH - 1, False)
    assert reading.notes[0] == ["your gaze is off the window"]
    assert reading.of_type("word_enter") == []


@pytest.mark.parametrize("point", [(0.5, 1.3), (0.5, -0.2), (-0.1, 0.5)])
def test_gaze_beyond_the_other_edges_of_the_window_is_invalid(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, point: tuple[float, float]
) -> None:
    reading = _read(demo, monkeypatch, tmp_path, [[_gaze(*point)]])
    (row,) = reading.of_type("gaze")
    assert row["valid"] is False
    assert reading.notes[0] == ["your gaze is off the window"]
    assert reading.of_type("word_enter") == []


def test_gaze_is_invalid_once_the_head_turns_beyond_the_calibrated_range(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reading = _read(demo, monkeypatch, tmp_path, [[_at_word(demo, 1, drift=12.5)]])
    (row,) = reading.of_type("gaze")
    assert row["valid"] is False
    assert reading.of_type("word_enter") == []
    assert reading.notes[0] == ["you have moved; press C to recalibrate"]


def test_the_summary_gives_the_share_of_valid_gaze_rows(demo: ModuleType) -> None:
    events = [
        {"type": "gaze", "valid": True},
        {"type": "word_enter"},
        {"type": "gaze", "valid": False},
        {"type": "gaze", "valid": True},
        {"type": "word_enter"},
    ]
    assert demo._summary(events) == (
        "recorded 5 events (3 gaze rows, 2 trusted, 67%, 2 word entries)"
    )
    eighth = [{"type": "gaze", "valid": i == 0} for i in range(8)]
    assert demo._summary(eighth).endswith("(8 gaze rows, 1 trusted, 13%, 0 word entries)")
    # A session stopped during calibration has no gaze rows.
    none = [{"type": "session_end"}]
    assert demo._summary(none).endswith("(0 gaze rows, 0 trusted, 0%, 0 word entries)")


def test_each_further_calibration_pose_turns_the_head_the_other_way(demo: ModuleType) -> None:
    turns = [demo._pose_instructions(index, 4)[1] for index in range(1, 4)]
    assert turns == [
        "Turn your head a little to one side (about 10 to 15 degrees)",
        "Turn your head a little to the other side (about 10 to 15 degrees)",
        "Turn your head a little to one side (about 10 to 15 degrees)",
    ]


def test_the_calibration_instructions_fit_the_window(demo: ModuleType) -> None:
    for index in range(3):
        for line in demo._pose_instructions(index, 3):
            # _prompt draws each line from x = 60 at this scale and thickness.
            (width, _), _ = demo.cv2.getTextSize(line, demo.FONT, 0.85, 2)
            assert 60 + width <= demo.WIDTH, line


class _Capture:
    """Stands in for ``cv2.VideoCapture``, with a camera that changes size when asked.

    It gives 320 by 240 frames until a size is requested and 640 by 480 frames
    after that, whatever the size requested, as a camera gives the nearest size
    it supports.
    """

    def __init__(self, index: int) -> None:
        self._width, self._height = 320, 240

    def isOpened(self) -> bool:
        return True

    def set(self, prop: int, value: float) -> bool:
        self._width, self._height = 640, 480
        return True

    def get(self, prop: int) -> float:
        import cv2

        sizes = {cv2.CAP_PROP_FRAME_WIDTH: self._width, cv2.CAP_PROP_FRAME_HEIGHT: self._height}
        return float(sizes.get(prop, 0))

    def read(self) -> tuple[bool, Any]:
        import numpy as np

        return True, np.zeros((self._height, self._width, 3), np.uint8)

    def release(self) -> None:
        pass


class _Estimator:
    """Stands in for ``MediaPipeIrisEstimator``, finding the same open eyes in every frame."""

    def __init__(self, *, model_path: str) -> None:
        self.model_path = model_path

    def prepare(self) -> None:
        pass

    def signals(self, rgb: Any) -> GazeSignals:
        return _gaze(0.5, 0.5)


def _run_main(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *options: str
) -> list[dict[str, Any]]:
    """Run the demo's ``main`` with ``options`` and return the events in its log.

    The events are read from the log itself, since the CSV export may leave out
    fields such as ``started_utc``. With one sample per target and no settling
    time, each calibration target takes one frame. Every key press is SPACE, so
    the calibration is accepted and each passage is shown for one frame.
    """
    logs: list[EventLog] = []

    class _Log(EventLog):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            logs.append(self)

    monkeypatch.setattr(demo, "EventLog", _Log)
    monkeypatch.chdir(tmp_path)
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"stand-in")
    monkeypatch.setattr(
        sys, "argv", ["webcam_live_demo.py", "--model", str(model), "--poses", "1", *options]
    )
    monkeypatch.setattr(demo, "MediaPipeIrisEstimator", _Estimator)
    monkeypatch.setattr(demo, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(demo, "SAMPLES_PER_TARGET", 1)
    monkeypatch.setattr(demo.cv2, "VideoCapture", _Capture)
    for name in ("namedWindow", "resizeWindow", "imshow", "destroyAllWindows"):
        monkeypatch.setattr(demo.cv2, name, lambda *args: None)
    monkeypatch.setattr(demo.cv2, "waitKey", lambda delay: 32)
    demo.main()
    (log,) = logs
    return log.events()


def _one_passage(tmp_path: Path) -> tuple[str, str]:
    """The options that give the demo one passage, ``p1``, whose text is ``_TEXT``."""
    path = tmp_path / "one_passage.json"
    path.write_text(json.dumps([{"id": "p1", "text": _TEXT}]), encoding="utf-8")
    return "--stimuli", str(path)


def _shown(events: list[dict[str, Any]]) -> list[str]:
    """The ids of the passages shown, in order."""
    return [e["passage"] for e in events if e["type"] == "passage_onset"]


def test_each_calibration_records_the_cameras_resolution(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events = _run_main(demo, monkeypatch, tmp_path, *_one_passage(tmp_path))
    assert [e["type"] for e in events if e["type"] in ("calibration", "session_end")] == [
        "calibration",
        "session_end",
    ]
    (calibration,) = [e for e in events if e["type"] == "calibration"]
    assert calibration["camera"] == "640x480"


def test_the_session_start_records_the_software_and_materials(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    class _Clock(datetime):
        """A clock stopped at ``moment``, in a local time zone nine hours ahead of UTC."""

        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            if tz is not None:
                return moment.astimezone(tz)
            return moment.astimezone(timezone(timedelta(hours=9))).replace(tzinfo=None)

    monkeypatch.setattr(demo, "datetime", _Clock)
    events = _run_main(demo, monkeypatch, tmp_path, *_one_passage(tmp_path))
    (start,) = [e for e in events if e["type"] == "session_start"]
    assert start["software"] == {
        "readsync": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    assert start["started_utc"] == "2026-01-02T03:04:05Z"
    assert start["layout"] == asdict(demo.LAYOUT)
    assert start["trigger_codes"] == {}
    assert start["passages_sha256"] == {
        "p1": hashlib.sha256(_TEXT.encode("utf-8")).hexdigest()
    }


def test_the_demo_shows_a_list_of_the_frequency_set_in_the_order_of_the_seed(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events = _run_main(demo, monkeypatch, tmp_path, "--list", "1", "--seed", "3")
    chosen = load_bundled_set("controlled_freq_en").presentation_list(1, seed=3)
    planned = [item.passage.id for item in chosen]
    (start,) = [e for e in events if e["type"] == "session_start"]
    assert start["planned"] == planned
    assert _shown(events) == planned


def test_the_demo_shows_another_bundled_set_by_name(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events = _run_main(demo, monkeypatch, tmp_path, "--stimuli", "naturalistic_en", "--seed", "2")
    chosen = load_bundled_set("naturalistic_en").presentation_list(0, seed=2)
    assert _shown(events) == [item.passage.id for item in chosen]


def test_the_demo_shows_one_list_of_a_paired_file_given_by_path(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "paired.json"
    path.write_bytes((files("readsync") / "stimulus_sets" / "controlled_freq_en.json").read_bytes())
    events = _run_main(
        demo, monkeypatch, tmp_path, "--stimuli", str(path), "--list", "1", "--seed", "3"
    )
    chosen = load_stimulus_set(path).presentation_list(1, seed=3)
    assert _shown(events) == [item.passage.id for item in chosen]


def test_the_demo_refuses_a_file_with_faulty_annotation_before_it_opens_a_log(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "faulty.json"
    item = {"id": "p1", "text": "the cat sat on the mat", "target": {"word_index": 9}}
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    with pytest.raises(ValueError, match="outside the passage"):
        _run_main(demo, monkeypatch, tmp_path, "--stimuli", str(path))
    assert not (tmp_path / "data").exists()


def test_the_demo_names_the_bundled_sets_when_stimuli_is_neither_a_set_nor_a_file(
    demo: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A set's name with the .json suffix is the likeliest mistake.
    with pytest.raises(SystemExit) as stop:
        _run_main(demo, monkeypatch, tmp_path, "--stimuli", "controlled_freq_en.json")
    assert stop.value.code == 2
    assert (
        "--stimuli 'controlled_freq_en.json' is neither a bundled set (controlled_freq_en, "
        "controlled_length_en or naturalistic_en) nor a file"
    ) in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def test_without_options_the_demo_shows_list_0_in_a_new_order_and_records_it(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    orders: list[list[str]] = []
    for run in ("a", "b"):
        (tmp_path / run).mkdir()
        events = _run_main(demo, monkeypatch, tmp_path / run)
        (start,) = [e for e in events if e["type"] == "session_start"]
        # Without a seed, planned is the only record of the order shown.
        assert start["planned"] == _shown(events)
        orders.append(_shown(events))
    # List 0 holds the members that the browser demo shows: p01h, p02l, p03h and so on.
    chosen = load_bundled_set("controlled_freq_en").presentation_list(0)
    assert set(orders[0]) == set(orders[1]) == {item.passage.id for item in chosen}
    # Two shuffles of 15 passages agree once in 15! pairs of runs.
    assert orders[0] != orders[1]


def test_the_demos_help_shows_the_docstring_as_written(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["webcam_live_demo.py", "--help"])
    with pytest.raises(SystemExit):
        demo.main()
    assert demo.__doc__ in capsys.readouterr().out


def _main_with_a_refused_model(
    demo: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str
) -> tuple[Path, list[int]]:
    """Run the demo's ``main`` with an estimator whose ``prepare`` raises ``error``.

    Returns the model file and the index of each camera that was opened. The
    window calls are stand-ins and ESC is pressed at the first prompt, so a demo
    that carried on would stop there.
    """

    class _Refused(_Estimator):
        def prepare(self) -> None:
            raise RuntimeError(error)

    opened: list[int] = []

    def capture(index: int) -> _Capture:
        opened.append(index)
        return _Capture(index)

    monkeypatch.chdir(tmp_path)
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"stand-in")
    monkeypatch.setattr(sys, "argv", ["webcam_live_demo.py", "--model", str(model)])
    monkeypatch.setattr(demo, "MediaPipeIrisEstimator", _Refused)
    monkeypatch.setattr(demo.cv2, "VideoCapture", capture)
    for name in ("namedWindow", "resizeWindow", "imshow", "destroyAllWindows"):
        monkeypatch.setattr(demo.cv2, name, lambda *args: None)
    monkeypatch.setattr(demo.cv2, "waitKey", lambda delay: 27)
    demo.main()
    return model, opened


def test_a_refused_model_stops_the_demo_before_the_camera_opens(
    demo: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error = "the model has SHA-256 abc, but def was expected"
    model, opened = _main_with_a_refused_model(demo, monkeypatch, tmp_path, error)
    out = capsys.readouterr().out
    assert opened == []
    assert not (tmp_path / "data").exists()
    assert error in out
    # The demo has no option for another digest, so it says how to fetch the
    # pinned model.
    assert "This demo loads only the pinned model" in out
    assert f"curl -L -o {model} {demo.FACE_LANDMARKER_URL}" in out


def test_the_demo_offers_the_pinned_model_only_when_the_file_differs_from_it(
    demo: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(demo, "FACE_LANDMARKER_SHA256", hashlib.sha256(b"stand-in").hexdigest())
    error = "mediapipe is not installed"
    _, opened = _main_with_a_refused_model(demo, monkeypatch, tmp_path, error)
    out = capsys.readouterr().out
    assert opened == []
    assert error in out
    assert "pinned model" not in out
