"""Tests for tokenisation and word-level interest areas."""

from __future__ import annotations

import re

import pytest

from readsync.text import (
    FixedWidthLayout,
    Passage,
    Region,
    interest_areas,
    locate,
    region_at,
    regions_at,
    tokenise,
)


def test_tokenise_records_character_spans() -> None:
    words = tokenise("the cat sat")
    assert [w.text for w in words] == ["the", "cat", "sat"]
    assert (words[1].char_start, words[1].char_end) == (4, 7)
    assert [w.index for w in words] == [0, 1, 2]


def test_interest_areas_are_non_overlapping_on_a_line() -> None:
    layout = FixedWidthLayout(char_width=10, line_height=30, max_chars_per_line=80, x0=0, y0=0)
    words = tokenise("the cat sat")
    areas = interest_areas(words, layout)
    assert areas[0].x1 == 0 and areas[0].x2 == 30  # "the" is 3 chars * 10 px
    assert areas[1].x1 == 40  # after "the" (30) plus one space (10)
    # boxes on the same line do not overlap
    assert areas[0].x2 <= areas[1].x1


def test_interest_areas_wrap_to_new_line() -> None:
    layout = FixedWidthLayout(char_width=10, line_height=30, max_chars_per_line=7, x0=0, y0=0)
    words = tokenise("alpha beta gamma")
    areas = interest_areas(words, layout)
    # "alpha" (5) fits; "beta" would overflow 7-char line, so it wraps down
    assert areas[0].y1 == 0
    assert areas[1].y1 == 30


def test_locate_finds_the_word_under_a_point() -> None:
    layout = FixedWidthLayout(char_width=10, line_height=30, max_chars_per_line=80, x0=0, y0=0)
    passage = Passage(id="p", text="the cat sat")
    areas = interest_areas(passage.words, layout)
    found = locate(areas, 45, 10)  # inside "cat" (40..70)
    assert found is not None and found.word.text == "cat"
    assert locate(areas, 1000, 1000) is None


def test_a_word_longer_than_a_line_is_refused() -> None:
    with pytest.raises(ValueError, match="fit on a line"):
        interest_areas(
            tokenise("a supercalifragilistic word"), FixedWidthLayout(max_chars_per_line=10)
        )


def test_tokenise_marks_words_joined_by_a_no_break_space() -> None:
    # U+00A0 separates words, like any whitespace, but forbids a line break.
    assert [w.no_break_before for w in tokenise("10\u00a0km away")] == [False, True, False]
    assert [w.no_break_before for w in tokenise("a  b")] == [False, False]
    assert [w.no_break_before for w in tokenise("a\u00a0 b")] == [False, False]
    assert [w.text for w in tokenise("10\u202fkm")] == ["10", "km"]


def _rows(text: str, max_chars: int) -> list[int]:
    layout = FixedWidthLayout(
        char_width=10, line_height=30, max_chars_per_line=max_chars, x0=0, y0=0
    )
    return [area.y1 // 30 for area in interest_areas(tokenise(text), layout)]


def test_words_joined_by_a_no_break_space_wrap_together() -> None:
    assert _rows("abcdef 10\u00a0km away", 9) == [0, 1, 1, 2]
    assert _rows("abcdef 10 km away", 9) == [0, 0, 1, 1]


def test_a_no_break_run_longer_than_a_line_still_wraps() -> None:
    assert _rows("aaaa\u00a0bbbb\u00a0cccc", 9) == [0, 0, 1]


@pytest.mark.parametrize(
    ("text", "max_chars", "rows"),
    [
        ("abcd 1\u00a0km", 8, [0, 1, 1]),  # the run needs one cell more than is left
        ("abcde 10\u00a0000\u00a0km", 12, [0, 1, 1, 1]),  # a run of three words
        ("ab abcd\u00a0efgh", 9, [0, 1, 1]),  # a run exactly one line long
        ("ab aaaa\u00a0bbbb\u00a0cccc", 9, [0, 0, 1, 1]),  # longer than a line, starting mid-line
    ],
)
def test_no_break_runs_at_the_limits_of_a_line(text: str, max_chars: int, rows: list[int]) -> None:
    assert _rows(text, max_chars) == rows


def test_figure_and_narrow_no_break_spaces_join_words() -> None:
    words = tokenise("10\u2007000 and 10\u202fkm")
    assert [w.no_break_before for w in words] == [False, True, False, False, True]


@pytest.mark.parametrize(
    ("text", "code_point"),
    [
        ("Le cafe\u0301 noir", "U+0301"),  # a combining acute accent, as in NFD text
        ("co\u00adoperate", "U+00AD"),  # a soft hyphen
        ("a\u200bb", "U+200B"),  # a zero-width space
        ("日本", "U+65E5"),  # a wide character
        ("\uff21\uff22", "U+FF21"),  # a fullwidth letter
        ("a\ue000b", "U+E000"),  # a private-use character
        ("a\x07b", "U+0007"),  # a control character
    ],
)
def test_characters_that_do_not_take_one_cell_are_refused(text: str, code_point: str) -> None:
    with pytest.raises(ValueError, match=re.escape(code_point)):
        interest_areas(tokenise(text), FixedWidthLayout())


@pytest.mark.parametrize(
    ("text", "remedy"),
    [
        ("cafe\u0301", "Put the text in Unicode NFC form or remove the character."),
        ("co\u00adoperate", "Remove the character."),  # NFC leaves a soft hyphen in place
    ],
)
def test_the_error_suggests_nfc_only_where_nfc_would_help(text: str, remedy: str) -> None:
    with pytest.raises(ValueError, match=re.escape(f"line. {remedy}")):
        interest_areas(tokenise(text), FixedWidthLayout())


def test_regions_at_returns_every_region_containing_the_word() -> None:
    sentence = Region(id="s1", start=0, end=6, layer="syntax")
    target = Region(id="t1", start=2, end=3, layer="vocabulary")
    assert regions_at([sentence, target], 2) == [sentence, target]
    assert regions_at([sentence, target], 4) == [sentence]
    assert regions_at([sentence, target], 7) == []


def test_region_at_is_deprecated_because_it_returns_only_the_first_region() -> None:
    sentence = Region(id="s1", start=0, end=6, layer="syntax")
    target = Region(id="t1", start=2, end=3, layer="vocabulary")
    with pytest.warns(DeprecationWarning, match="regions_at") as caught:
        assert region_at([sentence, target], 2) == sentence
    # Python's default filters show a DeprecationWarning only when it is
    # attributed to the code that called the function.
    assert caught[0].filename == __file__
    with pytest.warns(DeprecationWarning):
        assert region_at([target], 4) is None
