"""Tests for the PsychoPy presenter that do not need a display.

They run the presenter against a stand-in for PsychoPy (tests/_fake_psychopy.py),
which records what is drawn before each flip and returns key presses and
releases as PsychoPy does. Drawing on a real display, where font metrics and
positions matter, has been run only through the example scripts.
"""

from __future__ import annotations

import json
import runpy
import sys
import warnings
from pathlib import Path
from typing import Any

import pytest

from readsync.presenters import PsychoPyPresenter
from readsync.text import InterestArea, Passage, Word


def test_constructs_without_psychopy() -> None:
    presenter = PsychoPyPresenter(size=(1000, 800), fullscreen=False)
    assert presenter.size == (1000, 800)


def test_coordinate_conversion_flips_and_centres() -> None:
    presenter = PsychoPyPresenter(size=(1000, 800))
    word = Word(text="x", index=0, char_start=0, char_end=1)
    area = InterestArea(word=word, x1=400, y1=300, x2=420, y2=340)  # centre (410, 320)
    px, py = presenter._to_psychopy(area)
    assert px == 410 - 500  # x: centre origin
    assert py == 400 - 320  # y: flipped about the middle


def test_start_passage_without_psychopy_raises_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "psychopy", None)  # makes `import psychopy` fail
    presenter = PsychoPyPresenter(fullscreen=False)
    with pytest.raises(RuntimeError, match="PsychoPy is not installed"):
        presenter.start_passage(Passage(id="p", text="hello world"), [])


def test_a_window_of_another_size_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch, actual_size=(2560, 1440))
    presenter = PsychoPyPresenter(size=(1920, 1080))
    with pytest.raises(RuntimeError, match="2560x1440"):
        presenter.start_passage(Passage(id="p", text="hello"), [])


def test_a_window_on_a_retina_display_is_measured_in_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_psychopy

    # PsychoPy reports the window at 2560x1440 display pixels and draws pix
    # units one point wide, so the window spans 1280x720 of the units the
    # words are drawn in.
    _fake_psychopy.install(monkeypatch, retina=True)
    presenter = PsychoPyPresenter(size=(1280, 720), fullscreen=False)
    presenter.start_passage(Passage(id="p", text="hello"), [])
    assert presenter._win.size == [2560, 1440]


def test_full_screen_at_a_retina_displays_native_resolution_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_psychopy

    # A display that looks like 1470x956 has 2940x1912 pixels.
    _fake_psychopy.install(monkeypatch, actual_size=(2940, 1912), retina=True)
    presenter = PsychoPyPresenter(size=(2940, 1912))
    with pytest.raises(RuntimeError, match="opened at 1470x956 .* in points"):
        presenter.start_passage(Passage(id="p", text="hello"), [])


def test_question_text_stays_drawn_on_every_flip(monkeypatch: pytest.MonkeyPatch) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    presenter._clock.now = 5.0
    presenter._keyboard.script = [[], [], [_fake_psychopy.KeyPress("n", 0.75)]]
    response = presenter.ask(Question(id="q", text="Was it red?", answer=False))
    events = presenter._win.events
    flips = [i for i, event in enumerate(events) if event == "flip"]
    assert flips and all(events[i - 1].startswith("draw:Was it red?") for i in flips)
    assert (response.onset, response.response_time, response.response) == (5.0, 5.75, False)


def test_check_layout_compares_the_drawn_width_with_the_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from readsync.text import FixedWidthLayout
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    # The fake font is 0.6 of the letter height wide: 0.7 * 40 * 0.6 = 16.8 px.
    assert presenter.check_layout(FixedWidthLayout(char_width=17, line_height=40)) == (
        pytest.approx(16.8)
    )
    with pytest.raises(ValueError, match="layout assumes 12 px"):
        presenter.check_layout(FixedWidthLayout(char_width=12, line_height=40))


def test_check_layout_detects_a_proportional_font(monkeypatch: pytest.MonkeyPatch) -> None:
    from readsync.text import FixedWidthLayout
    from tests import _fake_psychopy

    class _Proportional(_fake_psychopy.TextStim):
        def __init__(self, win: object, *, text: str, height: float = 20.0, **kw: object) -> None:
            super().__init__(win, text=text, height=height, **kw)  # type: ignore[arg-type]
            scale = 0.4 if text.startswith("i") else 0.8
            self.boundingBox = (len(text) * height * scale, height)

    _fake_psychopy.install(monkeypatch)
    import sys

    monkeypatch.setattr(sys.modules["psychopy.visual"], "TextStim", _Proportional)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    with pytest.raises(ValueError, match="monospaced"):
        presenter.check_layout(FixedWidthLayout(char_width=17, line_height=40))


def test_a_passage_is_redrawn_on_every_frame_until_an_advance_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from readsync.text import FixedWidthLayout, interest_areas, tokenise
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    passage = Passage(id="p", text="a cat")
    presenter.start_passage(passage, interest_areas(tokenise(passage.text), FixedWidthLayout()))
    # "n" is not an advance key, so only the space bar ends the passage.
    presenter._keyboard.script = [
        [], [_fake_psychopy.KeyPress("n", 0.1)], [_fake_psychopy.KeyPress("space", 0.2)]
    ]
    done = [presenter.tick()[1] for _ in range(3)]
    assert done == [False, False, True]
    assert presenter._win.events == ["draw:a", "draw:cat", "flip"] * 3
    presenter.end_passage()
    assert presenter._win.events[-1:] == ["flip"]  # a blank screen
    window = presenter._win
    presenter.close()
    assert window.closed and presenter._win is None


def test_a_prompt_stays_drawn_until_an_advance_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    presenter._keyboard.script = [
        [_fake_psychopy.KeyPress("y", 0.1)], [], [_fake_psychopy.KeyPress("space", 0.3)]
    ]
    presenter.show_prompt("Who left?")
    assert presenter._win.events == ["draw:Who left?", "flip"] * 3
    assert presenter._keyboard.script == []


def test_a_question_ignores_keys_other_than_y_and_n(monkeypatch: pytest.MonkeyPatch) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    presenter._keyboard.script = [
        [_fake_psychopy.KeyPress("x", 0.3)], [_fake_psychopy.KeyPress("y", 0.9)]
    ]
    response = presenter.ask(Question(id="q", text="Was it red?", answer=True))
    assert (response.response_time, response.response) == (0.9, True)


def test_the_refresh_rate_is_measured_once_when_the_window_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch, frame_rate=143.856)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    assert presenter.describe()["refresh_hz"] is None  # no window yet
    presenter._ensure_window()
    assert presenter._win.measurements == 1
    settings = presenter.describe()
    assert (settings["refresh_hz"], settings["psychopy"]) == (143.86, "2026.2.5")
    assert presenter._win.monitorFramePeriod == pytest.approx(1 / 143.856)
    # A flip more than 1.2 measured periods after the previous one is dropped.
    assert presenter._win.refreshThreshold == pytest.approx(1.2 / 143.856)


def test_dropped_frames_are_counted_per_passage(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch, frame_rate=60.0)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    assert presenter.dropped_frames() is None  # no window yet
    # The session opens the window before its first passage.
    presenter.now()
    assert presenter.dropped_frames() is None
    for intervals, dropped in (([1 / 60, 2.5 / 60, 1 / 60, 3 / 60], 2), ([5 / 60], 1)):
        presenter.start_passage(Passage(id="p", text="hello"), [])
        presenter._win.intervals = list(intervals)
        presenter._keyboard.script = [[] for _ in intervals] + [
            [_fake_psychopy.KeyPress("space", 0.1)]
        ]
        # The first flip of a passage starts the timing, so the time since the
        # previous passage is not counted.
        while not presenter.tick()[1]:
            pass
        assert presenter.dropped_frames() == dropped
        presenter.end_passage()
        assert not presenter._win.recordFrameIntervals


def test_an_unmeasured_refresh_rate_leaves_dropped_frames_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch, frame_rate=None)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter.start_passage(Passage(id="p", text="hello"), [])
    assert presenter.describe()["refresh_hz"] is None
    assert presenter.dropped_frames() is None
    # PsychoPy's own guess of 60 Hz still sets the threshold for its warnings.
    assert presenter._win.refreshThreshold == pytest.approx(1.2 / 60)


def _example_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, quit_at_poll: int | None = None
) -> Any:
    """The example's ``main``, run over the PsychoPy stand-in on a 120 Hz display.

    The reader presses the first key the presenter listens for at every tenth
    poll, and Escape at poll ``quit_at_poll``.
    """
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch, frame_rate=120.0)
    now = [0.0]

    class _Window(_fake_psychopy.Window):
        def flip(self) -> None:
            super().flip()
            now[0] += 1 / 120

    class _Clock(_fake_psychopy.Clock):
        def getTime(self) -> float:
            return now[0]

    class _Reader(_fake_psychopy.Keyboard):
        polls = 0

        def getKeys(
            self, keyList: list[str] | None = None, waitRelease: bool = True, clear: bool = True
        ) -> list[_fake_psychopy.KeyPress]:
            # Each press is held across the poll that returns it, and no key
            # is held when a screen begins.
            if waitRelease or not clear:
                return []
            self.polls += 1
            if self.polls == quit_at_poll:
                return [_fake_psychopy.KeyPress("escape", 0.5)]
            if not keyList or self.polls % 10:
                return []
            return [_fake_psychopy.KeyPress(keyList[0], 0.5)]

    visual = sys.modules["psychopy.visual"]
    monkeypatch.setattr(visual, "Window", lambda **kw: _Window(frame_rate=120.0, **kw))
    monkeypatch.setattr(sys.modules["psychopy.core"], "Clock", _Clock)
    monkeypatch.setattr(sys.modules["psychopy.hardware.keyboard"], "Keyboard", _Reader)
    monkeypatch.chdir(tmp_path)
    example = Path(__file__).resolve().parent.parent / "examples" / "run_session.py"
    return runpy.run_path(str(example), run_name="example")["main"]


def test_the_example_session_runs_on_a_display_faster_than_60_hz(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main = _example_main(monkeypatch, tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        main()
    assert "quality report at" in capsys.readouterr().out
    # NullTracker returns a sample at every frame, so none is lost.
    (report,) = (tmp_path / "export").glob("*.quality.json")
    assert json.loads(report.read_text(encoding="utf-8"))["sample_loss"] == 0.0


def test_the_example_exports_a_session_stopped_with_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _example_main(monkeypatch, tmp_path, quit_at_poll=25)()
    out = capsys.readouterr().out
    assert "stopped with Escape" in out and "quality report at" in out
    assert len(list((tmp_path / "export").glob("*-s1.csv"))) == 1


@pytest.mark.parametrize("screen", ["passage", "prompt", "question"])
def test_escape_stops_the_session_on_every_screen(
    screen: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.session import SessionAborted
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    presenter._keyboard.script = [[], [_fake_psychopy.KeyPress("escape", 0.4)]]
    with pytest.raises(SessionAborted, match="pressed escape"):
        if screen == "passage":
            presenter.start_passage(Passage(id="p", text="hello"), [])
            while True:
                presenter.tick()
        elif screen == "prompt":
            presenter.show_prompt("Who left?")
        else:
            presenter.ask(Question(id="q", text="Was it red?", answer=True))
    assert presenter._keyboard.script == []


def test_escape_in_the_same_poll_as_the_space_bar_stops_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from readsync.session import SessionAborted
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter.start_passage(Passage(id="p", text="hello"), [])
    presenter._keyboard.script = [
        [_fake_psychopy.KeyPress("space", 0.1), _fake_psychopy.KeyPress("escape", 0.11)]
    ]
    with pytest.raises(SessionAborted, match="pressed escape"):
        presenter.tick()


@pytest.mark.parametrize("screen", ["passage", "prompt", "question"])
def test_an_escape_pressed_before_a_screen_does_not_stop_it(
    screen: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    # The operator pressed Escape during the drift check and still holds it.
    presenter._keyboard.responses = [_fake_psychopy.KeyPress("escape", 0.1)]
    key = {"passage": "space", "prompt": "space", "question": "n"}[screen]
    presenter._keyboard.script = [[_fake_psychopy.KeyPress(key, 0.5)]]
    if screen == "passage":
        presenter.start_passage(Passage(id="p", text="hello"), [])
        assert presenter.tick()[1] is True
    elif screen == "prompt":
        presenter.show_prompt("Who left?")
    else:
        assert presenter.ask(Question(id="q", text="Was it red?", answer=True)).response is False
    assert presenter._keyboard.script == []


@pytest.mark.parametrize("screen", ["passage", "prompt", "question", "quit"])
def test_a_key_pressed_and_released_between_two_polls_counts(
    screen: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from readsync.session import SessionAborted
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    key = {"passage": "space", "prompt": "space", "question": "y", "quit": "escape"}[screen]
    presenter._keyboard.script = [[], [_fake_psychopy.KeyPress(key, 0.4, duration=0.03)]]
    if screen == "passage":
        presenter.start_passage(Passage(id="p", text="hello"), [])
        assert [presenter.tick()[1] for _ in range(2)] == [False, True]
    elif screen == "prompt":
        presenter.show_prompt("Who left?")
    elif screen == "question":
        response = presenter.ask(Question(id="q", text="Was it red?", answer=True))
        assert response.response is True
        assert response.response_time == pytest.approx(response.onset + 0.4)
    else:
        with pytest.raises(SessionAborted, match="pressed escape"):
            presenter.ask(Question(id="q", text="Was it red?", answer=True))
    assert presenter._keyboard.script == []


def test_a_press_is_counted_once_when_its_release_comes_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    held = _fake_psychopy.KeyPress("y", 0.4)
    presenter._keyboard.script = [[held]]
    assert presenter.ask(Question(id="q1", text="Red?", answer=True)).response is True
    # Y is released once the next question is shown.
    presenter._keyboard.script = [
        [_fake_psychopy.Release(held, 0.5)], [_fake_psychopy.KeyPress("n", 0.6)]
    ]
    assert presenter.ask(Question(id="q2", text="Blue?", answer=True)).response is False
    assert presenter._keyboard.script == []


def test_the_release_of_a_key_held_when_a_passage_begins_is_not_a_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    # The space bar that accepted the drift check is still held when the
    # passage begins. The calibration graphics received the press and left it.
    held = _fake_psychopy.KeyPress("space", 0.1)
    presenter._keyboard.responses = [held]
    presenter.start_passage(Passage(id="p", text="hello"), [])
    presenter._keyboard.script = [
        [], [_fake_psychopy.Release(held, 0.4)], [], [_fake_psychopy.KeyPress("space", 2.0)]
    ]
    assert [presenter.tick()[1] for _ in range(4)] == [False, False, False, True]


def test_the_release_of_a_key_held_since_the_passage_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    # Y was pressed during the passage, where it does nothing, and is released
    # once the question is shown.
    held = _fake_psychopy.KeyPress("y", 3.0)
    presenter._keyboard.responses = [held]
    presenter._keyboard.script = [
        [_fake_psychopy.Release(held, 0.8)], [_fake_psychopy.KeyPress("n", 2.5)]
    ]
    response = presenter.ask(Question(id="q", text="Was it red?", answer=True))
    assert (response.response, response.response_time) == (False, 2.5)


def test_the_earliest_press_in_a_poll_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    from readsync.stimuli import Question
    from tests import _fake_psychopy

    _fake_psychopy.install(monkeypatch)
    presenter = PsychoPyPresenter(size=(800, 600), fullscreen=False)
    presenter._ensure_window()
    # N was tapped and released, then Y pressed, between the same two polls.
    presenter._keyboard.script = [
        [_fake_psychopy.KeyPress("n", 0.5, duration=0.02), _fake_psychopy.KeyPress("y", 0.53)]
    ]
    response = presenter.ask(Question(id="q", text="Was it red?", answer=True))
    assert (response.response, response.response_time) == (False, 0.5)


@pytest.mark.parametrize("key", ["space", "y", "n"])
def test_a_quit_key_cannot_also_advance_or_answer(key: str) -> None:
    with pytest.raises(ValueError, match=f"{key} cannot stop the session"):
        PsychoPyPresenter(quit_keys=("escape", key))


def test_a_string_of_keys_is_refused() -> None:
    # ("escape") without its comma is a string, whose letters would be keys.
    with pytest.raises(TypeError, match=r"quit_keys must be a tuple .* \('escape',\)"):
        PsychoPyPresenter(quit_keys="escape")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match=r"advance_keys must be a tuple .* \('space',\)"):
        PsychoPyPresenter(advance_keys="space")  # type: ignore[arg-type]


def test_describe_records_the_quit_keys() -> None:
    assert PsychoPyPresenter(quit_keys=("q",)).describe()["quit_keys"] == ["q"]
    assert PsychoPyPresenter().describe()["quit_keys"] == ["escape"]
