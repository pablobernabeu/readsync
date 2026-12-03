"""Tests for marker serialisation into the hardware streams."""

from __future__ import annotations

import uuid

import pytest

from readsync.markers import EYELINK_MESSAGE_LIMIT, EyeLinkMarkerSink, Marker


class _RecordingTracker:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_message(self, text: str) -> None:
        self.messages.append(text)


def test_marker_message_carries_sorted_metadata() -> None:
    marker = Marker("region_enter", 1.5, {"region": "r1", "passage": "p1", "layer": "decoding"})
    assert marker.message() == "region_enter passage=p1 region=r1 layer=decoding"


def test_marker_message_without_metadata_is_the_bare_label() -> None:
    assert Marker("session_start", 0.0).message() == "session_start"


def test_eyelink_sink_sends_the_full_message() -> None:
    tracker = _RecordingTracker()
    sink = EyeLinkMarkerSink(tracker)
    sink.send(Marker("word_enter", 2.0, {"passage": "p1", "word": 12}))
    assert tracker.messages == ["word_enter passage=p1 word=12"]
    assert sink.markers[0].label == "word_enter"


def test_marker_message_sanitises_whitespace_and_equals() -> None:
    marker = Marker("region_enter", 1.0, {"region": "critical spillover=2", "passage": "p 1"})
    assert marker.message() == "region_enter passage=p_1 region=critical_spillover_2"


def test_eyelink_sink_caps_the_message_length() -> None:
    tracker = _RecordingTracker()
    sink = EyeLinkMarkerSink(tracker)
    sink.send(Marker("word_enter", 0.0, {"passage": "x" * 300}))
    assert len(tracker.messages[0]) == EYELINK_MESSAGE_LIMIT
    # The in-memory copy keeps the full marker for auditing.
    assert len(sink.markers[0].meta["passage"]) == 300


def test_a_marker_carries_a_trigger_code_that_its_message_leaves_out() -> None:
    coded = Marker("passage_onset", 1.0, {"passage": "p1"}, code=10)
    assert coded.code == 10
    assert coded.message() == "passage_onset passage=p1"
    assert Marker("passage_onset", 1.0, {"passage": "p1"}).code is None
    assert [Marker("response", 0.0, code=code).code for code in (1, 255)] == [1, 255]


@pytest.mark.parametrize("code", [0, 256, -10, True, 10.0, "10"])
def test_a_marker_refuses_a_trigger_code_outside_one_byte(code: object) -> None:
    with pytest.raises(ValueError, match="trigger code must be an integer from 1 to 255"):
        Marker("passage_onset", 0.0, code=code)  # type: ignore[arg-type]


def test_a_marker_stores_a_numpy_code_as_a_plain_integer() -> None:
    np = pytest.importorskip("numpy")
    code = Marker("passage_onset", 0.0, code=np.int32(10)).code
    assert code == 10
    assert type(code) is int


def test_eyelink_sink_follows_a_coded_marker_with_a_trigger_message() -> None:
    tracker = _RecordingTracker()
    sink = EyeLinkMarkerSink(tracker)
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}, code=10))
    sink.send(Marker("word_enter", 0.1, {"passage": "p1", "word": 2}))
    # The code has a message of its own, so cutting a long marker never cuts it.
    sink.send(Marker("passage_offset", 2.0, {"passage": "x" * 300}, code=11))
    assert tracker.messages == [
        "passage_onset passage=p1",
        "TRIGGER 10",
        "word_enter passage=p1 word=2",
        f"passage_offset passage={'x' * 300}"[:EYELINK_MESSAGE_LIMIT],
        "TRIGGER 11",
    ]
    assert [marker.code for marker in sink.markers] == [10, None, 11]


def test_multi_sink_sends_each_marker_to_every_sink_in_order() -> None:
    from readsync.markers import MultiMarkerSink, NullMarkerSink

    calls: list[str] = []

    class _Named(NullMarkerSink):
        def __init__(self, name: str) -> None:
            super().__init__()
            self.name = name

        def send(self, marker: Marker) -> None:
            calls.append(self.name)
            super().send(marker)

    first, second = _Named("eyelink"), _Named("eeg")
    MultiMarkerSink(first, second).send(Marker("passage_onset", 0.0, {"passage": "p1"}))
    assert calls == ["eyelink", "eeg"]
    assert first.markers == second.markers
    with pytest.raises(ValueError):
        MultiMarkerSink()


def test_lsl_sink_opens_its_outlet_before_the_first_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from readsync.markers import LSLMarkerSink

    created: list[object] = []

    class _Outlet:
        def __init__(self, info: object) -> None:
            self.info = info
            self.samples: list[list[str]] = []
            created.append(self)

        def wait_for_consumers(self, timeout: float) -> bool:
            return timeout > 0

        def push_sample(self, sample: list[str]) -> None:
            self.samples.append(sample)

    fake = types.ModuleType("pylsl")
    fake.StreamInfo = lambda *args: args  # type: ignore[attr-defined]
    fake.StreamOutlet = _Outlet  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pylsl", fake)

    sink = LSLMarkerSink(stream_name="test-markers")
    assert len(created) == 1  # the stream exists before any marker is sent
    assert sink.wait_for_recorder(1.0)
    sink.send(Marker("passage_onset", 0.0, {"passage": "p1"}))
    assert created[0].samples == [["passage_onset passage=p1"]]  # type: ignore[attr-defined]


def test_multi_sink_accepts_only_sinks_that_can_receive_markers() -> None:
    from readsync.markers import MultiMarkerSink, NullMarkerSink

    for wrong in ("eeg", [NullMarkerSink()]):  # a name and a list of sinks
        with pytest.raises(TypeError, match="with a send method"):
            MultiMarkerSink(NullMarkerSink(), wrong)
    # A sink class that was never instantiated has a send that needs an instance.
    with pytest.raises(TypeError, match=r"the class NullMarkerSink\. Pass an instance"):
        MultiMarkerSink(NullMarkerSink(), NullMarkerSink)

    received: list[str] = []

    class _Port:
        """A sink used as a class, as a module for a parallel port might be."""

        @staticmethod
        def send(marker: Marker) -> None:
            received.append(marker.label)

    class _Recorder:
        @classmethod
        def send(cls, marker: Marker) -> None:
            received.append(marker.label.upper())

    class _Forwarding:
        """Forwards attribute lookups to another sink, as a wrapper may."""

        def __init__(self, target: NullMarkerSink) -> None:
            self._target = target

        def __getattr__(self, name: str) -> object:
            return getattr(self._target, name)

    target = NullMarkerSink()
    MultiMarkerSink(_Port, _Recorder, _Forwarding(target)).send(Marker("passage_onset", 0.0))
    assert received == ["passage_onset", "PASSAGE_ONSET"]
    assert [marker.label for marker in target.markers] == ["passage_onset"]


def test_lsl_sink_delivers_markers_through_a_real_outlet() -> None:
    pylsl = pytest.importorskip("pylsl")
    from readsync.markers import LSLMarkerSink
    from readsync.security import NetworkGuard

    # A unique name keeps runs on the same computer from finding each other's streams.
    name = f"readsync-test-{uuid.uuid4().hex}"
    sink = LSLMarkerSink(stream_name=name)
    assert not sink.wait_for_recorder(0.1)
    sink.send(Marker("passage_onset", 0.0, {"passage": "p0"}))  # before any recorder
    found = pylsl.resolve_byprop("source_id", name, timeout=5)
    assert found, "the marker stream could not be discovered on this computer"
    info = found[0]
    assert (info.name(), info.type(), info.channel_count()) == (name, "Markers", 1)
    assert info.nominal_srate() == pylsl.IRREGULAR_RATE
    assert info.channel_format() == pylsl.cf_string
    inlet = pylsl.StreamInlet(info)
    try:
        inlet.open_stream(timeout=5)
        assert sink.wait_for_recorder(5)
        marker = Marker("word_enter", 1.0, {"passage": "p1", "word": "\u00fc \u00e9"})
        # A session sends its markers under the guard. The strictest one blocks
        # every connection made through Python's sockets, loopback included.
        with NetworkGuard(allow_loopback=False):
            sink.send(marker)
        sample, _ = inlet.pull_sample(timeout=5)
        # The marker sent before the recorder connected was not delivered.
        assert sample == [marker.message()]
    finally:
        # Closing the inlet first keeps liblsl from trying to reconnect to the
        # outlet once the sink is gone.
        inlet.close_stream()
