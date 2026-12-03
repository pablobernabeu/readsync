"""A minimal stand-in for the parts of PsychoPy that the presenter uses.

It records draws and flips, so tests can check what would be on screen at each
flip without a display. Its keyboard returns scripted key presses, filtered by
key list as PsychoPy's are.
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

    def callOnFlip(self, function: Any) -> None:
        self._on_flip.append(function)

    def flip(self) -> None:
        for function in self._on_flip:
            function()
        self._on_flip = []
        self.events.append("flip")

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
    def __init__(self, name: str, rt: float) -> None:
        self.name = name
        self.rt = rt


class Keyboard:
    def __init__(self) -> None:
        self.clock = Clock()
        self.script: list[list[KeyPress]] = []

    def clearEvents(self) -> None:
        return None

    def getKeys(
        self, keyList: list[str] | None = None, waitRelease: bool = True
    ) -> list[KeyPress]:
        """Return the next scripted presses that are in ``keyList``, as PsychoPy does.

        A poll after the script has run out fails the test: a presenter waiting
        for a key that the list filters out would otherwise poll indefinitely.
        """
        if not self.script:
            raise AssertionError("the presenter polled after the scripted key presses ran out")
        presses = self.script.pop(0)
        return [press for press in presses if not keyList or press.name in keyList]


def install(
    monkeypatch: Any, *, actual_size: tuple[int, int] | None = None, retina: bool = False
) -> None:
    """Put the fake modules in ``sys.modules`` for the duration of a test.

    ``actual_size`` is the size the window reports, whatever size was asked
    for, and ``retina`` opens windows as on a Mac with a Retina display.
    """
    psychopy = types.ModuleType("psychopy")
    core = types.ModuleType("psychopy.core")
    core.Clock = Clock  # type: ignore[attr-defined]
    visual = types.ModuleType("psychopy.visual")
    visual.Window = lambda **kw: Window(  # type: ignore[attr-defined]
        actual=actual_size, retina=retina, **kw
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
