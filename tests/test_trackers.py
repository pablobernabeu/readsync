"""Tests for the tracker backends.

Most of the EyeLink backend runs here against stand-ins for pylink and its link,
which record the calls made and reply as a tracker would. Where pylink is
installed, one test runs a whole session in pylink's dummy mode. Calibration, the
drift check and recording with a tracker can only be checked in the lab.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import warnings
from pathlib import Path
from typing import Any

import pytest

from readsync.trackers import (
    MINIMAL_SAMPLE_DATA,
    EyeLinkTracker,
    NullTracker,
    _gaze_from_components,
    _validate_edf_name,
)

_HAS_PYLINK = importlib.util.find_spec("pylink") is not None


def test_validate_edf_name_accepts_and_normalises() -> None:
    assert _validate_edf_name("readsync") == "readsync.edf"
    assert _validate_edf_name("readsync.edf") == "readsync.edf"
    assert _validate_edf_name("ab_12_34") == "ab_12_34.edf"


@pytest.mark.parametrize(
    "bad", ["", "toolongname", "bad-name", "has space", "nine_char", "café", "_s01"]
)
def test_validate_edf_name_rejects_illegal(bad: str) -> None:
    with pytest.raises(ValueError, match="EDF name"):
        _validate_edf_name(bad)


def test_gaze_from_components_maps_time_and_passes_coordinates() -> None:
    sample = _gaze_from_components(640.0, 360.0, time_ms=1500.0, t0_ms=1000.0)
    assert sample.t == pytest.approx(0.5)  # (1500 - 1000) ms in seconds
    assert (sample.x, sample.y) == (640.0, 360.0)
    assert sample.valid


def test_gaze_from_components_marks_missing_as_invalid() -> None:
    lost = _gaze_from_components(-32768.0, 360.0, time_ms=1000.0, t0_ms=1000.0)
    assert not lost.valid
    also_lost = _gaze_from_components(640.0, -32768.0, time_ms=1000.0, t0_ms=1000.0)
    assert not also_lost.valid


def test_null_tracker_is_silent_until_recording() -> None:
    tracker = NullTracker()
    assert tracker.poll(0.1) is None
    tracker.start_recording()
    sample = tracker.poll(0.1)
    assert sample is not None and sample.valid
    tracker.stop_recording()
    assert tracker.poll(0.2) is None


def test_null_tracker_warns_that_it_ignores_a_rate() -> None:
    with pytest.warns(DeprecationWarning, match="ignores rate_hz"):
        tracker = NullTracker(rate_hz=10)
    tracker.start_recording()
    # A sample at every poll: the presenter's frame rate sets the rate.
    assert sum(tracker.poll(i / 60) is not None for i in range(60)) == 60
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        NullTracker(width=800, height=600)


def test_null_tracker_warns_when_its_rate_attribute_is_used() -> None:
    with pytest.warns(DeprecationWarning, match="ignores rate_hz"):
        tracker = NullTracker(rate_hz=30)
    with pytest.warns(DeprecationWarning, match=r"NullTracker\.rate_hz is deprecated"):
        assert tracker.rate_hz == 30
    with pytest.warns(DeprecationWarning, match=r"NullTracker\.rate_hz is deprecated"):
        tracker.rate_hz = 120
    with pytest.warns(DeprecationWarning, match=r"NullTracker\.rate_hz is deprecated"):
        assert tracker.rate_hz == 120
        assert NullTracker().rate_hz == 60  # the default before it was deprecated


def test_null_tracker_describes_its_gaze_as_synthetic() -> None:
    assert NullTracker().describe() == {"backend": "null", "synthetic": True}


def test_eyelink_connect_without_pylink_raises_clearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.trackers import EyeLinkTracker

    monkeypatch.setitem(sys.modules, "pylink", None)  # makes `import pylink` fail
    # A missing pylink is reported before the files that an earlier session left.
    (tmp_path / "s01.edf").write_text("", encoding="utf-8")
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    with pytest.raises(RuntimeError, match="pylink is not installed"):
        tracker.connect()


class _FakeLink:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def sendMessage(self, text: str) -> None:
        self.messages.append(text)


class _Link(_FakeLink):
    """Stands in for pylink's ``EyeLink`` and records the calls made on it."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.commands: list[str] = []
        self.command_results: dict[str, int] = {}
        self.open_result = 0
        self.start_result = 0
        self.eyes = 2
        self.connected = 1
        self.break_pressed = 0
        self.drift_statuses: list[int] = []
        self.calibration_message = ""
        self.transfer_error: Exception | None = None
        self.version_reads = 0

    def setOfflineMode(self) -> None:
        self.calls.append("setOfflineMode")

    def isConnected(self) -> int:
        return self.connected

    def breakPressed(self) -> int:
        return self.break_pressed

    def doDriftCorrect(self, x: int, y: int, draw: int, allow_setup: int) -> int:
        self.calls.append(f"doDriftCorrect {x} {y} {draw} {allow_setup}")
        return self.drift_statuses.pop(0)

    def getCalibrationMessage(self) -> str:
        return self.calibration_message

    def doTrackerSetup(self) -> None:
        self.calls.append("doTrackerSetup")

    def openDataFile(self, name: str) -> int:
        self.calls.append(f"openDataFile {name}")
        return self.open_result

    def sendCommand(self, command: str) -> int:
        self.commands.append(command)
        return self.command_results.get(command, 0)

    def getTrackerVersionString(self) -> str:
        self.version_reads += 1
        return "EYELINK CL 5.50"

    def startRecording(self, samples: int, events: int, link_samples: int, link_events: int) -> int:
        self.calls.append("startRecording")
        return self.start_result

    def eyeAvailable(self) -> int:
        self.calls.append("eyeAvailable")
        return self.eyes

    def stopRecording(self) -> None:
        self.calls.append("stopRecording")

    def closeDataFile(self) -> int:
        self.calls.append("closeDataFile")
        return 0

    def receiveDataFile(self, src: str, dest: str) -> int:
        self.calls.append(f"receiveDataFile {src} {dest}")
        if self.transfer_error is not None:
            raise self.transfer_error
        return 1

    def close(self) -> int:
        self.calls.append("close")
        return 0


class _Pylink:
    """Stands in for the pylink module and hands out one prepared link."""

    MISSING_DATA = -32768
    ESC_KEY = 27
    __version__ = "2.2.596.0"

    def __init__(self, link: _Link) -> None:
        self.link = link
        self.addresses: list[str | None] = []
        self.graphics_error: Exception | None = None

    def EyeLink(self, address: str | None) -> _Link:
        self.addresses.append(address)
        return self.link

    def msecDelay(self, ms: int) -> None:
        return None

    def pumpDelay(self, ms: int) -> None:
        self.link.calls.append(f"pumpDelay {ms}")

    def beginRealTimeMode(self, ms: int) -> None:
        self.link.calls.append("beginRealTimeMode")

    def endRealTimeMode(self) -> None:
        self.link.calls.append("endRealTimeMode")

    def openGraphics(self, size: tuple[int, int]) -> None:
        if self.graphics_error is not None:
            raise self.graphics_error
        self.link.calls.append("openGraphics")

    def closeGraphics(self) -> None:
        self.link.calls.append("closeGraphics")


def _connect(
    monkeypatch: pytest.MonkeyPatch, tracker: EyeLinkTracker, link: _Link | None = None
) -> _Pylink:
    """Connect ``tracker`` through a stand-in for pylink and return the stand-in."""
    pylink = _Pylink(link or _Link())
    monkeypatch.setitem(sys.modules, "pylink", pylink)
    tracker.connect()
    return pylink


@pytest.mark.parametrize("leftover", ["s01.edf", "S01.EDF", "s01_001.ias", "S01_1000.ias"])
def test_connect_refuses_files_an_earlier_session_left(
    leftover: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.trackers import EyeLinkTracker

    # Names are compared ignoring case, as Windows and macOS compare them.
    (tmp_path / leftover).write_text("", encoding="utf-8")
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    pylink = _Pylink(_Link())
    monkeypatch.setitem(sys.modules, "pylink", pylink)
    with pytest.raises(FileExistsError, match=re.escape(leftover)):
        tracker.connect()
    assert pylink.addresses == []  # refused before the tracker was reached


@pytest.mark.parametrize("other", ["P1_PRAC_001.ias", "p1_01.ias", "p1_001.ias.txt", "p10.edf"])
def test_connect_accepts_files_that_another_session_named(
    other: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.trackers import EyeLinkTracker

    (tmp_path / other).write_text("", encoding="utf-8")
    tracker = EyeLinkTracker(edf_name="p1", receive_to=str(tmp_path / "p1.edf"))
    assert _connect(monkeypatch, tracker).addresses == ["100.1.1.1"]


def test_connect_accepts_a_receive_to_in_a_folder_not_yet_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.trackers import EyeLinkTracker

    # The first trial's interest-area set makes the folder.
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "P07" / "s01.edf"))
    assert _connect(monkeypatch, tracker).addresses == ["100.1.1.1"]


def test_connect_ignores_leftover_sets_when_it_writes_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.trackers import EyeLinkTracker

    (tmp_path / "s01_001.ias").write_text("", encoding="utf-8")
    tracker = EyeLinkTracker(
        edf_name="s01", receive_to=str(tmp_path / "s01.edf"), interest_area_files=False
    )
    assert _connect(monkeypatch, tracker).addresses == ["100.1.1.1"]


def test_connect_keeps_pylinks_sample_fields_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    tracker = EyeLinkTracker(receive_to=str(tmp_path / "s.edf"))
    _connect(monkeypatch, tracker, link)
    # pylink selected its fields, pupil area among them, on connecting.
    assert not [c for c in link.commands if c.startswith("file_sample_data")]
    assert "link_sample_data = LEFT,RIGHT,GAZE,STATUS" in link.commands
    assert tracker.describe()["file_sample_data"] is None


def test_connect_sends_the_sample_fields_a_study_asks_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    tracker = EyeLinkTracker(
        receive_to=str(tmp_path / "s.edf"), file_sample_data="left, right gaze,AREA,STATUS,gaze"
    )
    _connect(monkeypatch, tracker, link)
    assert "file_sample_data = LEFT,RIGHT,GAZE,AREA,STATUS" in link.commands
    assert tracker.describe()["file_sample_data"] == "LEFT,RIGHT,GAZE,AREA,STATUS"
    minimal = EyeLinkTracker(file_sample_data=MINIMAL_SAMPLE_DATA)
    assert minimal.file_sample_data == "LEFT,RIGHT,GAZE,STATUS"


def test_eyelink_accepts_every_documented_sample_field() -> None:
    fields = "LEFT,RIGHT,GAZE,GAZERES,HREF,PUPIL,RAW,AREA,HTARGET,STATUS,BUTTON,INPUT"
    assert EyeLinkTracker(file_sample_data=fields).file_sample_data == fields


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ("LEFT,RIGHT,GAZE,PUPILSIZE", "not PUPILSIZE"),
        ("LEFT,GAZE,AREA", "lacks RIGHT"),
        ("", "lacks LEFT, RIGHT, GAZE"),
    ],
)
def test_eyelink_refuses_sample_fields_it_cannot_send(fields: str, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        EyeLinkTracker(file_sample_data=fields)


def test_connect_names_the_software_in_the_data_file_and_reads_the_host_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import readsync

    class _OrderedLink(_Link):
        """Records the commands among the other calls, in order."""

        def sendCommand(self, command: str) -> int:
            self.calls.append(f"sendCommand {command}")
            return super().sendCommand(command)

    link = _OrderedLink()
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    _connect(monkeypatch, tracker, link)
    # The preamble is added to the header of the data file that is open.
    preamble = f"add_file_preamble_text 'RECORDED BY readsync {readsync.__version__}'"
    assert link.calls[:3] == ["setOfflineMode", "openDataFile s01.edf", f"sendCommand {preamble}"]
    assert link.version_reads == 1
    assert tracker.describe() == {
        "backend": "eyelink",
        "manufacturer": "SR Research",
        "dummy": False,
        "host_version": "EYELINK CL 5.50",
        "pylink": "2.2.596.0",
        "screen_size": [1920, 1080],
        "sample_rate": 1000,
        "calibration": "HV9",
        "eye": None,
        "edf": "s01.edf",
        "local_edf": "s01.edf",
        "file_sample_data": None,
        "link_sample_data": "LEFT,RIGHT,GAZE,STATUS",
        "file_event_filter": "LEFT,RIGHT,FIXATION,SACCADE,BLINK,MESSAGE,BUTTON,INPUT",
        "parse_type": "GAZE",
    }
    tracker.describe()
    assert link.version_reads == 1  # read once, while configuring


def test_describe_records_the_data_files_name_without_its_folder(tmp_path: Path) -> None:
    tracker = EyeLinkTracker(receive_to=str(tmp_path / "data" / "s01.edf"))
    assert tracker.describe()["local_edf"] == "s01.edf"
    # Without receive_to, the data file is fetched to edf_name in the working
    # directory.
    assert EyeLinkTracker(edf_name="s02").describe()["local_edf"] == "s02.edf"


def test_describe_records_no_host_version_in_dummy_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    tracker = EyeLinkTracker(dummy=True, receive_to=str(tmp_path / "s.edf"))
    pylink = _connect(monkeypatch, tracker, link)
    assert link.version_reads == 0
    assert tracker.describe()["host_version"] is None
    pylink.__version__ = (2, 2, 596)  # type: ignore[assignment]
    assert tracker.describe()["pylink"] is None  # recorded only as a string


def test_connect_raises_when_the_tracker_refuses_a_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    link.command_results["sample_rate 2000"] = 1
    tracker = EyeLinkTracker(sample_rate=2000, receive_to=str(tmp_path / "s.edf"))
    with pytest.raises(RuntimeError, match="returned 1 for 'sample_rate 2000', not 0"):
        _connect(monkeypatch, tracker, link)


def test_connect_raises_when_the_data_file_does_not_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    link.open_result = -1
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    with pytest.raises(RuntimeError, match="could not open s01.edf"):
        _connect(monkeypatch, tracker, link)
    tracker.close()  # releases the link without fetching a file that was never opened
    assert link.calls == ["setOfflineMode", "openDataFile s01.edf", "setOfflineMode", "close"]


@pytest.mark.parametrize(
    ("dummy", "fetched"), [(False, ["receiveDataFile s01.edf {}"]), (True, [])]
)
def test_eyelink_close_fetches_the_data_file_and_releases_the_link(
    dummy: bool, fetched: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = tmp_path / "s01.edf"
    link = _Link()
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(local), dummy=dummy)
    _connect(monkeypatch, tracker, link)
    tracker.begin_trial("p1", [])
    tracker._graphics_open = True
    link.calls.clear()
    tracker.close()
    expected = ["setOfflineMode", "closeDataFile", *(f.format(local) for f in fetched)]
    assert link.calls == [*expected, "close", "closeGraphics"]
    assert tracker._link is None


def test_eyelink_close_releases_the_link_and_graphics_when_the_transfer_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    link.transfer_error = RuntimeError("file transfer failed")
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    _connect(monkeypatch, tracker, link)
    tracker.begin_trial("p1", [])
    tracker._graphics_open = True
    with pytest.raises(RuntimeError, match="file transfer failed"):
        tracker.close()
    assert link.calls[-2:] == ["close", "closeGraphics"]
    assert tracker._link is None and not tracker._graphics_open
    calls = list(link.calls)
    tracker.close()  # a second close does nothing
    assert link.calls == calls


@pytest.mark.parametrize("failure", ["refused setting", "graphics"])
def test_close_leaves_a_data_file_that_holds_only_its_configuration(
    failure: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    if failure == "refused setting":
        link.command_results["sample_rate 1000"] = 1000  # pylink's NO_REPLY
        with pytest.raises(RuntimeError, match="returned 1000 for 'sample_rate 1000'"):
            _connect(monkeypatch, tracker, link)
    else:
        pylink = _connect(monkeypatch, tracker, link)
        # pylink's built-in graphics need SDL2 libraries that its wheels lack.
        pylink.graphics_error = ImportError("libSDL2_gfx-1.0.so.0: cannot open shared object")
        with pytest.raises(ImportError, match="SDL2"):
            tracker.calibrate()
    tracker.close()
    # Fetched, the file would make connect() refuse to run the session again.
    assert "closeDataFile" in link.calls
    assert not any(call.startswith("receiveDataFile") for call in link.calls)


@pytest.mark.parametrize("use", ["calibration", "recording"])
def test_close_fetches_a_data_file_used_without_a_trial(
    use: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = _Link()
    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    _connect(monkeypatch, tracker, link)
    if use == "calibration":
        tracker.calibrate()
    else:
        tracker.start_recording()
        tracker.stop_recording()
    tracker.close()
    assert f"receiveDataFile s01.edf {tmp_path / 's01.edf'}" in link.calls


def test_eyelink_trial_messages_and_interest_area_file(tmp_path: Path) -> None:
    from readsync.text import FixedWidthLayout, interest_areas, tokenise
    from readsync.trackers import EyeLinkTracker

    tracker = EyeLinkTracker(edf_name="s01", receive_to=str(tmp_path / "s01.edf"))
    tracker._link = _FakeLink()
    areas = interest_areas(tokenise("a cat"), FixedWidthLayout())
    tracker.begin_trial("p01h", areas)
    tracker.end_trial(
        {
            "passage": "p01h",
            "condition": "high",
            "pair": "p01",
            "target_ia": 6,
            "status": "completed",
        }
    )
    assert tracker._link.messages == [
        "TRIALID p01h",
        "!V IAREA FILE s01_001.ias",
        "!V TRIAL_VAR passage p01h",
        "!V TRIAL_VAR condition high",
        "!V TRIAL_VAR pair p01",
        "!V TRIAL_VAR target_ia 6",
        "!V TRIAL_VAR status completed",
        "TRIAL_RESULT 0",
    ]
    lines = (tmp_path / "s01_001.ias").read_text(encoding="utf-8").splitlines()
    assert lines[1].split("\t")[:2] == ["RECTANGLE", "1"]
    assert len(lines) == 3


@pytest.mark.parametrize("name", ["P07 S1.edf", "P07\tS1.edf", "x" * 106 + ".edf"])
def test_eyelink_refuses_a_local_name_the_trial_messages_cannot_carry(
    name: str, tmp_path: Path
) -> None:
    from readsync.trackers import EyeLinkTracker

    with pytest.raises(ValueError, match="whitespace"):
        EyeLinkTracker(receive_to=str(tmp_path / name))
    # Without interest-area files, no message names the file.
    EyeLinkTracker(receive_to=str(tmp_path / name), interest_area_files=False)


def test_eyelink_writes_each_set_under_the_name_its_message_gives(tmp_path: Path) -> None:
    from readsync.text import FixedWidthLayout, interest_areas, tokenise
    from readsync.trackers import EyeLinkTracker

    folder = tmp_path / "my data"  # only the file's own name is sent
    tracker = EyeLinkTracker(receive_to=str(folder / ("x" * 105 + ".edf")))
    tracker._link = _FakeLink()
    tracker.begin_trial("p1", interest_areas(tokenise("a cat"), FixedWidthLayout()))
    named = tracker._link.messages[1].removeprefix("!V IAREA FILE ")
    assert (folder / named).exists()


def test_eyelink_closes_a_trial_that_stopped_early_as_an_error() -> None:
    tracker = EyeLinkTracker()
    tracker._link = _FakeLink()
    tracker.end_trial({"passage": "p1", "condition": None, "status": "aborted"})
    # The trial closes with pylink's TRIAL_ERROR, and the variable without a
    # value is left out.
    assert tracker._link.messages == [
        "!V TRIAL_VAR passage p1",
        "!V TRIAL_VAR status aborted",
        "TRIAL_RESULT -1",
    ]


def test_eyelink_closes_a_trial_without_a_status_as_completed() -> None:
    tracker = EyeLinkTracker()
    tracker._link = _FakeLink()
    tracker.end_trial({"passage": "p1"})
    tracker.end_trial()
    assert tracker._link.messages == ["!V TRIAL_VAR passage p1", "TRIAL_RESULT 0", "TRIAL_RESULT 0"]


def test_eyelink_refuses_a_trial_status_it_cannot_map() -> None:
    tracker = EyeLinkTracker()
    tracker._link = _FakeLink()
    with pytest.raises(ValueError, match="'completed' or 'aborted'"):
        tracker.end_trial({"passage": "p1", "status": "skipped"})
    assert tracker._link.messages == []


def test_eyelink_trial_messages_without_interest_area_files(tmp_path: Path) -> None:
    from readsync.trackers import EyeLinkTracker

    tracker = EyeLinkTracker(receive_to=str(tmp_path / "s.edf"), interest_area_files=False)
    tracker._link = _FakeLink()
    tracker.begin_trial("p1", [])
    assert tracker._link.messages == ["TRIALID p1"]
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(not _HAS_PYLINK, reason="needs SR Research's pylink (sr-research-pylink)")
def test_a_whole_session_runs_in_pylink_dummy_mode(tmp_path: Path) -> None:
    import pylink

    from readsync import (
        EventLog,
        EyeLinkMarkerSink,
        HeadlessPresenter,
        ReadingSession,
        new_data_key,
    )
    from readsync.text import Passage
    from readsync.trackers import EyeLinkTracker

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    tracker = EyeLinkTracker(dummy=True, edf_name="dummy", receive_to=str(tmp_path / "d.edf"))
    ReadingSession(
        participant="p1",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=log,
        marker_sink=EyeLinkMarkerSink(tracker),
    ).run([Passage(id="p1", text="a cat"), Passage(id="p2", text="a dog")])
    events = log.events()
    assert events[-1]["type"] == "session_end" and events[-1]["status"] == "completed"
    start = next(e for e in events if e["type"] == "session_start")
    assert start["tracker"]["dummy"] is True
    assert start["tracker"]["host_version"] is None
    assert start["tracker"]["pylink"] == pylink.__version__
    calibration = next(e for e in events if e["type"] == "calibration")
    assert calibration["detail"] == "not calibrated: pylink dummy mode"
    # The skipped checks report no error and no status.
    checks = [e for e in events if e["type"] == "drift_check"]
    assert [c["error"] for c in checks] == [None, None]
    assert not any("status" in c or "drift_status" in c for c in checks)
    assert not any(e["type"] == "gaze" for e in events)  # dummy mode produces no samples
    assert (tmp_path / "d_001.ias").exists() and (tmp_path / "d_002.ias").exists()


def test_dummy_mode_skips_the_setup_screen_and_the_drift_check() -> None:
    from readsync.trackers import EyeLinkTracker

    tracker = EyeLinkTracker(dummy=True)
    tracker._pylink = object()  # no graphics may be opened
    tracker._link = _Link()
    tracker.calibrate()
    assert tracker.drift_correct() is None
    assert tracker._link.calls == []
    assert tracker.last_calibration_message == "not calibrated: pylink dummy mode"
    assert tracker.last_drift_status is None


def _linked_tracker(**settings: Any) -> tuple[EyeLinkTracker, _Link]:
    """An EyeLinkTracker that talks to a stand-in link, as if connected."""
    tracker = EyeLinkTracker(**settings)
    link = _Link()
    tracker._pylink = _Pylink(link)
    tracker._link = link
    return tracker, link


def test_drift_correct_reports_the_error_and_asks_again_after_escape() -> None:
    tracker, link = _linked_tracker(screen_size=(1920, 1080))
    # Escape opened the Setup menu, where the operator may have recalibrated.
    link.drift_statuses = [27, 0]
    link.calibration_message = "recalibrated"
    assert tracker.drift_correct() is None
    assert (tracker.last_drift_status, tracker.repeat_drift_check) == (27, True)
    assert tracker.last_calibration_message == "recalibrated"
    link.calibration_message = "drift 0.42 deg"
    assert tracker.drift_correct() == 0.42
    assert (tracker.last_drift_status, tracker.repeat_drift_check) == (0, False)
    # A passed check leaves the calibration message as it was.
    assert tracker.last_calibration_message == "recalibrated"
    assert link.calls == ["doDriftCorrect 960 540 1 1"] * 2


@pytest.mark.parametrize(("connected", "pressed"), [(0, 0), (1, 1)])
def test_drift_correct_stops_on_a_lost_link_or_a_break_key(connected: int, pressed: int) -> None:
    tracker, link = _linked_tracker()
    link.connected, link.break_pressed = connected, pressed
    with pytest.raises(RuntimeError, match="link was lost, or pylink reported a break"):
        tracker.drift_correct()
    assert link.calls == []


@pytest.mark.parametrize(
    ("eye", "recorded", "usable"),
    [
        (None, 0, True), (None, 1, True), (None, 2, True), (None, -1, False),
        ("left", 0, True), ("left", 1, False), ("left", 2, True), ("left", -1, False),
        ("right", 0, False), ("right", 1, True), ("right", 2, True), ("right", -1, False),
    ],
)
def test_start_recording_checks_that_the_eye_used_is_recorded(
    eye: str | None, recorded: int, usable: bool
) -> None:
    tracker, link = _linked_tracker(eye=eye)
    link.eyes = recorded  # eyeAvailable(): 0 left, 1 right, 2 both, -1 none
    started = [
        "setOfflineMode", "startRecording", "beginRealTimeMode", "pumpDelay 100", "eyeAvailable"
    ]
    if usable:
        tracker.start_recording()
        assert link.calls == started
    else:
        with pytest.raises(RuntimeError, match="every sample would be invalid"):
            tracker.start_recording()
        # Recording stops, and real-time mode ends, before the error.
        assert link.calls == [*started, "pumpDelay 100", "stopRecording", "endRealTimeMode"]


def test_start_recording_raises_when_recording_does_not_start() -> None:
    tracker, link = _linked_tracker()
    link.start_result = 1
    with pytest.raises(RuntimeError, match="startRecording failed with code 1"):
        tracker.start_recording()
    assert link.calls == ["setOfflineMode", "startRecording"]


def test_eyelink_builds_calibration_graphics_from_the_connected_link() -> None:
    from readsync.trackers import EyeLinkTracker

    class _Pylink:
        def __init__(self) -> None:
            self.opened: list[object] = []

        def openGraphicsEx(self, graphics: object) -> None:
            self.opened.append(graphics)

    class _Link(_FakeLink):
        def doTrackerSetup(self) -> None:
            return None

        def getCalibrationMessage(self) -> str:
            return "calibration ok"

    built: list[object] = []

    def factory(link: object) -> object:
        built.append(link)
        return ("graphics for", link)

    tracker = EyeLinkTracker(graphics_factory=factory)
    tracker._pylink = _Pylink()
    tracker._link = _Link()
    tracker.calibrate()
    tracker.calibrate()  # graphics are opened once per connection
    assert built == [tracker._link]
    assert tracker._pylink.opened == [("graphics for", tracker._link)]
    assert tracker.last_calibration_message == "calibration ok"


class _Eye:
    def __init__(self, x: float, y: float) -> None:
        self._xy = (x, y)

    def getGaze(self) -> tuple[float, float]:
        return self._xy


class _Sample:
    def __init__(self, left: tuple[float, float] | None, right: tuple[float, float] | None) -> None:
        self._left, self._right = left, right

    def isLeftSample(self) -> bool:
        return self._left is not None

    def isRightSample(self) -> bool:
        return self._right is not None

    def getLeftEye(self) -> _Eye:
        assert self._left is not None
        return _Eye(*self._left)

    def getRightEye(self) -> _Eye:
        assert self._right is not None
        return _Eye(*self._right)

    def getTime(self) -> float:
        return 5000.0


@pytest.mark.parametrize(
    ("eye", "left", "right", "expected"),
    [
        (None, (10.0, 20.0), (30.0, 40.0), (30.0, 40.0, True)),
        (None, (10.0, 20.0), None, (10.0, 20.0, True)),
        ("left", (10.0, 20.0), (30.0, 40.0), (10.0, 20.0, True)),
        ("left", None, (30.0, 40.0), (-32768.0, -32768.0, False)),
    ],
)
def test_eyelink_poll_uses_the_chosen_eye(
    eye: str | None,
    left: tuple[float, float] | None,
    right: tuple[float, float] | None,
    expected: tuple[float, float, bool],
) -> None:
    from readsync.trackers import EyeLinkTracker

    class _Link:
        def getNewestSample(self) -> _Sample:
            return _Sample(left, right)

    tracker = EyeLinkTracker(eye=eye)
    tracker._link = _Link()
    sample = tracker.poll(0.0)
    assert sample is not None
    assert (sample.x, sample.y, sample.valid) == expected
    assert sample.t == 5.0  # the Host PC time of the sample, in seconds


def test_eyelink_refuses_an_unknown_eye() -> None:
    from readsync.trackers import EyeLinkTracker

    with pytest.raises(ValueError, match="eye must be"):
        EyeLinkTracker(eye="both")
