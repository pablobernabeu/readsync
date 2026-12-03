"""PsychoPy presenter for running reading sessions on a real screen.

``PsychoPyPresenter`` implements the :class:`readsync.session.Presenter` protocol
over a PsychoPy window. Each word is drawn centred on its interest area, and the
reader advances with a keypress. The experimenter stops the session with Escape.

PsychoPy is large and platform-sensitive, so it is an optional dependency
(``pip install "readsync[present]"``) imported only when a window is opened.
This module therefore imports without PsychoPy or a display. The tests run the
presenter against a stand-in for PsychoPy and check what is drawn before each
flip and which keys end each screen. Drawing on a real display, where font
metrics and positions matter, has been run only through the example scripts.

PsychoPy pixel coordinates have their origin at the centre of
the window with the y axis pointing up, whereas interest areas use a top-left
origin with y pointing down. :meth:`_to_psychopy` converts between them. The
glyphs fill the interest areas only when the layout's ``char_width`` and
``line_height`` match the metrics of the monospaced font at the size drawn, so
set them from the font once per display. The defaults are a starting point.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .session import QuestionResponse, SessionAborted
from .stimuli import Question
from .text import FixedWidthLayout, InterestArea, Passage

__all__ = ["PsychoPyPresenter"]


class PsychoPyPresenter:
    """Present reading passages in a PsychoPy window.

    Parameters
    ----------
    size:
        Window size in PsychoPy's pixels. Interest areas are in this window's
        pixels, so with an eye-tracker the window must be full screen at the
        display's resolution, and the tracker's ``screen_size`` must be the
        same. Opening a window of any other size raises ``RuntimeError``. On a
        Retina display, PsychoPy's pixels are points, each two of the display's
        pixels wide. Full screen then needs the resolution that the display
        looks like in System Settings, and its native resolution is refused.
    fullscreen:
        Run full screen. Use ``False`` for development on a windowed display.
    font:
        A monospaced font, so word widths match the fixed-width layout.
    letter_height:
        The text height in pixels. When ``None``, it is 0.7 of the layout's line
        height. Use :meth:`check_layout` to confirm that the font's character
        width at this height matches the layout's ``char_width``.
    advance_keys:
        Keys that end a passage, as a tuple of PsychoPy key names. Defaults to
        the space bar. A string raises ``TypeError``, as for ``quit_keys``.
    quit_keys:
        Keys that stop the session during a passage, a prompt or a question by
        raising :class:`readsync.session.SessionAborted`. The session then
        closes as after any other error and raises it again for the script.
        Defaults to Escape. Keys pressed during calibration and the drift
        checks go to the tracker, and the presenter clears them before each
        screen, so they do not stop the session. A key that also advances or
        answers a question raises ``ValueError``. A string, such as
        ``("escape")`` without its comma, raises ``TypeError``, because each
        of its letters would be taken for a key.
    background, text_color:
        Colours, named or as PsychoPy colour values.
    monitor:
        The name of the PsychoPy monitor profile.

    Once the window is open, ``refresh_hz`` is the display's refresh rate as
    PsychoPy measured it, rounded to two decimals, or ``None`` when PsychoPy
    could not measure a stable rate.
    """

    def __init__(
        self,
        *,
        size: tuple[int, int] = (1920, 1080),
        fullscreen: bool = True,
        font: str = "Consolas",
        advance_keys: tuple[str, ...] = ("space",),
        quit_keys: tuple[str, ...] = ("escape",),
        background: str = "white",
        text_color: str = "black",
        monitor: str = "testMonitor",
        letter_height: float | None = None,
    ) -> None:
        self.size = size
        self.fullscreen = fullscreen
        self.font = font
        for name, keys in (("advance_keys", advance_keys), ("quit_keys", quit_keys)):
            if isinstance(keys, str):
                raise TypeError(f"{name} must be a tuple of key names, such as ({keys!r},)")
        clash = sorted(set(quit_keys) & {*advance_keys, "y", "n"})
        if clash:
            raise ValueError(
                f"{', '.join(clash)} cannot stop the session, because a quit key must "
                "not also advance a passage or answer a question"
            )
        self.advance_keys = advance_keys
        self.quit_keys = quit_keys
        self.background = background
        self.text_color = text_color
        self.monitor = monitor
        self.letter_height = letter_height
        self.refresh_hz: float | None = None
        self._psychopy_version: str | None = None
        self._dropped_at_start: int | None = None
        self._win: Any = None
        self._clock: Any = None
        self._keyboard: Any = None
        self._visual: Any = None
        self._stims: list[Any] = []
        # The presses already returned, or held when a screen began, keyed by
        # identity, because PsychoPy's key presses compare equal by name and
        # cannot be hashed.
        self._noted: dict[int, Any] = {}

    def _ensure_window(self) -> None:
        if self._win is not None:
            return
        try:
            import psychopy
            from psychopy import core, visual
            from psychopy.hardware import keyboard
        except ImportError as exc:
            raise RuntimeError(
                "PsychoPy is not installed. Install the 'present' extra "
                '(pip install "readsync[present]") to run on a screen.'
            ) from exc
        version = getattr(psychopy, "__version__", None)
        self._psychopy_version = version if isinstance(version, str) else None
        self._visual = visual
        self._win = visual.Window(
            size=list(self.size),
            units="pix",
            fullscr=self.fullscreen,
            color=self.background,
            monitor=self.monitor,
            allowGUI=not self.fullscreen,
            # The refresh rate is measured below, once the window has the right
            # size, so that PsychoPy measures it only once.
            checkTiming=False,
        )
        # On a Retina display, win.size counts the display's pixels, two to a
        # point, while PsychoPy draws a pix unit one point wide. The window is
        # therefore measured in the units that the words are drawn in.
        scale = 2 if self._win.useRetina else 1
        actual = tuple(int(round(v / scale)) for v in self._win.size)
        if actual != tuple(self.size):
            self._win.close()
            self._win = None
            raise RuntimeError(
                f"the window opened at {actual[0]}x{actual[1]} pixels, not the "
                f"requested {self.size[0]}x{self.size[1]}, so words would be drawn "
                "away from their interest areas. Set size to the display's resolution, "
                "which on a Retina display is the resolution it looks like, in points."
            )
        # The session polls the tracker once per frame, so the refresh rate
        # bounds the rate of the gaze in the log.
        rate = self._win.getActualFrameRate()
        self.refresh_hz = None if rate is None else round(float(rate), 2)
        # With checkTiming off, PsychoPy opens the window with a frame period
        # of 1/60 s. The period is set here from the rate just measured, and
        # stays 1/60 s when none was measured. As in PsychoPy, a flip more than
        # 1.2 periods after the previous one counts as a dropped frame.
        period = 1.0 / 60 if rate is None else 1.0 / float(rate)
        self._win.monitorFramePeriod = period
        self._win.refreshThreshold = 1.2 * period
        self._clock = core.Clock()
        self._keyboard = keyboard.Keyboard()

    def _to_psychopy(self, area: InterestArea) -> tuple[float, float]:
        """Convert an interest-area centre to PsychoPy pixel coordinates."""
        width, height = self.size
        cx = (area.x1 + area.x2) / 2
        cy = (area.y1 + area.y2) / 2
        return cx - width / 2, height / 2 - cy

    def start_passage(
        self, passage: Passage, areas: list[InterestArea]
    ) -> None:
        self._ensure_window()
        self._stims = [
            self._visual.TextStim(
                self._win,
                text=area.word.text,
                pos=self._to_psychopy(area),
                height=self._letter_height(area.y2 - area.y1),
                font=self.font,
                color=self.text_color,
                anchorHoriz="center",
                anchorVert="center",
            )
            for area in areas
        ]
        self._clear_keys()
        # Frame intervals are recorded during passages only, so that the time
        # between passages does not count as dropped frames.
        self._win.recordFrameIntervals = True
        self._dropped_at_start = int(self._win.nDroppedFrames)

    def tick(self) -> tuple[float, bool]:
        for stim in self._stims:
            stim.draw()
        self._win.flip()
        t = float(self._clock.getTime())
        return t, len(self._keys(self.advance_keys)) > 0

    def end_passage(self) -> None:
        self._stims = []
        if self._win is not None:
            self._win.recordFrameIntervals = False
            self._win.flip()

    def dropped_frames(self) -> int | None:
        """The frames dropped since :meth:`start_passage`, or ``None`` if unknown.

        PsychoPy counts a frame as dropped when it is flipped more than 1.2
        refresh periods after the previous one. Without a measured refresh
        rate, that period is a guess, so ``None`` is returned, as it is before
        the first passage.
        """
        if self._win is None or self.refresh_hz is None or self._dropped_at_start is None:
            return None
        return int(self._win.nDroppedFrames) - self._dropped_at_start

    def describe(self) -> dict[str, object]:
        """The settings the session records with its start.

        ``psychopy`` is PsychoPy's version and ``refresh_hz`` the measured
        refresh rate. Both are ``None`` until the window opens.
        """
        return {
            "presenter": "psychopy",
            "psychopy": self._psychopy_version,
            "size": list(self.size),
            "fullscreen": self.fullscreen,
            "refresh_hz": self.refresh_hz,
            "font": self.font,
            "letter_height": self.letter_height,
            "quit_keys": list(self.quit_keys),
        }

    def _clear_keys(self) -> None:
        """Discard the presses made before a new screen.

        PsychoPy keeps a press that is still held when its events are cleared
        and returns it once the key is released. The presses held now, such as
        the space bar that accepted a drift check, are noted first, so that
        their releases are not taken for new presses.
        """
        for key in self._keyboard.getKeys(waitRelease=False, clear=False):
            self._noted[id(key)] = key
        self._keyboard.clearEvents()

    def _keys(self, wanted: Sequence[str]) -> list[Any]:
        """The presses of the ``wanted`` keys since the last poll, earliest first.

        A key pressed and released between two polls counts too. Raises
        :class:`SessionAborted` when a quit key was pressed.
        """
        names = [*wanted, *self.quit_keys]
        keys: list[Any] = self._keyboard.getKeys(keyList=names, waitRelease=False)
        for key in keys:
            self._noted[id(key)] = key
        # Since 2024.1, PsychoPy's waitRelease=False leaves out a press whose
        # release arrived before the poll, such as a brief tap during a slow
        # frame. Released presses are therefore fetched too. A press noted
        # earlier comes back once more when its key is released, and is skipped.
        keys += [
            key
            for key in self._keyboard.getKeys(keyList=names, waitRelease=True)
            if self._noted.pop(id(key), None) is not key
        ]
        # Held presses are listed first, but a released tap can have come
        # before them.
        keys.sort(key=lambda key: key.tDown)
        for key in keys:
            if key.name in self.quit_keys:
                raise SessionAborted(f"the experimenter pressed {key.name} to stop the session")
        return keys

    def _letter_height(self, line_height: float) -> float:
        return self.letter_height if self.letter_height is not None else 0.7 * line_height

    def check_layout(self, layout: FixedWidthLayout, *, tolerance: float = 0.05) -> float:
        """Measure the drawn character width and compare it with the layout.

        Renders runs of a narrow and a wide letter in the presenter's font at its
        letter height and returns the mean width of one character in pixels.
        Raises ``ValueError`` when either width differs from ``layout.char_width``
        by more than ``tolerance`` as a fraction, because the words would then not
        fill their interest areas, or the font is not monospaced. Call it once
        per display before a session.
        """
        self._ensure_window()
        widths = []
        # A narrow and a wide letter: in a proportional font, or a fallback font
        # substituted for a missing one, their widths differ.
        for letter in ("i", "M"):
            sample = letter * 40
            stim = self._visual.TextStim(
                self._win,
                text=sample,
                font=self.font,
                height=self._letter_height(layout.line_height),
            )
            widths.append(float(stim.boundingBox[0]) / len(sample))
        for width in widths:
            if abs(width - layout.char_width) > tolerance * layout.char_width:
                raise ValueError(
                    f"{self.font} at this letter height draws characters "
                    f"{min(widths):.1f} to {max(widths):.1f} px wide, but the layout "
                    f"assumes {layout.char_width} px. Use a monospaced font, or adjust "
                    "letter_height or the layout's char_width."
                )
        return sum(widths) / len(widths)

    @property
    def window(self) -> Any:
        """The PsychoPy window, opened on first use.

        Pass it to an EyeLink calibration graphics environment so that
        calibration is drawn in the same window as the passages.
        """
        self._ensure_window()
        return self._win

    def now(self) -> float:
        """The session clock, which starts when the window opens."""
        self._ensure_window()
        return float(self._clock.getTime())

    def _text_screen(self, text: str, on_flip: Any = None) -> Any:
        """Draw a text screen, flip it on and return the stimulus.

        ``flip`` clears the back buffer, so callers redraw the returned stimulus
        before every further flip to keep the text on screen. ``on_flip`` is
        called at the flip that shows the text.
        """
        self._ensure_window()
        stim = self._visual.TextStim(
            self._win,
            text=text,
            font=self.font,
            color=self.text_color,
            wrapWidth=self.size[0] * 0.8,
        )
        stim.draw()
        if on_flip is not None:
            self._win.callOnFlip(on_flip)
        self._win.flip()
        self._clear_keys()
        return stim

    def show_prompt(self, text: str) -> float:
        """Show a question before its passage and wait for the advance key."""
        stim = self._text_screen(text)
        while not self._keys(self.advance_keys):
            stim.draw()
            self._win.flip()
        return float(self._clock.getTime())

    def ask(self, question: Question) -> QuestionResponse:
        """Present a yes/no question and collect the keyed response.

        ``Y`` answers yes and ``N`` no. The onset is the time just after the
        question was first flipped on screen. The keyboard's clock is reset at
        that flip, so the response time is the onset plus the key's own reaction
        time, with no wait for the next frame. Both are on the same session clock
        as the reading record.
        """
        self._ensure_window()
        stim = self._text_screen(
            f"{question.text}\n\nY = yes        N = no", on_flip=self._keyboard.clock.reset
        )
        onset = float(self._clock.getTime())
        while True:
            keys = self._keys(("y", "n"))
            if keys:
                key = keys[0]
                return QuestionResponse(
                    onset=onset,
                    response_time=onset + float(key.rt),
                    response=key.name == "y",
                )
            stim.draw()
            self._win.flip()

    def close(self) -> None:
        if self._win is not None:
            self._win.close()
            self._win = None
