"""A minimal stand-in for the parts of PsychoPy that the presenter uses.

It records draws and flips, so tests can check what would be on screen at each
flip without a display. Its keyboard receives scripted presses and releases and
returns them as PsychoPy 2024.1 and later do.
"""

from __future__ import annotations

import sys
import types
from typing import Any


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def getTime(self) -> float:
        return self.now

    def reset(self) -> None:
        self.now = 0.0


class Window:
    def __init__(
        self,
        *,
        size: list[int],
        actual: tuple[int, int] | None = None,
        retina: bool = False,
        frame_rate: float | None = 60.0,
        checkTiming: bool = True,
        **_: Any,
    ) -> None:
        # As in PsychoPy, a window on a Retina display reports its size in the
        # display's pixels, two per point.
        self.useRetina = retina
        scale = 2 if retina else 1
        self.size = list(actual) if actual is not None else [scale * v for v in size]
        self.events: list[str] = []
        self._on_flip: list[Any] = []
        self.closed = False
        # The rate that getActualFrameRate measures, None when it finds none,
        # and the frame intervals that the flips take while they are recorded.
        self.frame_rate = frame_rate
        self.measurements = 0
        self.intervals: list[float] = []
        self.frameIntervals: list[float] = []
        self.nDroppedFrames = 0
        self._record = False
        self._just_turned_on = False
        # PsychoPy's Window measures the rate as it opens when checkTiming is
        # set, and otherwise keeps these values.
        self.refreshThreshold = 1.0
        self.monitorFramePeriod = 0.0
        if checkTiming:
            rate = self.getActualFrameRate()
            self.monitorFramePeriod = 1.0 / 60 if rate is None else 1.0 / rate
            self.refreshThreshold = 1.2 * self.monitorFramePeriod

    def getActualFrameRate(self) -> float | None:
        self.measurements += 1
        return self.frame_rate

    @property
    def recordFrameIntervals(self) -> bool:
        return self._record

    @recordFrameIntervals.setter
    def recordFrameIntervals(self, value: bool) -> None:
        # As in PsychoPy, the flip after recording is turned on starts the
        # timing and is not counted.
        self._just_turned_on = not self._record and value
        self._record = value

    def callOnFlip(self, function: Any) -> None:
        self._on_flip.append(function)

    def flip(self) -> None:
        for function in self._on_flip:
            function()
        self._on_flip = []
        self.events.append("flip")
        if not self._record:
            return
        if self._just_turned_on:
            self._just_turned_on = False
            return
        interval = self.intervals.pop(0) if self.intervals else self.monitorFramePeriod
        self.frameIntervals.append(interval)
        if interval > self.refreshThreshold:
            self.nDroppedFrames += 1

    def close(self) -> None:
        self.closed = True


class TextStim:
    advance_per_height = 0.6

    def __init__(self, win: Window, *, text: str, height: float = 20.0, **_: Any) -> None:
        self.win = win
        self.text = text
        self.boundingBox = (len(text) * height * self.advance_per_height, height)

    def draw(self) -> None:
        self.win.events.append(f"draw:{self.text}")


class KeyPress:
    """A key press, whose ``duration`` stays ``None`` until the key is released."""

    def __init__(self, name: str, rt: float, duration: float | None = None) -> None:
        self.name = name
        self.rt = rt
        self.tDown = rt
        self.duration = duration


class Release:
    """The release of an earlier press, for the script of the poll that receives it."""

    def __init__(self, press: KeyPress, duration: float) -> None:
        self.press = press
        self.duration = duration


class Keyboard:
    def __init__(self) -> None:
        self.clock = Clock()
        # What arrives before each of the presenter's polls. A press scripted
        # with a duration was released before the poll.
        self.script: list[list[KeyPress | Release]] = []
        # The presses received and not yet returned, as in PsychoPy.
        self.responses: list[KeyPress] = []

    def clearEvents(self) -> None:
        self.responses = []

    def getKeys(
        self, keyList: list[str] | None = None, waitRelease: bool = True, clear: bool = True
    ) -> list[KeyPress]:
        """Return the presses received that are in ``keyList``, as PsychoPy does.

        The presenter's poll, which asks with ``waitRelease=False`` and clears,
        first receives the next entry of the script. As in PsychoPy, a release
        sets the press's duration and the same object is received again.
        ``waitRelease=False`` returns only presses whose key is still down, and
        ``waitRelease=True`` only released ones. With ``clear``, the presses
        returned are no longer kept.

        A poll after the script has run out fails the test: a presenter waiting
        for a key that the list filters out would otherwise poll indefinitely.
        """
        if clear and not waitRelease:
            if not self.script:
                raise AssertionError("the presenter polled after the scripted key presses ran out")
            for event in self.script.pop(0):
                if isinstance(event, Release):
                    event.press.duration = event.duration
                    event = event.press
                self.responses.append(event)
        keys: list[KeyPress] = []
        for press in self.responses:
            if (
                (press.duration is not None) == waitRelease
                and (not keyList or press.name in keyList)
                and all(press is not key for key in keys)
            ):
                keys.append(press)
        if clear:
            self.responses = [p for p in self.responses if all(p is not key for key in keys)]
        return keys


def install(
    monkeypatch: Any,
    *,
    actual_size: tuple[int, int] | None = None,
    retina: bool = False,
    frame_rate: float | None = 60.0,
) -> None:
    """Put the fake modules in ``sys.modules`` for the duration of a test.

    ``actual_size`` is the size the window reports, whatever size was asked
    for, and ``retina`` opens windows as on a Mac with a Retina display.
    ``frame_rate`` is the refresh rate that windows measure, or ``None`` for a
    display whose rate PsychoPy cannot measure.
    """
    psychopy = types.ModuleType("psychopy")
    psychopy.__version__ = "2026.2.5"  # type: ignore[attr-defined]
    core = types.ModuleType("psychopy.core")
    core.Clock = Clock  # type: ignore[attr-defined]
    visual = types.ModuleType("psychopy.visual")
    visual.Window = lambda **kw: Window(  # type: ignore[attr-defined]
        actual=actual_size, retina=retina, frame_rate=frame_rate, **kw
    )
    visual.TextStim = TextStim  # type: ignore[attr-defined]
    hardware = types.ModuleType("psychopy.hardware")
    keyboard = types.ModuleType("psychopy.hardware.keyboard")
    keyboard.Keyboard = Keyboard  # type: ignore[attr-defined]
    psychopy.core = core  # type: ignore[attr-defined]
    psychopy.visual = visual  # type: ignore[attr-defined]
    psychopy.hardware = hardware  # type: ignore[attr-defined]
    hardware.keyboard = keyboard  # type: ignore[attr-defined]
    for name, module in {
        "psychopy": psychopy,
        "psychopy.core": core,
        "psychopy.visual": visual,
        "psychopy.hardware": hardware,
        "psychopy.hardware.keyboard": keyboard,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
