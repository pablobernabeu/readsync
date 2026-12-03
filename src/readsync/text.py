"""Reading stimuli and word-level interest areas.

Reading research measures eye movements on individual words and short regions,
so a stimulus is a sequence of words, each with a character span in the text and
a bounding box on the screen. Those boxes are the interest areas to which gaze
is assigned. This module derives them deterministically from a fixed-width
layout. Monospaced fonts are common in eye-movement studies of reading in Latin
script (Rayner et al., 2010, https://doi.org/10.3758/PBR.17.6.834).
With every letter the same width, a word's position and extent follow from its
character span.

Coordinates are screen pixels with the origin at the top-left of the screen and
y pointing down. ``FixedWidthLayout.x0`` and ``y0`` place the text block.
"""

from __future__ import annotations

import re
import unicodedata
import warnings
from dataclasses import dataclass, field

__all__ = [
    "Word",
    "InterestArea",
    "FixedWidthLayout",
    "Passage",
    "Region",
    "region_at",
    "regions_at",
    "tokenise",
    "interest_areas",
    "locate",
]

_WORD_RE = re.compile(r"\S+")
# The no-break, figure and narrow no-break spaces: whitespace at which a line
# may not break.
_NO_BREAK = frozenset("\u00a0\u2007\u202f")


@dataclass(frozen=True)
class Word:
    """A whitespace-delimited token with its character span in the source text.

    ``no_break_before`` is true when only no-break spaces separate the word
    from the one before, as in "10 km" written with a no-break space. The
    layout keeps a run of words joined this way on one line, unless the whole
    run is longer than a line, in which case it wraps word by word.
    """

    text: str
    index: int
    char_start: int
    char_end: int
    no_break_before: bool = False


@dataclass(frozen=True)
class Region:
    """A span of words labelled with the component of reading it is designed to tap.

    Reading designs manipulate multi-word regions as well as single words. A
    region is designed to tap one component of reading, and a matched
    comparison region controls for length and position. ``start`` and ``end``
    are word indices into the passage, with ``end`` exclusive. ``layer`` names
    the component, as free text agreed per study (the bundled controlled sets
    use ``vocabulary`` and ``decoding``). ``role`` is ``"target"``, the
    default, or ``"comparison"``, which marks a region matched to a target
    region. The stimulus loader refuses any other role.
    """

    id: str
    start: int
    end: int
    layer: str
    role: str = "target"

    def contains_word(self, word_index: int) -> bool:
        return self.start <= word_index < self.end


def regions_at(regions: list[Region], word_index: int) -> list[Region]:
    """Return every region containing ``word_index``, in annotation order.

    Regions may nest or overlap, as a target word inside a sentence-level
    region does, so a word can lie in several.
    """
    return [region for region in regions if region.contains_word(word_index)]


def region_at(regions: list[Region], word_index: int) -> Region | None:
    """Return the first region containing ``word_index``, or ``None``.

    Deprecated, because a word can lie in several nested or overlapping
    regions and this returns only the first. Use :func:`regions_at`.
    """
    warnings.warn(
        "region_at returns only the first region containing the word; use regions_at",
        DeprecationWarning,
        stacklevel=2,
    )
    found = regions_at(regions, word_index)
    return found[0] if found else None


@dataclass(frozen=True)
class InterestArea:
    """A word's bounding box on screen, in pixels."""

    word: Word
    x1: int
    y1: int
    x2: int
    y2: int

    def contains(self, x: float, y: float) -> bool:
        return self.x1 <= x < self.x2 and self.y1 <= y < self.y2


@dataclass(frozen=True)
class FixedWidthLayout:
    """A monospaced layout. ``char_width`` and ``line_height`` are in pixels.

    ``max_chars_per_line`` wraps the text at whole words, as a reading display
    does. ``x0`` and ``y0`` place the top-left of the text block.
    """

    char_width: int = 16
    line_height: int = 40
    max_chars_per_line: int = 80
    x0: int = 100
    y0: int = 100


@dataclass
class Passage:
    """A reading passage and the words derived from its text."""

    id: str
    text: str
    words: list[Word] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.words:
            self.words = tokenise(self.text)


def tokenise(text: str) -> list[Word]:
    """Split ``text`` into whitespace-delimited words with character spans.

    Every Unicode whitespace character separates words, no-break spaces
    included, so "10 km" written with a no-break space is two words, each with
    its own interest area. The second is marked with ``no_break_before``.
    """
    words: list[Word] = []
    for m in _WORD_RE.finditer(text):
        gap = text[words[-1].char_end : m.start()] if words else ""
        words.append(
            Word(
                text=m.group(),
                index=len(words),
                char_start=m.start(),
                char_end=m.end(),
                no_break_before=bool(gap) and all(ch in _NO_BREAK for ch in gap),
            )
        )
    return words


def _check_placeable(word: Word) -> None:
    """Refuse a word holding a character that does not take exactly one cell.

    A combining mark is drawn over the letter before it, a format or control
    character is not drawn, a private-use or unassigned code point has no
    agreed glyph, and a wide character takes two cells. The word's box would
    then not match the word as drawn.
    """
    for ch in word.text:
        if unicodedata.category(ch)[0] in "MC" or unicodedata.east_asian_width(ch) in "WF":
            # NFC helps only where it joins a mark to the letter before it, and
            # the loaders have already applied it.
            remedy = (
                "Put the text in Unicode NFC form or remove the character"
                if unicodedata.normalize("NFC", word.text) != word.text
                else "Remove the character"
            )
            raise ValueError(
                f"word {word.text!r} contains U+{ord(ch):04X} "
                f"({unicodedata.name(ch, 'unnamed')}), which does not take one cell of a "
                f"fixed-width line. {remedy}."
            )


def interest_areas(words: list[Word], layout: FixedWidthLayout) -> list[InterestArea]:
    """Lay the words out left to right with word wrapping and return one interest
    area per word.

    The algorithm mirrors a simple reading display: words are placed with a
    single space between them, and a word that would overflow the line starts a
    new line. Words joined by no-break spaces move to a new line together,
    unless together they are longer than a line. Each word's box matches the
    word as drawn when ``char_width`` and ``line_height`` match the font (see
    :mod:`readsync.presenters`). Raises ``ValueError`` for a word longer than a
    line and for a word holding a character that does not take one cell, such
    as a combining accent, a soft hyphen or a wide character.
    """
    areas: list[InterestArea] = []
    col = 0
    row = 0
    for i, word in enumerate(words):
        _check_placeable(word)
        length = len(word.text)
        if length > layout.max_chars_per_line:
            raise ValueError(
                f"word {word.text!r} has {length} characters, more than the "
                f"{layout.max_chars_per_line} that fit on a line"
            )
        # A word that starts a run joined by no-break spaces needs room for the
        # whole run, unless the run is too long for any line.
        span = length
        if not word.no_break_before:
            j = i + 1
            while j < len(words) and words[j].no_break_before:
                span += 1 + len(words[j].text)
                j += 1
            if span > layout.max_chars_per_line:
                span = length
        if col > 0 and col + 1 + span > layout.max_chars_per_line:
            row += 1
            col = 0
        if col > 0:
            col += 1  # the space before the word
        x1 = layout.x0 + col * layout.char_width
        y1 = layout.y0 + row * layout.line_height
        x2 = x1 + length * layout.char_width
        y2 = y1 + layout.line_height
        areas.append(InterestArea(word=word, x1=x1, y1=y1, x2=x2, y2=y2))
        col += length
    return areas


def locate(areas: list[InterestArea], x: float, y: float) -> InterestArea | None:
    """Return the interest area containing point ``(x, y)``, or ``None``."""
    for area in areas:
        if area.contains(x, y):
            return area
    return None
