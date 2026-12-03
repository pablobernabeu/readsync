"""Tests of the trigger codes, the sinks that send them and EYE-EEG's reading of them.

The EyeLink and pylsl are replaced by stand-ins that record each call and
refuse what the real ones refuse. One test sends codes through a real Lab
Streaming Layer outlet where pylsl is installed.
"""

from __future__ import annotations

import enum
import re
import sys
import time
import types
import uuid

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
    check_trigger_codes,
)
from readsync.security import NetworkGuard

# The expression that EYE-EEG 1.01's parseeyelink applies to each message line of
# an ASC file when it is given a keyword: ['MSG\s(\d+)\s+', keyword, '\s?(\d+)'].
_EYE_EEG = re.compile(r"MSG\s(\d+)\s+" + TRIGGER_KEYWORD + r"\s?(\d+)")

Calls = list[tuple[str, object, float]]


class _Tracker:
    """Stands in for EyeLinkTracker, recording each message with its time."""

    def __init__(self, calls: Calls) -> None:
        self.calls = calls

    def send_message(self, text: str) -> None:
        self.calls.append(("msg", text, time.perf_counter()))


def _values(calls: Calls) -> list[object]:
    return [value for _, value, _ in calls]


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


def test_the_trigger_names_are_exported_by_the_package() -> None:
    for name in (
        "TRIGGER_KEYWORD", "CODED_LABELS", "DEFAULT_TRIGGER_CODES", "check_trigger_codes",
        "LSLCodeSink",
    ):
        assert name in readsync.__all__
        assert getattr(readsync, name) is getattr(readsync.markers, name)
