"""Tests of the trigger codes, the sinks that send them and EYE-EEG's reading of them.

The parallel port, pylsl and the EyeLink are replaced by stand-ins that record
each call and refuse what the real ones refuse. One test sends codes through a
real Lab Streaming Layer outlet where pylsl is installed. The timing of the
pulses on hardware cannot be tested here.
"""

from __future__ import annotations

import enum
import re
import struct
import sys
import time
import types
import uuid
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest

import readsync
from readsync.markers import (
    CODED_LABELS,
    DEFAULT_TRIGGER_CODES,
    TRIGGER_KEYWORD,
    EyeLinkMarkerSink,
    LSLCodeSink,
    LSLMarkerSink,
    Marker,
    MultiMarkerSink,
    NullMarkerSink,
    TTLMarkerSink,
    check_trigger_codes,
)
from readsync.security import NetworkGuard, new_data_key
from readsync.session import HeadlessPresenter, ReadingSession
from readsync.stimuli import Question, StimulusItem
from readsync.storage import EventLog
from readsync.text import Passage
from readsync.trackers import NullTracker

# The expression that EYE-EEG 1.01's parseeyelink applies to each message line of
# an ASC file when it is given a keyword: ['MSG\s(\d+)\s+', keyword, '\s?(\d+)'].
_EYE_EEG = re.compile(r"MSG\s(\d+)\s+" + TRIGGER_KEYWORD + r"\s?(\d+)")

Calls = list[tuple[str, object, float]]


class _Port:
    """Stands in for psychopy.parallel.ParallelPort, recording each call's time.

    PsychoPy documents ``setData`` as presenting one unsigned byte on the data
    lines, so the stand-in refuses any other value, through ``struct.pack``.
    ``now`` gives the time of each call, from the real clock by default.
    """

    def __init__(
        self, calls: Calls | None = None, now: Callable[[], float] = time.perf_counter
    ) -> None:
        self.calls: Calls = calls if calls is not None else []
        self._now = now

    def setData(self, data: int) -> None:  # PsychoPy's name for the method
        struct.pack("B", data)
        self.calls.append(("set", data, self._now()))


class _Tracker:
    """Stands in for EyeLinkTracker, recording each message with its time."""

    def __init__(self, calls: Calls) -> None:
        self.calls = calls

    def send_message(self, text: str) -> None:
        self.calls.append(("msg", text, time.perf_counter()))


class _RecordingTracker(NullTracker):
    """A NullTracker that records each message and the start and end of each recording block."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def start_recording(self) -> None:
        self.lines.append("START")
        super().start_recording()

    def stop_recording(self) -> None:
        self.lines.append("END")
        super().stop_recording()

    def send_message(self, text: str) -> None:
        self.lines.append(text)


def _values(calls: Calls) -> list[object]:
    return [value for _, value, _ in calls]


class _Clock:
    """Replaces the clock that readsync.markers reads, advancing 0.1 ms at each reading.

    The module is given a ``time`` that offers ``perf_counter`` alone, so a wait
    that sleeps or reads another clock fails.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Far from 0, so that a duration taken for a deadline has already passed.
        self.now = 1000.0
        monkeypatch.setattr(
            "readsync.markers.time", types.SimpleNamespace(perf_counter=self.perf_counter)
        )

    def perf_counter(self) -> float:
        self.now += 0.0001
        return self.now


def test_the_default_codes_pass_the_check_and_cannot_be_changed() -> None:
    assert check_trigger_codes(DEFAULT_TRIGGER_CODES) == {
        "passage_onset": 10, "passage_offset": 11, "prompt": 20, "response": 30,
    }
    assert tuple(DEFAULT_TRIGGER_CODES) == CODED_LABELS
    with pytest.raises(TypeError):
        DEFAULT_TRIGGER_CODES["prompt"] = 21  # type: ignore[index]


@pytest.mark.parametrize(
    ("codes", "message"),
    [
        ({"passage_onset": 0}, "'passage_onset' must be an integer from 1 to 255, got 0"),
        ({"passage_onset": 256}, "got 256"),
        ({"passage_onset": True}, "got True"),
        ({"passage_onset": 10.0}, "got 10.0"),
        ({"passage_onset": "10"}, "got '10'"),
        ({"passage_onset": 10, "response": 10}, "'passage_onset' and 'response' share"),
        ({"word_enter": 40}, "'word_enter' cannot have a trigger code"),
        ({"region_enter": 40}, "'region_enter' cannot have a trigger code"),
        ({"passage_onest": 10}, "'passage_onest' cannot have a trigger code"),
    ],
    ids=[
        "zero", "above a byte", "bool", "float", "text", "shared code", "word",
        "region", "misspelt label",
    ],
)
def test_a_table_that_breaks_the_rules_is_refused(codes: object, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        check_trigger_codes(codes)  # type: ignore[arg-type]


@pytest.mark.parametrize("codes", [[("passage_onset", 10)], False, "passage_onset"])
def test_a_table_that_is_not_a_mapping_is_refused(codes: object) -> None:
    with pytest.raises(TypeError, match="mapping of marker labels to codes"):
        check_trigger_codes(codes)  # type: ignore[arg-type]


def test_the_checked_table_is_a_copy_that_holds_plain_integers() -> None:
    class Code(enum.IntEnum):
        RESPONSE = 31

    given = {"response": Code.RESPONSE, "passage_onset": 1}
    checked = check_trigger_codes(given)
    given["passage_onset"] = 0
    assert checked == {"response": 31, "passage_onset": 1}
    assert list(checked) == ["response", "passage_onset"]
    assert type(checked["response"]) is int
    assert check_trigger_codes({}) == {}


def test_numpy_integers_are_codes_and_become_plain_integers() -> None:
    np = pytest.importorskip("numpy")
    checked = check_trigger_codes({"passage_onset": np.int64(10), "prompt": np.uint8(20)})
    assert checked == {"passage_onset": 10, "prompt": 20}
    assert all(type(code) is int for code in checked.values())
    for code in (np.int64(256), np.True_, np.float64(10.0)):
        with pytest.raises(ValueError, match="must be an integer from 1 to 255"):
            check_trigger_codes({"passage_onset": code})


def test_eye_eeg_reads_the_code_from_the_trigger_message_alone() -> None:
    calls: Calls = []
    sink = EyeLinkMarkerSink(_Tracker(calls))
    sink.send(Marker("passage_onset", 0.0, {"passage": "p01h"}, code=10))
    sink.send(Marker("word_enter", 0.1, {"passage": "p01h", "word": 12}))
    sink.send(Marker("response", 2.0, {"passage": "p01h", "question": "q1"}, code=30))
    # edf2asc writes a message as MSG, a tab, the time on the EyeLink's clock
    # and the text.
    lines = [f"MSG\t{2050 + i} {text}" for i, text in enumerate(_values(calls))]
    assert [_EYE_EEG.findall(line) for line in lines] == [
        [], [("2051", "10")], [], [], [("2054", "30")],
    ]


_CHANNEL_FORMATS = ("float32", "double64", "string", "int32", "int16", "int8", "int64")


class _Outlet:
    """Stands in for pylsl's StreamOutlet. Like pylsl 1.19.1, it refuses a
    sample of the wrong length, and one that is not an integer on a stream of
    integers."""

    def __init__(self, info: tuple[object, ...]) -> None:
        self.info = info
        self.samples: list[list[object]] = []

    def wait_for_consumers(self, timeout: float) -> bool:
        return True

    def push_sample(self, sample: list[object]) -> None:
        channels, channel_format = self.info[2], str(self.info[4])
        if len(sample) != channels:
            raise ValueError(f"the stream has {channels} channels, got a sample of {sample}")
        if channel_format.startswith("int") and not all(isinstance(v, int) for v in sample):
            raise TypeError(f"a stream of integers cannot carry {sample}")
        self.samples.append(sample)


def _fake_pylsl(monkeypatch: pytest.MonkeyPatch) -> list[_Outlet]:
    """Install a stand-in for pylsl and return the outlets it creates."""
    outlets: list[_Outlet] = []

    def stream_info(*args: object) -> tuple[object, ...]:
        if args[4] not in _CHANNEL_FORMATS:
            raise KeyError(args[4])  # as pylsl does for an unknown format
        return args

    def stream_outlet(info: tuple[object, ...]) -> _Outlet:
        outlets.append(_Outlet(info))
        return outlets[-1]

    fake = types.ModuleType("pylsl")
    fake.StreamInfo = stream_info  # type: ignore[attr-defined]
    fake.StreamOutlet = stream_outlet  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pylsl", fake)
    return outlets


def test_the_code_stream_is_int32_and_carries_coded_markers_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outlets = _fake_pylsl(monkeypatch)
    sink = LSLCodeSink()
    assert outlets[0].info == ("readsync-codes", "Markers", 1, 0, "int32", "readsync-codes")
    assert sink.wait_for_recorder(1.0)
    sink.send(Marker("word_enter", 0.0, {"passage": "p1", "word": 2}))
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    sink.send(Marker("prompt", 1.0, {"passage": "p1", "question": "q1"}, code=20))
    assert outlets[0].samples == [[10], [20]]


def test_the_text_stream_sends_a_coded_marker_without_its_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outlets = _fake_pylsl(monkeypatch)
    LSLMarkerSink().send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    assert outlets[0].info == ("readsync-markers", "Markers", 1, 0, "string", "readsync-markers")
    assert outlets[0].samples == [["passage_onset passage=p1"]]


def test_the_code_stream_delivers_codes_through_a_real_outlet() -> None:
    pylsl = pytest.importorskip("pylsl")
    # A unique name keeps runs on the same computer from finding each other's streams.
    name = f"readsync-codes-test-{uuid.uuid4().hex}"
    sink = LSLCodeSink(stream_name=name)
    assert not sink.wait_for_recorder(0.1)
    found = pylsl.resolve_byprop("source_id", name, timeout=5)
    assert found, "the code stream could not be discovered on this computer"
    info = found[0]
    assert (info.name(), info.type(), info.channel_count()) == (name, "Markers", 1)
    assert info.nominal_srate() == pylsl.IRREGULAR_RATE
    assert info.channel_format() == pylsl.cf_int32
    inlet = pylsl.StreamInlet(info)
    try:
        inlet.open_stream(timeout=5)
        assert sink.wait_for_recorder(5)
        # A session sends its markers under the guard. The strictest one blocks
        # every connection made through Python's sockets, loopback included.
        with NetworkGuard(allow_loopback=False):
            sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
            sink.send(Marker("word_enter", 0.1, {"passage": "p1", "word": 0}))
            sink.send(Marker("passage_offset", 0.2, {"passage": "p1"}, code=11))
        assert [inlet.pull_sample(timeout=5)[0] for _ in range(2)] == [[10], [11]]
        assert inlet.pull_sample(timeout=0.1)[0] is None  # nothing for the word
    finally:
        # Closing the inlet first keeps liblsl from trying to reconnect to the
        # outlet once the sink is gone.
        inlet.close_stream()


def test_the_ttl_sink_holds_each_code_and_each_rest_for_the_pulse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock(monkeypatch)
    port = _Port(now=lambda: clock.now)
    sink = TTLMarkerSink(port, pulse_s=0.002)
    assert _values(port.calls) == [0]  # the lines rest from the start
    sink.send(Marker("word_enter", 0.0, {"passage": "p1", "word": 3}))
    assert _values(port.calls) == [0]  # a marker without a code sends nothing
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    sink.send(Marker("passage_offset", 0.0, {"passage": "p1"}, code=11))
    assert _values(port.calls) == [0, 10, 0, 11, 0]
    # Each wait ends at the first reading at or past its deadline, so each code
    # and each rest lasts pulse_s plus a reading or two.
    times = [t for _, _, t in port.calls]
    assert all(0.002 <= later - earlier <= 0.0025 for earlier, later in pairwise(times))


def test_the_ttl_sink_holds_each_code_and_each_rest_on_the_real_clock() -> None:
    port = _Port()
    sink = TTLMarkerSink(port, pulse_s=0.002)
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    sink.send(Marker("passage_offset", 0.0, {"passage": "p1"}, code=11))
    assert _values(port.calls) == [0, 10, 0, 11, 0]
    # Lower bounds only, so that a slow machine cannot fail the test. A
    # nanosecond is allowed for the rounding of the clock's readings.
    times = [t for _, _, t in port.calls]
    assert all(later - earlier >= 0.002 - 1e-9 for earlier, later in pairwise(times))


def test_the_ttl_sink_rests_the_lines_when_a_pulse_is_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock(monkeypatch)
    port = _Port(now=lambda: clock.now)
    sink = TTLMarkerSink(port, pulse_s=0.002)
    wait = readsync.markers._wait_until
    waits: list[float] = []

    def interrupted(deadline: float) -> None:
        waits.append(deadline)
        if len(waits) == 2:  # the wait while the lines hold the code
            raise KeyboardInterrupt
        wait(deadline)

    monkeypatch.setattr("readsync.markers._wait_until", interrupted)
    with pytest.raises(KeyboardInterrupt):
        sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    assert _values(port.calls) == [0, 10, 0]
    sink.send(Marker("passage_offset", 0.0, {"passage": "p1"}, code=11))
    assert _values(port.calls) == [0, 10, 0, 11, 0]
    rested, rose = port.calls[2][2], port.calls[3][2]
    assert rose - rested >= 0.002  # the next code still waits for a whole rest


def test_the_ttl_sink_rests_the_lines_when_setting_the_code_fails() -> None:
    class _FailingPort(_Port):
        """A port whose write of a code reaches the lines and then raises."""

        def setData(self, data: int) -> None:
            super().setData(data)
            if data:
                raise OSError("the trigger box did not acknowledge the write")

    port = _FailingPort()
    sink = TTLMarkerSink(port, pulse_s=0.002)
    with pytest.raises(OSError, match="did not acknowledge"):
        sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    assert _values(port.calls) == [0, 10, 0]


@pytest.mark.parametrize(
    "pulse_s", [0, -0.01, 1, 10, float("nan"), float("inf"), True, "0.01", None]
)
def test_the_ttl_sink_refuses_a_pulse_that_is_not_a_fraction_of_a_second(
    pulse_s: object,
) -> None:
    port = _Port()
    with pytest.raises(ValueError, match="pulse_s must be a duration in seconds"):
        TTLMarkerSink(port, pulse_s=pulse_s)  # type: ignore[arg-type]
    assert port.calls == []


@pytest.mark.parametrize("port", [0x0378, "/dev/parport0", None])
def test_the_ttl_sink_refuses_a_port_without_set_data(port: object) -> None:
    with pytest.raises(TypeError, match="port must have a setData method"):
        TTLMarkerSink(port)


def test_a_port_that_cannot_be_written_fails_when_the_sink_is_created() -> None:
    class _DeadPort:
        def setData(self, data: int) -> None:  # PsychoPy's name for the method
            raise OSError("no parallel port at 0x0378")

    with pytest.raises(OSError, match="no parallel port"):
        TTLMarkerSink(_DeadPort())


def test_the_ttl_sink_takes_a_numpy_pulse_as_a_float() -> None:
    np = pytest.importorskip("numpy")
    sink = TTLMarkerSink(_Port(), pulse_s=np.float32(0.004))
    assert sink.pulse_s == pytest.approx(0.004)
    assert type(sink.pulse_s) is float


def test_pulse_s_reports_the_checked_value_and_cannot_be_changed() -> None:
    sink = TTLMarkerSink(_Port(), pulse_s=0.004)
    assert sink.pulse_s == 0.004
    with pytest.raises(AttributeError):
        sink.pulse_s = 10  # type: ignore[misc]
    assert sink.pulse_s == 0.004


def test_the_eyelink_messages_are_sent_before_the_lines_rise() -> None:
    calls: Calls = []
    sink = MultiMarkerSink(
        EyeLinkMarkerSink(_Tracker(calls)), TTLMarkerSink(_Port(calls), pulse_s=0.001)
    )
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    assert [(kind, value) for kind, value, _ in calls] == [
        ("set", 0),
        ("msg", "passage_onset passage=p1"),
        ("msg", "TRIGGER 10"),
        ("set", 10),
        ("set", 0),
    ]


def test_a_ttl_sink_anywhere_but_last_is_refused() -> None:
    calls: Calls = []
    eyelink = EyeLinkMarkerSink(_Tracker(calls))
    ttl = TTLMarkerSink(_Port(calls), pulse_s=0.001)
    for sinks in (
        (ttl, eyelink),
        (MultiMarkerSink(eyelink, ttl), NullMarkerSink()),
        (ttl, TTLMarkerSink(_Port(), pulse_s=0.001)),
        (eyelink, ttl, NullMarkerSink()),
        (ttl, NullMarkerSink(), eyelink),
        (MultiMarkerSink(MultiMarkerSink(eyelink, ttl)), NullMarkerSink()),
    ):
        with pytest.raises(ValueError, match="must be the last sink"):
            MultiMarkerSink(*sinks)
    MultiMarkerSink(eyelink, ttl)
    MultiMarkerSink(NullMarkerSink(), eyelink, ttl)
    MultiMarkerSink(NullMarkerSink(), MultiMarkerSink(eyelink, ttl))


def test_a_session_sends_its_codes_to_the_eyelink_and_the_port(tmp_path: Path) -> None:
    calls: Calls = []
    ReadingSession(
        participant="p",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.1),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        marker_sink=MultiMarkerSink(
            EyeLinkMarkerSink(_Tracker(calls)), TTLMarkerSink(_Port(calls), pulse_s=0.001)
        ),
    ).run([Passage(id="p1", text="a"), Passage(id="p2", text="b")])
    texts = [text for kind, text, _ in calls if kind == "msg"]
    messages = [f"MSG\t{1000 + i} {text}" for i, text in enumerate(texts)]
    read = [int(code) for line in messages for _, code in _EYE_EEG.findall(line)]
    pulses = [value for kind, value, _ in calls if kind == "set" and value != 0]
    assert read == pulses == [10, 11, 10, 11]


def test_only_the_passage_codes_fall_inside_a_recording_block(tmp_path: Path) -> None:
    tracker = _RecordingTracker()
    ReadingSession(
        participant="p",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.1, scripted_responses={"q1": True}),
        log=EventLog(tmp_path / "s.log", key=new_data_key()),
        marker_sink=EyeLinkMarkerSink(tracker),
    ).run_items([
        StimulusItem(
            passage=Passage(id="p1", text="a"),
            questions=[Question(id="q1", text="?", answer=True)],
            question_position="before",
        )
    ])
    codes: list[tuple[str, bool]] = []
    recording = False
    for line in tracker.lines:
        if line in ("START", "END"):
            recording = line == "START"
        elif line.startswith(TRIGGER_KEYWORD):
            codes.append((line, recording))
    # mne.io.read_raw_eyelink keeps only the messages inside recording blocks.
    assert codes == [
        ("TRIGGER 20", False), ("TRIGGER 10", True), ("TRIGGER 11", True), ("TRIGGER 30", False),
    ]


def test_the_trigger_names_are_exported_by_the_package() -> None:
    for name in (
        "TRIGGER_KEYWORD", "CODED_LABELS", "DEFAULT_TRIGGER_CODES", "check_trigger_codes",
        "LSLCodeSink", "TTLMarkerSink",
    ):
        assert name in readsync.__all__
        assert getattr(readsync, name) is getattr(readsync.markers, name)
