"""Event markers for synchronising stimulus, eye-tracker and EEG.

To align a gaze or EEG record with what was on screen, the same event has to be
time-stamped in every stream. A marker is a short labelled message sent at a
known moment, for example when a passage appears or when the gaze enters a
region. ``MarkerSink`` is the interface. The sinks send markers to the
eye-tracker's data file, to a Lab Streaming Layer stream for the EEG recording,
to several sinks at once or, in development, to an in-memory list.

Co-registration toolboxes such as EYE-EEG align the eye-tracking and EEG
records on integer trigger codes that both records hold. A marker can carry
such a code, from 1 to 255, and by default the session gives one to each
passage onset and offset, prompt and response (see
:data:`DEFAULT_TRIGGER_CODES`).
``EyeLinkMarkerSink`` follows the marker's message with a ``TRIGGER <code>``
message, ``LSLCodeSink`` sends the code on a stream of integers and
``TTLMarkerSink`` sends it as a pulse on a parallel port.
"""

from __future__ import annotations

import inspect
import numbers
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "CODED_LABELS",
    "DEFAULT_TRIGGER_CODES",
    "TRIGGER_KEYWORD",
    "EyeLinkMarkerSink",
    "LSLCodeSink",
    "LSLMarkerSink",
    "Marker",
    "MarkerSink",
    "MultiMarkerSink",
    "NullMarkerSink",
    "TTLMarkerSink",
    "check_trigger_codes",
]

_UNSAFE = re.compile(r"[\s=]+")

# EyeLink data-file messages have a maximum length. pylink's documentation gives
# 130 characters and PsychoPy's SR Research plugin 128, so EyeLinkMarkerSink cuts
# messages at the lower figure. A longer message is truncated without warning,
# while the session log keeps the full marker. Lab Streaming Layer markers are
# sent in full.
EYELINK_MESSAGE_LIMIT = 128

# Marker fields that identify the event, written before the others.
_IDENTIFIERS = ("passage", "word", "region", "question")

# The word that starts the EyeLink message carrying a marker's trigger code.
# EYE-EEG's parseeyelink reads a code only from a message whose text starts with
# the keyword given as its third argument, so no time offset may precede it. It
# also leaves every message that contains the keyword out of its other
# messages, so the marker's own message is sent separately.
TRIGGER_KEYWORD = "TRIGGER"

# The marker labels to which a table of trigger codes can give a code. Word and
# region markers get none. They mark the first polled sample on a word, which may
# fall during a saccade, and analyses locked to fixations take the fixations from
# the tracker's data file. A pulse at every word would also hold up the display
# loop.
CODED_LABELS = ("passage_onset", "passage_offset", "prompt", "response")

# Read-only, so that no script can change the defaults of every later session.
DEFAULT_TRIGGER_CODES: Mapping[str, int] = MappingProxyType(
    {"passage_onset": 10, "passage_offset": 11, "prompt": 20, "response": 30}
)


def _check_code(code: object, name: str) -> int:
    """Return ``code`` as an ``int`` if it is an integer from 1 to 255, or raise ``ValueError``."""
    # A trigger line rests at 0 between pulses, and a parallel port has eight data
    # lines. True and False are integers to Python, and liblsl would send True as 1.
    # A code read with NumPy or pandas may be a NumPy integer, which is not an int.
    if (
        isinstance(code, bool)
        or not isinstance(code, numbers.Integral)
        or not 1 <= int(code) <= 255
    ):
        raise ValueError(f"{name} must be an integer from 1 to 255, got {code!r}")
    return int(code)


def check_trigger_codes(codes: Mapping[str, int]) -> dict[str, int]:
    """Return a checked copy of a table of trigger codes by marker label.

    Only the labels in :data:`CODED_LABELS` can have codes. Each code must be
    an integer from 1 to 255, and no two labels may share a code, so that a
    code names one kind of event. NumPy's integers count as integers, but
    ``True`` and ``False`` do not. A table that breaks these rules raises
    ``ValueError``, which names the label at fault, and anything other than a
    mapping raises ``TypeError``. An empty table is valid and gives no codes.
    The copy holds each code as an ``int``, in the order given.
    """
    if not isinstance(codes, Mapping):
        raise TypeError(
            f"trigger codes must be a mapping of marker labels to codes, got {codes!r}"
        )
    checked: dict[str, int] = {}
    labels: dict[int, str] = {}
    for label, code in codes.items():
        if label not in CODED_LABELS:
            allowed = ", ".join(CODED_LABELS[:-1]) + " and " + CODED_LABELS[-1]
            raise ValueError(
                f"{label!r} cannot have a trigger code. The labels that can are {allowed}."
            )
        checked[label] = _check_code(code, f"the trigger code of {label!r}")
        first = labels.setdefault(checked[label], label)
        if first != label:
            raise ValueError(
                f"{first!r} and {label!r} share the trigger code {checked[label]}, "
                "so the code would not tell their events apart"
            )
    return checked


def _token(value: Any) -> str:
    """One whitespace- and ``=``-free token for the ``key=value`` message format."""
    return _UNSAFE.sub("_", str(value))


@dataclass(frozen=True)
class Marker:
    """A labelled event. ``t`` is seconds from session start, and ``meta`` carries
    structured detail such as the passage id, the word index or the region id
    and its layer. ``code`` is the event's trigger code, an integer from 1 to
    255, or ``None`` for an event without one. Any other value raises
    ``ValueError``. A NumPy integer is stored as an ``int``. :meth:`message`
    leaves the code out, and the sinks that carry codes send each one apart
    from the message."""

    label: str
    t: float
    meta: dict[str, Any] = field(default_factory=dict)
    code: int | None = None

    def __post_init__(self) -> None:
        if self.code is not None:
            # PsychoPy's parallel port on Windows passes the code to C without
            # declaring its type, and ctypes refuses a NumPy integer there.
            object.__setattr__(self, "code", _check_code(self.code, "a marker's trigger code"))

    def message(self) -> str:
        """The marker as one line for a hardware stream.

        The label is followed by the metadata as ``key=value`` pairs, the
        identifiers first (passage, word, region, question) and the rest in
        alphabetical order, for example
        ``region_enter passage=p1 region=r1 layer=decoding``. Putting the
        identifiers first means that a message cut to a length limit loses the
        least important fields. Whitespace and ``=`` inside the label, keys or
        values are replaced with ``_``, so a study-supplied id cannot make the
        line unparseable, and the stimulus loader refuses such ids at load.
        """
        order = {key: rank for rank, key in enumerate(_IDENTIFIERS)}
        fields = sorted(self.meta.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))
        detail = " ".join(f"{_token(k)}={_token(v)}" for k, v in fields)
        return f"{_token(self.label)} {detail}".strip()


@runtime_checkable
class MarkerSink(Protocol):
    """Receives each marker as the session emits it.

    ``send`` is called as soon as an event is known. Passage, word and region
    markers are sent from the display loop, just after the frame on which the
    event was detected. ``prompt`` and ``response`` markers are sent just after
    the presenter returns from showing the prompt or taking the answer. The
    session waits for ``send`` to return, so it should return quickly, and an
    exception from it stops the session. ``TTLMarkerSink`` returns only once
    its pulse has ended. :meth:`Marker.message` gives the one-line form that
    ``EyeLinkMarkerSink`` and ``LSLMarkerSink`` send, and ``Marker.code`` holds
    the event's trigger code, if it has one.
    """

    def send(self, marker: Marker) -> None: ...


def _check_sink(sink: object, name: str) -> None:
    """Raise ``TypeError`` unless ``sink`` can receive markers through ``send``.

    A class is accepted only when its ``send`` is a static or class method,
    which needs no instance. Any other class was most likely passed without
    being instantiated, and an ordinary ``send`` method would then fail at the
    first marker.
    """
    # isinstance(sink, MarkerSink) would accept every class, and from Python
    # 3.12 it refuses an object that provides send through __getattr__, such as
    # a wrapper that forwards to another sink.
    if not callable(getattr(sink, "send", None)):
        raise TypeError(f"{name} must be a marker sink with a send method, got {sink!r}")
    if isinstance(sink, type) and not isinstance(
        inspect.getattr_static(sink, "send", None), (staticmethod, classmethod)
    ):
        raise TypeError(
            f"{name} must be a marker sink, got the class {sink.__qualname__}. Pass an "
            "instance, or make its send method a static or class method."
        )


class NullMarkerSink:
    """Records markers in memory. Used for development and tests, and as the
    fallback when no hardware marker channel is configured."""

    def __init__(self) -> None:
        self.markers: list[Marker] = []

    def send(self, marker: Marker) -> None:
        self.markers.append(marker)


class LSLMarkerSink:
    """Send markers on a Lab Streaming Layer outlet for EEG co-registration.

    Lab Streaming Layer carries the marker stream over the local network to a
    recorder that saves it alongside the EEG. The outlet is created when the
    sink is constructed, so the stream can be selected in the recorder before
    the session starts, and :meth:`wait_for_recorder` confirms that one has
    connected. Markers pushed before a recorder connects are not delivered.
    The sink keeps working under ``NetworkGuard`` because ``pylsl`` binds the
    native ``liblsl`` library, whose sockets bypass the Python socket layer
    that the guard patches. ``pylsl`` is imported only when a sink is created,
    so this module imports without it. The stream carries each marker's text,
    as :meth:`Marker.message` gives it, and :class:`LSLCodeSink` sends the
    trigger codes on a stream of their own.
    """

    # A class attribute, so that LSLCodeSink opens the same kind of stream for
    # integers.
    _channel_format = "string"

    def __init__(self, *, stream_name: str = "readsync-markers") -> None:
        self.stream_name = stream_name
        try:
            from pylsl import StreamInfo, StreamOutlet
        except ImportError as exc:
            raise RuntimeError(
                "pylsl is not installed. Install the 'lsl' extra to send EEG "
                "markers, or use NullMarkerSink."
            ) from exc
        info = StreamInfo(stream_name, "Markers", 1, 0, self._channel_format, stream_name)
        self._outlet: Any = StreamOutlet(info)

    def wait_for_recorder(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for a recorder to connect.

        Returns whether one is connected. Call it before the session starts, so
        the first markers are not lost.
        """
        return bool(self._outlet.wait_for_consumers(timeout))

    def send(self, marker: Marker) -> None:
        self._outlet.push_sample([marker.message()])


class LSLCodeSink(LSLMarkerSink):
    """Send the trigger codes of coded markers on a Lab Streaming Layer stream.

    The stream, named ``readsync-codes`` by default, carries one ``int32``
    sample for each marker that has a trigger code and nothing for the others,
    so an EEG recorded through Lab Streaming Layer holds the same codes as the
    EyeLink's ``TRIGGER`` messages. Use it beside :class:`LSLMarkerSink`, whose
    stream keeps each marker's text, and call :meth:`wait_for_recorder` on
    both. EEGLAB's XDF importer turns every marker stream into events, and
    EYE-EEG reads every run of digits in a text event as a code, so leave the
    text stream out of an EEGLAB import by naming it in ``exclude_markerstreams``.
    """

    _channel_format = "int32"

    def __init__(self, *, stream_name: str = "readsync-codes") -> None:
        super().__init__(stream_name=stream_name)

    def send(self, marker: Marker) -> None:
        if marker.code is not None:
            self._outlet.push_sample([marker.code])


def _wait_until(deadline: float) -> None:
    """Wait until ``time.perf_counter()`` reaches ``deadline``."""
    # time.sleep can return later than asked, by an amount that Python's
    # documentation leaves open, and a pulse lasts only a few milliseconds.
    while time.perf_counter() < deadline:
        pass


def _check_pulse(pulse_s: object) -> float:
    """Return ``pulse_s`` as a ``float`` if ``0 < pulse_s < 1``, or raise ``ValueError``."""
    # A pulse of a second or more would stop the display for as long at every
    # coded marker, and such a value is most likely a number of milliseconds. A
    # duration read with NumPy may be a float32, which is not a float.
    if not isinstance(pulse_s, numbers.Real) or not 0 < float(pulse_s) < 1:
        raise ValueError(
            "pulse_s must be a duration in seconds, greater than 0 and less than 1, "
            f"got {pulse_s!r}"
        )
    return float(pulse_s)


class TTLMarkerSink:
    """Send the trigger code of each coded marker as a pulse on a parallel port.

    ``port`` is anything with a ``setData(int)`` method that sets the port's
    eight data lines, such as ``psychopy.parallel.ParallelPort``. The sink sets
    the lines to 0 when it is created, so they start at rest and a port that
    cannot be written fails before the session starts. For each marker with a
    code, the sink waits until the lines have rested at 0 for at least
    ``pulse_s`` seconds, sets them to the code, holds them for at least
    ``pulse_s`` and sets them back to 0, even when setting the code fails or the
    wait is interrupted. A marker without a code sends nothing.

    The sink waits in the session's thread, so each coded marker holds up the
    display loop for at least ``pulse_s``, and for up to twice as long when it
    comes less than ``pulse_s`` after the previous pulse ended. In a
    :class:`MultiMarkerSink`, it must come last, after the EyeLink sink, or its
    wait would delay the sinks after it. A pulse must last long enough for the
    slowest device that records the lines to sample it, and the default of
    10 ms spans two sampling intervals of EEG recorded at 200 Hz. ``pulse_s``
    must be greater than 0 and less than 1, and any other value raises
    ``ValueError``. A port without ``setData`` raises ``TypeError``.

    The sink has been tested against a stand-in port only, and its pulse
    timing on hardware has not been measured.
    """

    def __init__(self, port: Any, *, pulse_s: float = 0.01) -> None:
        if not callable(getattr(port, "setData", None)):
            raise TypeError(
                "port must have a setData method, as psychopy.parallel.ParallelPort "
                f"has, got {port!r}"
            )
        self._pulse_s = _check_pulse(pulse_s)
        self._port = port
        port.setData(0)
        self._ready_at = time.perf_counter() + self._pulse_s

    @property
    def pulse_s(self) -> float:
        """The shortest time, in seconds, for which each code and each rest is held."""
        return self._pulse_s

    def send(self, marker: Marker) -> None:
        if marker.code is None:
            return
        _wait_until(self._ready_at)
        try:
            # Inside the try, so that the lines return to rest when the write
            # fails or is interrupted after it has changed them.
            self._port.setData(marker.code)
            _wait_until(time.perf_counter() + self._pulse_s)
        finally:
            self._port.setData(0)
            self._ready_at = time.perf_counter() + self._pulse_s


class EyeLinkMarkerSink:
    """Route markers into the EyeLink data file for eye-record synchronisation.

    The EyeLink stamps a message on the same clock as its gaze samples, so sending
    each marker as a message aligns on-screen events with the eye movements in
    the data file. The sink wraps anything with a ``send_message`` method, so it
    needs no hardware to import or test. Markers are also kept in memory for
    cross-checking against the data file. Messages are capped at
    :data:`EYELINK_MESSAGE_LIMIT` characters, and the in-memory copy keeps the
    full marker. A marker with a trigger code is followed by a second message
    that holds :data:`TRIGGER_KEYWORD` and the code, such as ``TRIGGER 10``,
    which EYE-EEG's ``parseeyelink`` reads when it is given that keyword.
    """

    def __init__(self, tracker: Any) -> None:
        self._tracker = tracker
        self.markers: list[Marker] = []

    def send(self, marker: Marker) -> None:
        self.markers.append(marker)
        self._tracker.send_message(marker.message()[:EYELINK_MESSAGE_LIMIT])
        if marker.code is not None:
            self._tracker.send_message(f"{TRIGGER_KEYWORD} {marker.code}")


def _holds(sink: object, kind: type) -> bool:
    """Whether ``sink`` is a ``kind``, or a ``MultiMarkerSink`` that holds one at any depth."""
    if isinstance(sink, kind):
        return True
    return isinstance(sink, MultiMarkerSink) and any(_holds(inner, kind) for inner in sink.sinks)


class MultiMarkerSink:
    """Send each marker to several sinks, in the order given.

    The session takes one sink, so this is how the same marker reaches the
    eye-tracker's data file and the EEG stream, for example
    ``MultiMarkerSink(EyeLinkMarkerSink(tracker), LSLMarkerSink())``. The sinks
    are called one after another, so each later sink receives the marker
    slightly later. Put the stream whose timing matters most first. Anything
    without a ``send`` method, and a sink class whose ``send`` is not a static
    or class method, raises ``TypeError`` here, before a session starts.

    A :class:`TTLMarkerSink` must nonetheless come last, on its own or inside
    another ``MultiMarkerSink``. It returns only once its pulse has ended, so
    every later sink would receive each coded marker at least a pulse later, a
    constant delay that EYE-EEG's synchronisation cannot correct. One placed
    earlier raises ``ValueError``.
    """

    def __init__(self, *sinks: MarkerSink) -> None:
        if not sinks:
            raise ValueError("MultiMarkerSink needs at least one sink")
        for sink in sinks:
            _check_sink(sink, "each sink")
        if any(_holds(sink, TTLMarkerSink) for sink in sinks[:-1]):
            raise ValueError(
                "a TTLMarkerSink must be the last sink, because the sinks after it "
                "would receive each coded marker only once its pulse had ended"
            )
        self.sinks: tuple[MarkerSink, ...] = sinks

    def send(self, marker: Marker) -> None:
        for sink in self.sinks:
            sink.send(marker)
