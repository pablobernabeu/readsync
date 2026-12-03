"""Tests of examples/analyse_pymovements.py on recordings made by readsync's own session.

The recipe needs pymovements 0.28 or later, so these tests are skipped without it. A whole
session runs with readsync's EyeLink backend, its marker sink and the headless presenter, and a
stand-in for pylink plays the Host PC. The stand-in writes the data file as edf2asc converts
it, with every message that readsync sends, at the point in the trial where readsync sends it,
and with the eye movements of a plan while it records. As a real EyeLink does, it also reports
the gaze resting on the drift-check target as a fixation from just after START, and closes the
fixation in progress when recording stops. A change to readsync's messages therefore changes the
file that these tests read. The measures are checked against values worked out from the plan
without pymovements.
"""

from __future__ import annotations

import csv
import functools
import importlib.util
import math
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from readsync import (
    EventLog,
    EyeLinkMarkerSink,
    EyeLinkTracker,
    FixedWidthLayout,
    HeadlessPresenter,
    InterestArea,
    Passage,
    Question,
    ReadingSession,
    SessionAborted,
    StimulusItem,
    interest_areas,
    interest_areas_to_csv,
    locate,
    new_data_key,
)

pytest.importorskip("pymovements", minversion="0.28")

_RECIPE = Path(__file__).resolve().parent.parent / "examples" / "analyse_pymovements.py"

# The drift-check target, at the centre of the 1920 x 1080 screen, lies on "nurse" in DOCTOR's
# second line and below RAIN's only line.
LAYOUT = FixedWidthLayout(char_width=16, line_height=40, max_chars_per_line=40, x0=600, y0=480)
# Ids that read as numbers, which the recipe must keep as text. RAIN's id sorts before DOCTOR's,
# so in the recipe's sorted table the last word of RAIN's single line comes just before DOCTOR's
# first word, which lies on a line with the same number. spaces="split" must not join their
# boxes.
DOCTOR = Passage(
    id="01",
    text="The doctor examined the patient carefully before the nurse arrived with the new chart.",
)
RAIN = Passage(id="00", text="Rain fell on the quiet town all night.")
ITEMS = [
    StimulusItem(
        passage=DOCTOR,
        condition="high",
        target_index=2,
        properties={"pair": "f1"},
        questions=[Question(id="q1", text="Did the nurse arrive?", answer=True)],
    ),
    StimulusItem(
        passage=RAIN,
        questions=[Question(id="q2", text="Did it rain?", answer=True)],
        question_position="before",
    ),
    # The same passage again, which the session stops part of the way through.
    StimulusItem(passage=DOCTOR),
]
# The first two items take 4 s of virtual time with their prompt and questions, and each
# passage lasts 0.5 s, so the session stops during the third passage.
_ABORT_AFTER_S = 4.2
_STOPPED_TRIAL = 3

# Each trial's eye movements, in the order made. A fixation is given by the word whose box
# places it, its distance in letters from the box's left edge and its length in samples as
# EFIX gives it. A distance past the end of the word places the fixation on the space after
# it or beyond the end of the line. A word of None is a blink. A trial's last fixation is still
# in progress when recording stops, so its EFIX is longer.
PLANS: dict[int, list[tuple[int | None, float, int]]] = {
    1: [
        (0, 1.5, 201),
        (1, 2.5, 222),
        (1, 4.5, 143),  # a refixation
        (2, 8.25, 187),  # the left half of the space after "examined"
        (3, 1.5, 234),
        (4, 3.5, 256),
        (2, 3.5, 178),  # a regression to a word that the first pass skipped
        (4, 5.5, 165),
        (4, 7.25, 152),  # 4 pixels beyond the end of the first line
        (None, 0.0, 95),
        (5, 1.5, 245),  # the return sweep
        (6, 2.5, 211),
        (8, 2.5, 198),  # "the" before it is never fixated
        (9, 3.5, 219),
        (9, 7.75, 176),  # the right half of the space after "arrived"
        (10, 1.5, 207),
        (11, -0.25, 190),  # a return sweep that lands 4 pixels short of the line
        (11, 0.5, 157),
        (13, 2.5, 260),  # "new" before it is never fixated
        (8, 1.5, 172),  # a regression to the line above
        (13, 4.5, 181),
    ],
    2: [
        (0, 1.5, 205),
        (1, 2.5, 231),
        (4, 2.5, 248),
        (3, 1.5, 167),  # a word first fixated after a word to its right
        (5, 1.5, 226),
        (7, 3.5, 263),
        (1, 4.4375, 189),  # 1 pixel left of the middle of the space after "fell"
        (5, 4.5, 203),  # the middle of the space after "town"
    ],
    # The session stops after these fixations.
    3: [(0, 2.5, 214), (1, 1.5, 239), (2, 4.5, 228)],
}

# The left eye's gaze lies this many pixels left of the right eye's, which is the gaze that the
# plan places.
_EYE_OFFSET = {"L": -10.0, "R": 0.0}
_EYE_NAMES = {"L": "LEFT", "R": "RIGHT"}
_PUPIL = {"L": 980, "R": 1010}
# The gaze of the drift check, at the centre of the 1920 x 1080 screen.
_CENTRE = (960.0, 540.0)
_SACCADE_MS = 20
# The first fixation of a recording starts this long after START, as in the 1000 Hz recordings of
# pymovements' toy dataset.
_FIRST_SFIX_MS = 7
# readsync's EyeLink backend stops recording this long after a passage ends or the session stops.
_STOP_DELAY_MS = 100


def _areas(trial: int) -> list[InterestArea]:
    return interest_areas(ITEMS[trial - 1].passage.words, LAYOUT)


def _positions(trial: int) -> list[tuple[tuple[float, float] | None, int]]:
    """The trial's plan as the right eye's screen positions, ``None`` for a blink, each with
    its length in samples."""
    areas = _areas(trial)
    positions: list[tuple[tuple[float, float] | None, int]] = []
    for word, letters, samples in PLANS[trial]:
        if word is None:
            positions.append((None, samples))
        else:
            area = areas[word]
            x = area.x1 + letters * LAYOUT.char_width
            positions.append(((x, (area.y1 + area.y2) / 2), samples))
    return positions


class _HostPC:
    """Stands in for pylink's link to the Host PC and keeps the data file as edf2asc writes it.

    readsync's EyeLink backend calls it as it would call pylink's ``EyeLink``. The Host PC's
    clock counts milliseconds, a message takes one, and while recording the Host PC writes a
    sample every millisecond. A recording opens with a fixation on the drift-check target, and
    the first request for a sample plays the trial's plan. Each fixation lasts until the eyes
    next move or recording stops. Fetching the data file writes its ASC conversion beside the
    local copy.
    """

    def __init__(self, eyes: str) -> None:
        self.eyes = eyes
        self.clock = 1000
        self.preamble: list[str] = []
        self.lines: list[str] = []
        self.recording = False
        self.recordings = 0
        self.played = False
        self.gaze: tuple[float, float] | None = _CENTRE
        # The onset of the fixation in progress.
        self.fixation: int | None = None
        self.calibration_message = ""

    def wait(self, ms: int) -> None:
        if not self.recording:
            self.clock += ms
            return
        for _ in range(ms):
            self._sample(self.gaze)
            self.clock += 1

    def _sample(self, gaze: tuple[float, float] | None) -> None:
        fields = [str(self.clock)]
        for eye in self.eyes:
            if gaze is None:
                fields += ["   .", "   .", "    0.0"]
            else:
                x, y = gaze[0] + _EYE_OFFSET[eye], gaze[1]
                fields += [f"{x:7.1f}", f"{y:7.1f}", f"{_PUPIL[eye]:7.1f}"]
        fields.append("....." if len(self.eyes) == 2 else "...")
        self.lines.append("\t".join(fields))

    def _fixate(self) -> None:
        self.fixation = self.clock
        self.lines += [f"SFIX {eye}   {self.clock}" for eye in self.eyes]

    def _end_fixation(self, last: int) -> None:
        """End the fixation in progress, if any, with its last sample at ``last``."""
        if self.fixation is None:
            return
        assert self.gaze is not None
        x, y = self.gaze
        for eye in self.eyes:
            self.lines.append(
                f"EFIX {eye}   {self.fixation}\t{last}\t{last - self.fixation + 1}\t"
                f"{x + _EYE_OFFSET[eye]:7.1f}\t{y:7.1f}\t{_PUPIL[eye]:7d}"
            )
        self.fixation = None

    def _play(self, trial: int) -> None:
        for position, samples in _positions(trial):
            self._end_fixation(self.clock - 1)
            if position is None:
                onset = self.clock
                before, self.gaze = self.gaze, None
                self.lines += [f"SBLINK {eye} {onset}" for eye in self.eyes]
                self.wait(samples)
                self.lines += [
                    f"EBLINK {eye} {onset}\t{self.clock - 1}\t{samples}" for eye in self.eyes
                ]
                self.gaze = before
                continue
            self._saccade(*position)
            self._fixate()
            self.wait(samples)

    def _saccade(self, x: float, y: float) -> None:
        assert self.gaze is not None
        start_x, start_y = self.gaze
        onset = self.clock
        self.lines += [f"SSACC {eye}  {onset}" for eye in self.eyes]
        for step in range(1, _SACCADE_MS + 1):
            share = step / _SACCADE_MS
            self._sample((start_x + (x - start_x) * share, start_y + (y - start_y) * share))
            self.clock += 1
        self.gaze = (x, y)
        for eye in self.eyes:
            shift = _EYE_OFFSET[eye]
            self.lines.append(
                f"ESACC {eye}  {onset}\t{self.clock - 1}\t{_SACCADE_MS}\t"
                f"{start_x + shift:7.1f}\t{start_y:7.1f}\t{x + shift:7.1f}\t{y:7.1f}\t"
                "   2.10\t    310"
            )

    # pylink's EyeLink methods that the backend calls, in the order of a session.

    def setOfflineMode(self) -> None:
        return None

    def openDataFile(self, name: str) -> int:
        return 0

    def sendCommand(self, command: str) -> int:
        if command.startswith("add_file_preamble_text "):
            self.preamble.append(command.split(" ", 1)[1].strip("'"))
        return 0

    def getTrackerVersionString(self) -> str:
        return "EYELINK CL 6.14"

    def sendMessage(self, text: str) -> None:
        self.lines.append(f"MSG\t{self.clock} {text}")
        self.wait(1)

    def doTrackerSetup(self) -> None:
        self.wait(30000)
        for eye in self.eyes:
            name = _EYE_NAMES[eye]
            self.lines += [
                f"MSG\t{self.clock} !CAL ",
                f">>>>>>> CALIBRATION (HV9,P-CR) FOR {name}: <<<<<<<<<",
                f"MSG\t{self.clock} !CAL CALIBRATION HV9 {eye} {name}    GOOD ",
            ]
        self.wait(15000)
        for eye in self.eyes:
            self.calibration_message = (
                f"!CAL VALIDATION HV9 {eye} {_EYE_NAMES[eye]}  GOOD ERROR 0.31 avg. 0.62 max  "
                "OFFSET 0.12 deg. 2.1,-3.4 pix."
            )
            self.lines.append(f"MSG\t{self.clock} {self.calibration_message}")

    def getCalibrationMessage(self) -> str:
        return self.calibration_message

    def isConnected(self) -> int:
        return 1

    def breakPressed(self) -> int:
        return 0

    def doDriftCorrect(self, x: int, y: int, draw: int, allow_setup: int) -> int:
        self.wait(800)
        self.gaze = (float(x), float(y))
        for eye in self.eyes:
            self.calibration_message = (
                f"DRIFTCORRECT {eye} {_EYE_NAMES[eye]} at {x},{y}  OFFSET 0.21 deg.  6.1,4.0 pix."
            )
            self.lines.append(f"MSG\t{self.clock} {self.calibration_message}")
        return 0

    def startRecording(self, samples: int, events: int, link_samples: int, link_events: int) -> int:
        self.recordings += 1
        eyes = "\t".join(_EYE_NAMES[eye] for eye in self.eyes)
        t = self.clock
        start = t + 1
        self.lines += [
            f"MSG\t{t} RECCFG CR 1000 2 1 {self.eyes}",
            f"MSG\t{t} ELCLCFG BTABLER",
            f"MSG\t{t} GAZE_COORDS 0.00 0.00 1919.00 1079.00",
            f"START\t{start} \t{eyes}\tSAMPLES\tEVENTS",
            "PRESCALER\t1",
            "VPRESCALER\t1",
            "PUPIL\tAREA",
            f"EVENTS\tGAZE\t{eyes}\tRATE\t1000.00\tTRACKING\tCR\tFILTER\t2",
            f"SAMPLES\tGAZE\t{eyes}\tRATE\t1000.00\tTRACKING\tCR\tFILTER\t2",
        ]
        self.clock = start
        self.recording = True
        self.played = False
        self.sendMessage(f"!MODE RECORD CR 1000 2 1 {self.eyes}")
        # The eyes rest on the drift-check target, which the EyeLink reports as a fixation once
        # it has a few samples.
        self.wait(start + _FIRST_SFIX_MS - self.clock)
        self._fixate()
        return 0

    def eyeAvailable(self) -> int:
        # pylink's LEFT_EYE, RIGHT_EYE and BINOCULAR.
        return {"L": 0, "R": 1, "LR": 2}[self.eyes]

    def getNewestSample(self) -> None:
        if self.recording and not self.played:
            self.played = True
            self._play(self.recordings)
        return None

    def stopRecording(self) -> None:
        # As in real data files, the fixation in progress ends one sample before the last.
        self._end_fixation(self.clock - 2)
        self.lines.append(f"END\t{self.clock} \tSAMPLES\tEVENTS\tRES\t  38.54\t  31.76")
        self.recording = False

    def closeDataFile(self) -> int:
        return 0

    def receiveDataFile(self, src: str, dest: str) -> int:
        header = [
            f"** CONVERTED FROM C:\\data\\{src} using edfapi 4.2.1 Win32  EyeLink Dataviewer "
            "Sub Component Apr 01 2021",
            "** DATE: Thu Dec  3 10:15:02 2026",
            "** TYPE: EDF_FILE BINARY EVENT SAMPLE TAGGED",
            "** VERSION: EYELINK II 1",
            "** SOURCE: EYELINK CL",
            "** EYELINK II CL v6.14 Mar 10 2022 (EyeLink 1000 Plus)",
            "** CAMERA: EyeLink USBCAM Version 1.01",
            *(f"** {line}" for line in self.preamble),
            "**",
            "",
        ]
        text = "\n".join(header + self.lines) + "\n"
        Path(dest).with_suffix(".asc").write_text(text, encoding="utf-8")
        return len(text)

    def close(self) -> int:
        return 0


class _Pylink:
    """Stands in for the pylink module and hands the backend the Host PC's link."""

    MISSING_DATA = -32768
    ESC_KEY = 27

    def __init__(self, host: _HostPC) -> None:
        self.host = host

    def EyeLink(self, address: str | None) -> _HostPC:
        return self.host

    def openGraphics(self, size: tuple[int, int]) -> None:
        return None

    def closeGraphics(self) -> None:
        return None

    def beginRealTimeMode(self, ms: int) -> None:
        self.host.wait(ms)

    def endRealTimeMode(self) -> None:
        return None

    def pumpDelay(self, ms: int) -> None:
        self.host.wait(ms)

    def msecDelay(self, ms: int) -> None:
        self.host.wait(ms)


def _record(folder: Path, eyes: str) -> tuple[Path, EventLog]:
    """Run the session, which stops during its third trial, and return its ASC file and log."""
    log = EventLog(folder / "s01.log", key=new_data_key())
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(folder / "s01.edf"))
    session = ReadingSession(
        participant="p01",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.5, abort_after_s=_ABORT_AFTER_S),
        log=log,
        marker_sink=EyeLinkMarkerSink(tracker),
        layout=LAYOUT,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, "pylink", _Pylink(_HostPC(eyes)))
        with pytest.raises(SessionAborted):
            session.run_items(ITEMS)
    return folder / "s01.asc", log


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The ASC files of sessions that record the right eye, the left eye and both eyes, and
    their interest-area CSV."""
    monocular, log = _record(tmp_path_factory.mktemp("monocular"), "R")
    left, _ = _record(tmp_path_factory.mktemp("monocular_left"), "L")
    binocular, _ = _record(tmp_path_factory.mktemp("binocular"), "LR")
    table = interest_areas_to_csv(ITEMS, monocular.parent / "interest_areas.csv", log=log)
    return {"monocular": monocular, "monocular_left": left, "binocular": binocular, "csv": table}


@pytest.fixture(scope="module")
def recipe() -> ModuleType:
    spec = importlib.util.spec_from_file_location("analyse_pymovements", _RECIPE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


Rows = dict[tuple[int, int], dict[str, object]]


@pytest.fixture(scope="module")
def measures(recipe: ModuleType, files: dict[str, Path]) -> Callable[..., Rows]:
    """The recipe's measures for a recording, keyed by trial and word index."""

    @functools.cache
    def run(recording: str, eye: str | None = None, spaces: str = "none") -> Rows:
        table = recipe.reading_measures(files[recording], files["csv"], eye, spaces)
        return {(row["trial"], row["word_index"]): row for row in table.iter_rows(named=True)}

    return run


def _split_locate(areas: list[InterestArea], x: float, y: float) -> InterestArea | None:
    """The area whose box, with each edge beside a space on its line moved to the middle of
    the space, contains ``(x, y)``."""
    for i, area in enumerate(areas):
        left, right = float(area.x1), float(area.x2)
        if i > 0 and areas[i - 1].y1 == area.y1:
            left = (areas[i - 1].x2 + area.x1) / 2
        if i + 1 < len(areas) and areas[i + 1].y1 == area.y1:
            right = (area.x2 + areas[i + 1].x1) / 2
        if left <= x < right and area.y1 <= y < area.y2:
            return area
    return None


def _expected(trial: int, shift: float, spaces: str) -> dict[int, dict[str, object]]:
    """pymovements' measures for each word of a trial, worked out from the plan without pymovements.

    ``shift`` moves the planned gaze sideways, as the left eye's is. With ``spaces="none"``,
    each fixation is placed with readsync's own ``locate``, as the session placed gaze. A
    fixation's duration is offset minus onset, one sample less than its EFIX length. The
    fixation on the drift-check target is not in the plan, as it must not be in the measures.
    """
    areas = _areas(trial)
    plan = _positions(trial)
    # (word, duration, letter) of each fixation on a word, in the order made.
    sequence: list[tuple[int, int, int | None]] = []
    for i, (position, samples) in enumerate(plan):
        if position is None:
            continue
        duration = samples - 1
        if i == len(plan) - 1:
            # The last fixation is still in progress when the passage is cleared. The Host PC
            # receives passage_offset straight after the plan, and the recipe ends the fixation
            # there, so its duration is its number of samples. The trial that stopped has no
            # passage_offset, so its last fixation runs on until recording stops, 100 ms later,
            # and ends one sample before the last.
            duration = samples + _STOP_DELAY_MS - 2 if trial == _STOPPED_TRIAL else samples
        x, y = position[0] + shift, position[1]
        area = locate(areas, x, y) if spaces == "none" else _split_locate(areas, x, y)
        if area is None:
            continue
        letter = math.floor((x - area.x1) / LAYOUT.char_width)
        on_letter = 0 <= letter < len(area.word.text)
        sequence.append((area.word.index, duration, letter if on_letter else None))

    expected: dict[int, dict[str, object]] = {}
    for area in areas:
        word = area.word.index
        visits = [i for i, (fixated, _, _) in enumerate(sequence) if fixated == word]
        first_pass: list[int] = []
        go_past = 0
        # The first pass is the first run of fixations on the word, provided that no word to its
        # right was fixated before it. Go-past time runs from there to the first fixation on a
        # word to its right.
        if visits and all(fixated < word for fixated, _, _ in sequence[: visits[0]]):
            for fixated, duration, _ in sequence[visits[0] :]:
                if fixated != word:
                    break
                first_pass.append(duration)
            for fixated, duration, _ in sequence[visits[0] :]:
                if fixated > word:
                    break
                go_past += duration
        if not visits:
            landing: int | None = 0
        else:
            letter = sequence[visits[0]][2]
            landing = None if letter is None else letter + 1
        expected[word] = {
            "FFD": first_pass[0] if first_pass else 0,
            "FPRT": sum(first_pass),
            "FPFC": len(first_pass),
            "RPD_inc": go_past,
            "TFT": sum(sequence[i][1] for i in visits),
            "TFC": len(visits),
            "skipped": int(not visits),
            "FPF": int(bool(first_pass)),
            "LP": landing,
        }
    return expected


@pytest.mark.parametrize("spaces", ["none", "split"])
@pytest.mark.parametrize(
    ("recording", "eye", "shift"),
    [
        ("monocular", None, 0.0),
        ("monocular", "right", 0.0),
        ("monocular_left", None, _EYE_OFFSET["L"]),
        ("binocular", "right", 0.0),
        ("binocular", "left", _EYE_OFFSET["L"]),
    ],
)
def test_measures_are_those_worked_out_from_the_plan(
    measures: Callable[..., Rows], recording: str, eye: str | None, shift: float, spaces: str
) -> None:
    rows = measures(recording, eye, spaces)
    expected = {
        (trial, word): values
        for trial in PLANS
        for word, values in _expected(trial, shift, spaces).items()
    }
    assert sorted(rows) == sorted(expected)
    for key, values in expected.items():
        assert {name: rows[key][name] for name in values} == values, key


def test_each_trial_is_labelled_with_its_passage_and_result(
    measures: Callable[..., Rows],
) -> None:
    rows = measures("monocular")
    trials = sorted({(row["trial"], row["passage"], row["trial_result"]) for row in rows.values()})
    # A passage read twice is two trials, and the stopped trial's result is -1.
    assert trials == [(1, "01", 0), (2, "00", 0), (3, "01", -1)]
    assert list(rows[1, 0])[:5] == ["trial", "passage", "trial_result", "word_index", "word"]
    assert (rows[1, 13]["word"], rows[2, 0]["word"]) == ("chart.", "Rain")


def test_words_after_the_session_stopped_count_as_never_fixated(
    measures: Callable[..., Rows],
) -> None:
    rows = measures("monocular")
    assert [rows[3, word]["skipped"] for word in range(len(DOCTOR.words))] == [0] * 3 + [1] * 11
    assert [rows[3, word]["FFD"] for word in range(2)] == [213, 238]


def test_the_fixation_in_progress_when_the_session_stopped_runs_on_until_recording_stops(
    measures: Callable[..., Rows],
) -> None:
    # The data file does not record when the session stopped, so the fixation in progress then,
    # which had lasted 228 samples, runs on until recording stops 100 ms later, and ends one
    # sample before the last.
    assert measures("monocular")[3, 2]["FFD"] == 228 + _STOP_DELAY_MS - 2


def test_durations_are_one_sample_shorter_than_in_efix(measures: Callable[..., Rows]) -> None:
    rows = measures("monocular")
    # EFIX gives 201 samples for the first fixation and 222 and 143 for the next two.
    assert (rows[1, 0]["FFD"], rows[1, 1]["FPRT"]) == (200, 363)


def test_a_word_first_fixated_after_a_word_to_its_right_has_no_first_pass(
    measures: Callable[..., Rows],
) -> None:
    row = measures("monocular")[2, 3]
    assert (row["FFD"], row["FPRT"], row["FPF"], row["skipped"], row["TFT"]) == (0, 0, 0, 0, 166)


def test_a_fixation_on_a_space_counts_for_no_word_by_default(
    measures: Callable[..., Rows],
) -> None:
    rows = measures("monocular")
    # "examined" is fixated once, after the regression, and "with" once, on its second letter.
    assert (rows[1, 2]["TFC"], rows[1, 2]["FFD"], rows[1, 2]["LP"]) == (1, 0, 4)
    assert (rows[1, 10]["TFC"], rows[1, 10]["FFD"], rows[1, 10]["LP"]) == (1, 206, 2)


def test_split_spaces_give_a_fixation_on_a_space_to_the_nearer_word(
    measures: Callable[..., Rows],
) -> None:
    rows = measures("monocular", spaces="split")
    # The fixation on the left half of the space after "examined" is its first pass, and the
    # one on the right half of the space before "with" starts that word's. Neither lies on a
    # letter, so neither word has a landing position.
    assert (rows[1, 2]["TFC"], rows[1, 2]["FFD"], rows[1, 2]["LP"]) == (2, 186, None)
    assert (rows[1, 10]["FPFC"], rows[1, 10]["FFD"], rows[1, 10]["LP"]) == (2, 175, None)
    # The first and last words of a line keep their outer edges, so a fixation just beyond
    # either end of a line still counts for no word.
    assert (rows[1, 4]["TFC"], rows[1, 11]["TFC"]) == (2, 1)
    # Consecutive boxes meet in the middle of the space, and the middle belongs to the right-hand
    # word: a fixation 1 pixel left of it counts for "fell", and one on it for "all".
    assert (rows[2, 1]["TFC"], rows[2, 6]["TFC"]) == (2, 1)


def test_each_eye_of_a_binocular_recording_has_its_own_measures(
    measures: Callable[..., Rows],
) -> None:
    left, right = measures("binocular", "left"), measures("binocular", "right")
    assert right == measures("monocular")
    # The left eye's gaze lies 10 pixels to the left, a letter earlier in most words.
    assert [left[1, word]["LP"] for word in range(3)] == [1, 2, 8]
    assert [right[1, word]["LP"] for word in range(3)] == [2, 3, 4]


def test_each_eye_keeps_its_fixations_when_the_eyes_start_and_end_them_at_different_times(
    recipe: ModuleType, files: dict[str, Path], measures: Callable[..., Rows], tmp_path: Path
) -> None:
    edited: list[str] = []
    # In real recordings, the eyes start and end a fixation a few milliseconds apart. Here each
    # of the left eye's starts 3 ms later and ends 2 ms earlier than the right eye's, so
    # pymovements lists the fixations out of the order of their onsets.
    for line in files["binocular"].read_text(encoding="utf-8").splitlines(keepends=True):
        fields = line.split()
        if line.startswith("SFIX L"):
            line = f"SFIX L   {int(fields[2]) + 3}\n"
        elif line.startswith("EFIX L"):
            times = [int(fields[2]) + 3, int(fields[3]) - 2, int(fields[4]) - 5]
            line = "EFIX L   " + "\t".join([*map(str, times), *fields[5:]]) + "\n"
        edited.append(line)
    nested = tmp_path / "nested.asc"
    nested.write_text("".join(edited), encoding="utf-8")
    table = recipe.reading_measures(nested, files["csv"], "left")
    counts = ["TFC", "FPFC", "skipped", "FPF", "LP"]
    rows = {(row["trial"], row["word_index"]): row for row in table.iter_rows(named=True)}
    assert {key: [row[name] for name in counts] for key, row in rows.items()} == {
        key: [row[name] for name in counts] for key, row in measures("binocular", "left").items()
    }


def test_the_fixation_on_the_drift_check_target_is_left_out(
    files: dict[str, Path], measures: Callable[..., Rows]
) -> None:
    lines = files["monocular"].read_text(encoding="utf-8").splitlines()
    shown = next(int(line.split()[1]) for line in lines if " passage_onset " in line)
    onset, offset, _, x, y = next(line.split() for line in lines if line.startswith("EFIX"))[2:7]
    # The data file's first fixation lies on the target from before the first passage appears,
    # and the target lies on "nurse".
    assert int(onset) < shown <= int(offset)
    assert (float(x), float(y)) == _CENTRE
    target = locate(_areas(1), *_CENTRE)
    assert target is not None and target.word.text == "nurse"
    rows = measures("monocular")
    # Counted as the trial's first fixation, it would take the first pass from every word
    # before "nurse".
    assert [rows[1, word]["FPF"] for word in range(9)] == [1, 1, 0, 1, 1, 1, 1, 0, 1]
    assert rows[1, 8]["TFC"] == 2


def test_only_fixations_that_start_while_the_passage_is_shown_count(
    recipe: ModuleType, files: dict[str, Path], measures: Callable[..., Rows], tmp_path: Path
) -> None:
    lines = files["monocular"].read_text(encoding="utf-8").splitlines(keepends=True)
    opening = next(i for i, line in enumerate(lines) if line.endswith(" TRIALID 00\n"))
    onsets = [int(line.split()[-1]) for line in lines[opening:] if line.startswith("SFIX")]
    cleared = next(i for i in range(opening, len(lines)) if " passage_offset " in lines[i])
    # The trial's first fixation is the one on the drift-check target, so its fifth is the fourth
    # planned one, on "the". The passage is now cleared 100 ms into it.
    lines[cleared] = f"MSG\t{onsets[4] + 100} passage_offset passage=00\n"
    edited = tmp_path / "edited.asc"
    edited.write_text("".join(lines), encoding="utf-8")
    table = recipe.reading_measures(edited, files["csv"])
    rows = {(row["trial"], row["word_index"]): row for row in table.iter_rows(named=True)}
    # The fixation on "the" is cut short, and those that start after it, on "town" and "night.",
    # are left out.
    assert rows[2, 3]["TFT"] == 100
    assert [rows[2, word]["TFC"] for word in range(len(RAIN.words))] == [1, 1, 0, 1, 1, 0, 0, 0]
    assert all(rows[key] == measures("monocular")[key] for key in rows if key[0] != 2)


# pymovements warns that the trial has no fixations and that its words count as never fixated.
@pytest.mark.filterwarnings("ignore:aois dict contains trial keys without any matching fixations")
def test_a_trial_stopped_before_its_passage_appeared_has_no_fixations(
    recipe: ModuleType, files: dict[str, Path], measures: Callable[..., Rows], tmp_path: Path
) -> None:
    lines = files["monocular"].read_text(encoding="utf-8").splitlines(keepends=True)
    # A session that stops at a passage's first frame leaves a trial without passage_onset.
    last = max(i for i, line in enumerate(lines) if " passage_onset " in line)
    edited = tmp_path / "edited.asc"
    edited.write_text("".join(lines[:last] + lines[last + 1 :]), encoding="utf-8")
    table = recipe.reading_measures(edited, files["csv"])
    rows = {(row["trial"], row["word_index"]): row for row in table.iter_rows(named=True)}
    assert [rows[3, word]["TFC"] for word in range(len(DOCTOR.words))] == [0] * len(DOCTOR.words)
    assert all(rows[key] == measures("monocular")[key] for key in rows if key[0] != 3)


@pytest.mark.parametrize(
    ("recording", "eye", "spaces", "error"),
    [
        ("binocular", None, "none", "both eyes, so choose the left or the right one"),
        ("monocular", "left", "none", "holds only the right eye's fixations"),
        ("monocular", "both", "none", "eye must be 'left', 'right' or None"),
        ("monocular", None, "pad", "spaces must be 'none' or 'split'"),
    ],
    ids=["binocular without an eye", "eye not recorded", "unknown eye", "unknown spaces"],
)
def test_recipe_refuses_an_eye_or_spaces_that_it_cannot_use(
    recipe: ModuleType,
    files: dict[str, Path],
    recording: str,
    eye: str | None,
    spaces: str,
    error: str,
) -> None:
    with pytest.raises(ValueError, match=re.escape(error)):
        recipe.reading_measures(files[recording], files["csv"], eye, spaces)


@pytest.mark.parametrize(
    ("dropped", "error"),
    [
        ("TRIAL_RESULT 0", "is not closed by a TRIAL_RESULT before the next TRIALID"),
        ("TRIALID 01", "closes no trial"),
        ("TRIALID 01|TRIAL_RESULT", "was cut off inside it, before any trial was complete"),
        ("TRIALID|TRIAL_RESULT", "holds no TRIALID message, so it has no trials"),
        ("passage_onset", "only through EyeLinkMarkerSink"),
        ("^[SE]FIX", "holds no fixation made while a passage was shown"),
        # edf2asc's -e option keeps the events and messages without the samples.
        (r"^\d", "have no samples of that eye to place them"),
    ],
    ids=[
        "trial not closed",
        "result without a trial",
        "no complete trial",
        "no trials",
        "no passage markers",
        "no fixations",
        "no samples",
    ],
)
def test_recipe_refuses_a_recording_that_it_cannot_measure(
    recipe: ModuleType, files: dict[str, Path], tmp_path: Path, dropped: str, error: str
) -> None:
    lines = files["monocular"].read_text(encoding="utf-8").splitlines(keepends=True)
    edited = tmp_path / "edited.asc"
    edited.write_text("".join(line for line in lines if not re.search(dropped, line)), "utf-8")
    with pytest.raises(ValueError, match=re.escape(error)):
        recipe.reading_measures(edited, files["csv"])


def test_a_recording_cut_off_inside_its_last_trial_keeps_the_trials_before_it(
    recipe: ModuleType, files: dict[str, Path], measures: Callable[..., Rows], tmp_path: Path
) -> None:
    lines = files["monocular"].read_text(encoding="utf-8").splitlines(keepends=True)
    # A crash during the last trial leaves no trial variables or TRIAL_RESULT after its END.
    end = max(i for i, line in enumerate(lines) if line.startswith("END"))
    cut = tmp_path / "cut.asc"
    cut.write_text("".join(lines[: end + 1]), encoding="utf-8")
    with pytest.warns(UserWarning, match="was cut off inside it, and that trial is left out"):
        table = recipe.reading_measures(cut, files["csv"])
    rows = {(row["trial"], row["word_index"]): row for row in table.iter_rows(named=True)}
    assert rows == {key: row for key, row in measures("monocular").items() if key[0] != 3}


def test_recipe_refuses_an_eye_that_a_trial_did_not_record(
    recipe: ModuleType, files: dict[str, Path], tmp_path: Path
) -> None:
    lines = files["binocular"].read_text(encoding="utf-8").splitlines(keepends=True)
    third = max(i for i, line in enumerate(lines) if " TRIALID " in line)
    # Only the right eye's fixations remain in trial 3, as when the left eye is lost or the eyes
    # recorded change at its drift check.
    kept = lines[:third] + [line for line in lines[third:] if not re.match("[SE]FIX L", line)]
    edited = tmp_path / "edited.asc"
    edited.write_text("".join(kept), encoding="utf-8")
    with pytest.raises(ValueError, match="trial 3 holds no fixation of the left eye"):
        recipe.reading_measures(edited, files["csv"], "left")


def _second_box_wider(rows: list[dict[str, str]]) -> None:
    # The CSV lists the words of passage 01 twice, once for each trial that showed it.
    rows[-1]["x2"] = str(int(rows[-1]["x2"]) + 1)


def _without_rain(rows: list[dict[str, str]]) -> None:
    rows[:] = [row for row in rows if row["passage"] != "00"]


def _without_a_left_edge(rows: list[dict[str, str]]) -> None:
    rows[0]["x1"] = ""


def _half_a_pixel_higher(rows: list[dict[str, str]]) -> None:
    rows[0]["y1"] = str(int(rows[0]["y1"]) - 0.5)


def _without_lines(rows: list[dict[str, str]]) -> None:
    for row in rows:
        del row["line"]


@pytest.mark.parametrize(
    ("edit", "error"),
    [
        (_without_rain, "holds no words of the passage(s) '00'"),
        (_second_box_wider, "gives word 13 of passage '01' two different boxes"),
        (
            _without_a_left_edge,
            "has empty cells, or cells that are not whole numbers where readsync writes one, in "
            "the column(s) 'x1'",
        ),
        (_half_a_pixel_higher, "in the column(s) 'y1'"),
        (_without_lines, "lacks the column(s) 'line', which readsync's interest-area CSV has"),
    ],
    ids=["passage missing", "two boxes for a word", "empty cell", "fraction", "column missing"],
)
def test_recipe_refuses_an_interest_area_csv_that_does_not_fit(
    recipe: ModuleType,
    files: dict[str, Path],
    tmp_path: Path,
    edit: Callable[[list[dict[str, str]]], None],
    error: str,
) -> None:
    with files["csv"].open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    edit(rows)
    edited = tmp_path / "edited.csv"
    with edited.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match=re.escape(error)):
        recipe.reading_measures(files["monocular"], edited)


def test_command_line_writes_the_measures(
    recipe: ModuleType,
    files: dict[str, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "measures.csv"
    recipe.main([str(files["binocular"]), str(files["csv"]), str(out), "--eye", "left"])
    with out.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2 * len(DOCTOR.words) + len(RAIN.words)
    assert rows[0]["LP"] == "1"  # the left eye's
    assert capsys.readouterr().out == (
        f"wrote {len(rows)} rows, one for each word of each trial, to {out}\n"
    )


@pytest.mark.parametrize(("option", "count"), [([], "1"), (["--spaces", "split"], "2")])
def test_command_line_counts_a_fixation_on_a_space_only_with_spaces_split(
    recipe: ModuleType, files: dict[str, Path], tmp_path: Path, option: list[str], count: str
) -> None:
    out = tmp_path / "measures.csv"
    recipe.main([str(files["monocular"]), str(files["csv"]), str(out), *option])
    with out.open(newline="", encoding="utf-8") as handle:
        rows = {(row["trial"], row["word_index"]): row for row in csv.DictReader(handle)}
    # "examined" is fixated once on its letters and once on the space after it.
    assert rows["1", "2"]["TFC"] == count


def test_command_line_reports_a_refusal_as_a_usage_error(
    recipe: ModuleType,
    files: dict[str, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "measures.csv"
    with pytest.raises(SystemExit) as stopped:
        recipe.main([str(files["binocular"]), str(files["csv"]), str(out)])
    assert stopped.value.code == 2
    assert "choose the left or the right one" in capsys.readouterr().err
    assert not out.exists()
