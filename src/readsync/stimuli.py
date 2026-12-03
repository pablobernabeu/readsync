"""Loading reading stimuli from a stimulus file.

A study keeps its reading materials in a small data file rather than in code, so
they can be reviewed, versioned and swapped without touching the program. This
module reads such a file into structured objects.

The format is JSON with study metadata (name, language, licence, source, citation
and a design note) and a list of items. Each item has an ``id`` and ``text`` and
may carry experimental annotation: a ``condition`` label, a ``pair`` label
shared by the versions of one frame, a ``target`` word with its index and
properties, per-word frequencies under ``words``, multi-word ``regions``, each
labelled with the component of reading it is designed to tap, and comprehension
``questions`` tied to those regions. A simpler file that holds only a list of
``{"id", "text"}`` objects, or an object with a ``"passages"`` key, is also
accepted, so plain passage lists load too.

``load_stimulus_set`` checks the annotation against the text, so a malformed
set is caught before a session starts. It refuses, for example, a null text, a
word index of 1.9, a span that runs past the end of the passage and a duplicate
or malformed identifier. It also refuses a region role other than ``target`` or
``comparison``, a question probing an unknown region, a per-word frequency entry
that names a word other than the one at its index and a misspelt field name.
``load_passages`` reads only each item's ``id`` and ``text`` and checks those
two. Identifiers may not contain whitespace or ``=``, because they travel
verbatim in the ``key=value`` marker messages sent to the eye-tracker and the
EEG stream. The text of each passage and question is put in Unicode NFC form, so
an accented letter is one character, as a fixed-width layout counts it.

The materials are the experimenter's responsibility. A controlled reading study
needs items matched on length, frequency and other properties. readsync ships
three sets. :func:`load_bundled_set` loads them by name, and the repository's
stimuli/README.md describes them.
"""

from __future__ import annotations

import difflib
import json
import math
import random
import re
import unicodedata
import warnings
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any, Literal

from .text import Passage, Region

__all__ = [
    "Question",
    "StimulusItem",
    "StimulusSet",
    "load_stimulus_set",
    "load_passages",
    "load_bundled_set",
    "BUNDLED_SETS",
]

#: The names of the stimulus sets that ship with readsync, which
#: :func:`load_bundled_set` loads. Each is the stem of a JSON file that
#: stimuli/build_stimuli.py writes into the package's ``stimulus_sets`` folder.
BUNDLED_SETS: tuple[str, ...] = ("controlled_freq_en", "controlled_length_en", "naturalistic_en")

_ROLES = ("target", "comparison")
# The fields the format defines at each level of a stimulus file.
_SET_FIELDS = frozenset(
    {"name", "language", "license", "source", "citation", "design", "items", "passages"}
)
_ITEM_FIELDS = frozenset(
    {"id", "text", "condition", "pair", "target", "words", "regions", "questions",
     "question", "answer", "question_position"}
)
_REGION_FIELDS = frozenset({"id", "start", "end", "layer", "role"})
_QUESTION_FIELDS = frozenset({"id", "text", "answer", "kind", "region"})
_TARGET_FIELDS = frozenset({"word_index", "word", "zipf", "length"})
_WORD_FIELDS = frozenset({"index", "text", "zipf"})


def _strip_punctuation(token: str) -> str:
    """The token without leading or trailing punctuation, in any script."""
    start, end = 0, len(token)
    while start < end and unicodedata.category(token[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(token[end - 1]).startswith("P"):
        end -= 1
    return token[start:end]


def _nfc(text: str) -> str:
    """``text`` in Unicode NFC form.

    In NFC, an accented letter is one character, as a fixed-width layout
    counts it. Text copied from a PDF or a macOS application is often
    decomposed, with each accent as a combining character of its own.
    """
    return unicodedata.normalize("NFC", text)


def _annotated_word(value: object, what: str, where: str) -> str:
    """Return an annotated word as text, refusing a value that cannot be a word.

    A number stands for a numeral such as 1990. A list such as ``["two"]`` is
    refused, because ``str()`` would put the word between brackets, which
    :func:`_same_word` strips as punctuation.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{where}: {what} must be a string or a number, got {value!r}")
    return str(value)


def _same_word(annotated: str, token: str) -> bool:
    """Whether an annotation names the token.

    Case, the Unicode normalisation form and leading or trailing punctuation
    are ignored, so ``the`` names ``The``, ``pan`` names ``pan.`` and a
    decomposed ``café`` names a precomposed one. A token made only of
    punctuation must match exactly, so an en dash does not name an em dash.
    """
    a = _nfc(annotated).casefold()
    t = _nfc(token).casefold()
    return a == t or _strip_punctuation(a) == _strip_punctuation(t) != ""


@dataclass(frozen=True)
class Question:
    """A yes/no comprehension question about a passage or one of its regions.

    ``answer`` is the correct response. ``kind`` records whether the question is
    ``"literal"`` or ``"inferential"``, and ``region`` names the annotated region
    it probes, where the design ties comprehension to a specific span rather than
    to the passage as a whole.
    """

    id: str
    text: str
    answer: bool
    kind: str = "literal"
    region: str | None = None


@dataclass(frozen=True)
class StimulusItem:
    """One reading item and its experimental annotation.

    ``passage`` holds the text and its words, from which
    :func:`readsync.text.interest_areas` derives the word boxes for a layout.
    ``condition`` is the design cell, for example ``"high"`` or ``"low"``
    frequency, or ``"short"`` or ``"long"``. ``target_index`` points at the
    manipulated word within ``passage.words``. ``properties`` carries item-level
    detail such as the target frequency and length, and the ``pair`` label
    shared by the versions of one frame. ``word_zipf`` maps each word index to
    its Zipf frequency where annotated. ``regions`` lists the annotated
    multi-word spans, each labelled with the component of reading it is
    designed to tap, and ``questions`` the comprehension checks tied to them.
    ``question_position`` is ``"after"`` by default. With ``"before"``, the
    question text is also shown before the passage, as in the
    information-seeking regime of the OneStop corpus. ``question`` and
    ``answer`` mirror the first question, for code that expects a single one.
    """

    passage: Passage
    condition: str | None = None
    target_index: int | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    word_zipf: dict[int, float] = field(default_factory=dict)
    regions: list[Region] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    question_position: str = "after"
    question: str | None = None
    answer: bool | None = None


@dataclass(frozen=True)
class StimulusSet:
    """A named set of reading items with its provenance.

    ``items`` holds every item in file order, both members of each pair
    included. :meth:`presentation_list` chooses the items one participant reads.
    """

    name: str
    language: str
    license: str
    source: str
    citation: list[str]
    design: str
    items: list[StimulusItem]

    def passages(self) -> list[Passage]:
        """Every item's passage in file order, both members of each pair included.

        A participant should read one member of each pair, which
        :meth:`presentation_list` selects.
        """
        return [item.passage for item in self.items]

    def presentation_list(
        self, list_number: int, *, seed: int | None = None
    ) -> list[StimulusItem]:
        """Return the items one participant reads: one member of each pair, shuffled.

        Items that share a ``pair`` label are versions of one frame, and a
        frame read twice primes the second reading. Each pair's members are
        sorted by condition label in Python's string order, so ``"high"``
        comes before ``"low"`` and ``"long"`` before ``"short"``. Counting the
        pairs from 0 in file order, list ``list_number`` takes member
        ``(k + list_number) mod m`` of pair k, where m is the number of
        conditions. The conditions rotate across pairs and lists as in a Latin
        square. Each list shows every frame once, and the numbers of paired
        items in each condition differ by at most one. Lists 0 to m - 1
        together show every member once. Items without a ``pair`` appear in
        every list.

        Parameters
        ----------
        list_number:
            The list to build. It is taken modulo m, so a participant's
            running number can be passed directly.
        seed:
            The seed of the ``random.Random`` that shuffles the list. The same
            seed gives the same order, and ``None`` gives a different order on
            each call. A session records the order it presents in its
            ``session_start`` event.

        Pass the result to :meth:`readsync.session.ReadingSession.run_items`.
        Raises ``ValueError`` if two members of a pair share a condition or
        both lack one, or if the pairs do not all have the same conditions.
        """
        chosen: list[StimulusItem] = []
        pairs: dict[str, list[StimulusItem]] = {}
        for item in self.items:
            label = item.properties.get("pair")
            if label is None:
                chosen.append(item)
            else:
                pairs.setdefault(str(label), []).append(item)
        design: list[str] | None = None
        # Only pairs advance k, so fillers between pairs cannot shift the
        # rotation and leave one list with a single condition.
        for k, (label, members) in enumerate(pairs.items()):
            ordered = sorted(members, key=lambda member: str(member.condition))
            conditions = [str(member.condition) for member in ordered]
            if len(set(conditions)) < len(conditions):
                if sum(member.condition is None for member in members) > 1:
                    raise ValueError(f"pair {label!r} has two members without a condition")
                raise ValueError(f"pair {label!r} has two members with the same condition")
            if design is not None and conditions != design:
                raise ValueError(
                    f"pair {label!r} has the conditions {conditions}, but earlier pairs "
                    f"have {design}"
                )
            design = conditions
            chosen.append(ordered[(k + list_number) % len(ordered)])
        random.Random(seed).shuffle(chosen)
        return chosen


def _string(value: object, what: str, where: str) -> str:
    """Return ``value`` if it is a JSON string that is not blank.

    ``str()`` would turn a null, which spreadsheet exports write for an empty
    cell, into the text ``'None'``.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: {what} must be a string that is not blank, got {value!r}")
    return value


def _integer(value: object, what: str, where: str) -> int:
    """Return ``value`` if it is a JSON integer.

    ``int()`` would turn true into 1 and 1.9 into 1. A number with a zero
    fractional part, such as the 3.0 that pandas writes for an integer column
    with a missing cell, counts as an integer, as it does in JSON Schema.
    """
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: {what} must be an integer, got {value!r}")
    return value


def _list(item: dict[str, Any], key: str, where: str) -> list[Any]:
    """Return the list under ``key``, counting a missing or null value as empty.

    A spreadsheet export writes null for an empty cell, as it does for an item
    without a question.
    """
    value = item.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{where}: {key!r} must be a list, got {value!r}")
    return value


def _check_fields(
    where: str,
    raw: dict[str, Any],
    known: frozenset[str],
    *,
    others: Literal["refuse", "warn", "keep"],
    stacklevel: int = 3,
) -> None:
    """Refuse a misspelt field, and refuse, warn about or keep the other unknown fields.

    A misspelt field would be ignored and its default used in its place, so a
    near miss of a documented field that the object lacks is always refused.
    ``others`` says what happens to any other field that the format does not
    define. A warning must point at the code that called the loader, so
    ``stacklevel`` is 3 where the loader calls this function directly.
    """
    for name in sorted(set(raw) - known):
        # A ratio of 0.8 catches a letter added or dropped, as in 'rol' for
        # 'role'. In names of five letters or more, it also catches a letter
        # changed or two letters swapped, as in 'licence' or 'regoin'. Names a
        # study might add, such as 'notes', 'title' or 'list', fall below it.
        guess = difflib.get_close_matches(name, sorted(known - set(raw)), n=1, cutoff=0.8)
        if guess:
            raise ValueError(f"{where}: unknown field {name!r}; did you mean {guess[0]!r}?")
        if others == "refuse":
            raise ValueError(
                f"{where}: unknown field {name!r}; the fields are {', '.join(sorted(known))}"
            )
        if others == "warn":
            warnings.warn(f"{where}: ignoring unknown field {name!r}", stacklevel=stacklevel)


def _items(data: Any) -> list[dict[str, Any]]:
    """Pull the item list from either a metadata object or a bare list.

    Each item must be an object whose ``id`` is a string or an integer and
    whose ``text`` is a string that is not blank.
    """
    if isinstance(data, dict):
        raw = data.get("items", data.get("passages"))
        if raw is None:
            raise ValueError("stimulus object must have an 'items' or 'passages' list")
    else:
        raw = data
    if not isinstance(raw, list):
        raise ValueError(
            "a stimulus file must hold a list of items or an object with an 'items' "
            f"or 'passages' list, got {raw!r}"
        )
    items: Iterable[object] = raw
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or "id" not in item or "text" not in item:
            raise ValueError(
                f"item {index} must be an object with 'id' and 'text' fields"
            )
        if isinstance(item["id"], bool) or not isinstance(item["id"], (str, int)):
            raise ValueError(
                f"item {index}: 'id' must be a string or an integer, got {item['id']!r}"
            )
        _string(item["text"], "'text'", f"item {index}")
        out.append(item)
    return out


def _check_id(kind: str, value: object, passage_id: str) -> str:
    """Return an identifier as a string after checking it.

    The identifier must be a string or an integer written without a decimal
    point, and it may neither be empty nor contain characters that would
    corrupt marker messages.
    """
    # An id written as 3.0 is refused. Read as '3', it would rename the id
    # '3.0' that 0.1.0 recorded. Read as '3.0', it would change whenever the
    # column it came from gained or lost a missing cell, as pandas then writes
    # 3.0 or 3.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(
            f"item {passage_id!r}: {kind} id must be a string or an integer, got {value!r}"
        )
    text = str(value)
    if not text or re.search(r"[\s=]", text):
        raise ValueError(
            f"item {passage_id!r}: {kind} id {text!r} is empty or contains "
            "whitespace or '=', which the marker message format cannot carry"
        )
    return text


def _parse_regions(item: dict[str, Any], passage: Passage) -> list[Region]:
    """Parse and validate an item's ``regions`` list against its word count.

    Regions may overlap or nest, for example a target word inside a
    sentence-level region, and the session tracks each one separately. Ids must
    be unique within the item.
    """
    regions: list[Region] = []
    seen: set[str] = set()
    for raw in _list(item, "regions", f"item {passage.id!r}"):
        if not isinstance(raw, dict):
            raise ValueError(f"item {passage.id!r}: each region must be an object, got {raw!r}")
        _check_fields(
            f"item {passage.id!r}: region {raw.get('id')!r}", raw, _REGION_FIELDS, others="refuse"
        )
        missing = sorted({"id", "start", "end", "layer"} - set(raw))
        if missing:
            raise ValueError(
                f"item {passage.id!r}: region {raw.get('id')!r} lacks {', '.join(missing)}"
            )
        region_id = _check_id("region", raw["id"], passage.id)
        where = f"item {passage.id!r}: region {region_id!r}"
        region = Region(
            id=region_id,
            start=_integer(raw["start"], "start", where),
            end=_integer(raw["end"], "end", where),
            layer=_string(raw["layer"], "layer", where),
            role=_string(raw.get("role", "target"), "role", where),
        )
        n = len(passage.words)
        if not (0 <= region.start < region.end <= n):
            raise ValueError(
                f"item {passage.id!r}: region {region.id!r} spans words "
                f"[{region.start}, {region.end}) but the passage has {n} words"
            )
        if region.role not in _ROLES:
            raise ValueError(
                f"{where}: role must be 'target' or 'comparison', got {region.role!r}"
            )
        if region.id in seen:
            raise ValueError(f"item {passage.id!r}: duplicate region id {region.id!r}")
        seen.add(region.id)
        regions.append(region)
    return regions


def _parse_questions(
    item: dict[str, Any], passage: Passage, regions: list[Region]
) -> list[Question]:
    """Parse an item's questions, accepting the single ``question``/``answer``
    pair as a one-question list, and validate any region references.

    A null ``question`` and ``answer``, as a spreadsheet writes for an item
    without a question, count as absent. Given beside a ``questions`` list, a
    single question would be dropped, so the two forms together are refused.
    """
    where = f"item {passage.id!r}"
    single = item.get("question") is not None or item.get("answer") is not None
    if item.get("questions") and single:
        raise ValueError(
            f"{where}: give a 'questions' list or a single 'question' and 'answer', not both"
        )
    if item.get("answer") is not None and item.get("question") is None:
        raise ValueError(f"{where}: 'answer' is given without a 'question'")
    raw_questions = list(_list(item, "questions", where))
    if not raw_questions and item.get("question") is not None:
        raw_questions = [
            {"id": f"{passage.id}-q1", "text": item["question"], "answer": item.get("answer")}
        ]
    region_ids = {region.id for region in regions}
    questions: list[Question] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_questions, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"{where}: question {index} must be an object, got {raw!r}")
        _check_fields(f"{where}: question {index}", raw, _QUESTION_FIELDS, others="refuse")
        if "text" not in raw:
            raise ValueError(f"{where}: question {index} has no 'text'")
        answer = raw.get("answer")
        if not isinstance(answer, bool):
            # bool(...) would turn any non-empty value, "no" included, into
            # True, so anything but a JSON boolean is refused outright.
            raise ValueError(
                f"item {passage.id!r}: question {index} needs a boolean answer, "
                f"got {answer!r}"
            )
        kind = str(raw.get("kind", "literal"))
        if kind not in ("literal", "inferential"):
            raise ValueError(
                f"item {passage.id!r}: question {index} has kind {kind!r}; "
                "use 'literal' or 'inferential'"
            )
        question = Question(
            id=_check_id("question", raw.get("id", f"{passage.id}-q{index}"), passage.id),
            text=_nfc(_string(raw["text"], f"the text of question {index}", where)),
            answer=answer,
            kind=kind,
            region=str(raw["region"]) if raw.get("region") is not None else None,
        )
        if question.region is not None and question.region not in region_ids:
            raise ValueError(
                f"item {passage.id!r}: question {question.id!r} probes unknown "
                f"region {question.region!r}"
            )
        if question.id in seen:
            raise ValueError(f"item {passage.id!r}: duplicate question id {question.id!r}")
        seen.add(question.id)
        questions.append(question)
    return questions


def load_passages(path: str | Path) -> list[Passage]:
    """Read a stimulus file and return its passages in order.

    Accepts the full annotated format and the simpler list or ``passages`` forms,
    and reads only each item's ``id`` and ``text``. Both members of each matched
    pair are returned, and :meth:`StimulusSet.presentation_list` selects the
    items one participant reads.

    Raises ``FileNotFoundError`` if the file is absent. Raises ``ValueError`` if
    an item lacks an ``id`` or a ``text`` or if a ``text`` is blank or not a
    string. It also raises ``ValueError`` for an ``id`` that is neither a string
    nor an integer, that is repeated or that would corrupt marker messages. A
    malformed set is thus caught before a session starts.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    passages = [Passage(id=str(item["id"]), text=_nfc(item["text"])) for item in _items(data)]
    _check_passage_ids(passages)
    return passages


def _check_passage_ids(passages: list[Passage]) -> None:
    """Refuse malformed or repeated passage ids, which key every event and marker."""
    seen: set[str] = set()
    for passage in passages:
        _check_id("item", passage.id, passage.id)
        if passage.id in seen:
            raise ValueError(f"item id {passage.id!r} appears more than once")
        seen.add(passage.id)


def _check_target(item_id: str, target: dict[str, Any], passage: Passage) -> int | None:
    """Return the target's word index after checking it points at the target word."""
    if "word_index" not in target:
        return None
    index = _integer(target["word_index"], "target word_index", f"item {item_id!r}")
    if not 0 <= index < len(passage.words):
        raise ValueError(
            f"item {item_id!r}: target word_index {index} is outside the passage's "
            f"{len(passage.words)} words"
        )
    word = target.get("word")
    token = passage.words[index].text
    if word is not None and not _same_word(
        _annotated_word(word, "the target word", f"item {item_id!r}"), token
    ):
        raise ValueError(
            f"item {item_id!r}: target word_index {index} points at {token!r}, not {word!r}"
        )
    return index


def _parse_word_zipf(item: dict[str, Any], passage: Passage) -> dict[int, float]:
    """Parse an item's per-word ``words`` entries into a map from word index to
    Zipf value.

    Each entry names one word of the passage by its integer ``index``, and any
    ``text`` it gives must name that word. Entries built with another
    tokenisation, or left from an earlier version of the text, would attach
    frequencies to the wrong words, so an entry whose ``text`` names another
    word is refused. An entry with a null ``zipf``, for a word missing from the
    frequency source, is checked but left out of the map.
    """
    where = f"item {passage.id!r}"
    entries = _list(item, "words", where)
    n = len(passage.words)
    word_zipf: dict[int, float] = {}
    seen: set[int] = set()
    for entry in entries:
        if not isinstance(entry, dict) or "index" not in entry:
            raise ValueError(f"{where}: each entry in 'words' must be an object with an 'index'")
        # The message names no index, so Python's default filter shows it once per
        # item, where a field added to every word would give one warning per word.
        _check_fields(
            f"{where}: an entry in 'words'", entry, _WORD_FIELDS, others="warn", stacklevel=4
        )
        index = _integer(entry["index"], "word frequency index", where)
        if not 0 <= index < n:
            raise ValueError(
                f"{where}: word frequency index {index} is outside the passage's {n} words"
            )
        if index in seen:
            raise ValueError(f"{where}: word {index} has more than one frequency entry")
        seen.add(index)
        token = passage.words[index].text
        text = entry.get("text")
        if text is not None and not _same_word(
            _annotated_word(text, f"the text of word {index}", where), token
        ):
            raise ValueError(
                f"{where}: word {index} is {token!r} in the text but {text!r} in its "
                "frequency entry; indices count the whitespace-separated words of the "
                "text from 0, so rebuild the entries whenever the text changes"
            )
        zipf = entry.get("zipf")
        if zipf is None:
            continue
        if isinstance(zipf, bool) or not isinstance(zipf, (int, float)) or not math.isfinite(zipf):
            raise ValueError(
                f"{where}: the Zipf value of word {index} must be a finite number or null, "
                f"got {zipf!r}"
            )
        word_zipf[index] = float(zipf)
    return word_zipf


def load_stimulus_set(path: str | Path) -> StimulusSet:
    """Read an annotated stimulus file into a :class:`StimulusSet`.

    Missing metadata fields default to empty values, and missing item annotation
    leaves ``condition``, ``target_index`` and the property maps empty, so a plain
    passage list still loads as a set with unannotated items. An optional field
    of an item that is null counts as missing, as does a null ``citation``,
    because a spreadsheet export writes null for an empty cell. Raises
    ``ValueError`` for a file that breaks the format, and warns with a
    ``UserWarning`` about each unknown field of the set, of an item or of a
    ``words`` entry that it ignores. Other fields of a ``target`` are kept among
    the item's ``properties``.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    meta = data if isinstance(data, dict) else {}
    _check_fields("stimulus file", meta, _SET_FIELDS, others="warn")
    items: list[StimulusItem] = []
    raw_items = _items(data)
    _check_passage_ids([Passage(id=str(item["id"]), text="") for item in raw_items])
    for item in raw_items:
        passage = Passage(id=str(item["id"]), text=_nfc(item["text"]))
        _check_fields(f"item {passage.id!r}", item, _ITEM_FIELDS, others="warn")
        target = item.get("target")
        if target is None:
            target = {}
        elif not isinstance(target, dict):
            raise ValueError(f"item {passage.id!r}: 'target' must be an object, got {target!r}")
        _check_fields(f"item {passage.id!r}: target", target, _TARGET_FIELDS, others="keep")
        properties = {k: v for k, v in target.items() if k != "word_index"}
        if "pair" in item:
            properties["pair"] = item["pair"]
        target_index = _check_target(passage.id, target, passage)
        word_zipf = _parse_word_zipf(item, passage)
        regions = _parse_regions(item, passage)
        questions = _parse_questions(item, passage, regions)
        position = item.get("question_position")
        if position is None:
            position = "after"
        if position not in ("before", "after"):
            raise ValueError(
                f"item {passage.id!r}: question_position must be 'before' or "
                f"'after', got {position!r}"
            )
        if position == "before" and not questions:
            raise ValueError(
                f"item {passage.id!r}: question_position is 'before' but the item has "
                "no questions to show"
            )
        items.append(
            StimulusItem(
                passage=passage,
                condition=item.get("condition"),
                target_index=target_index,
                properties=properties,
                word_zipf=word_zipf,
                regions=regions,
                questions=questions,
                question_position=position,
                question=questions[0].text if questions else None,
                answer=questions[0].answer if questions else None,
            )
        )
    citation = meta.get("citation")
    if citation is None:
        citation = []
    elif isinstance(citation, str):
        citation = [citation]
    elif not isinstance(citation, list):
        raise ValueError(
            f"stimulus file: 'citation' must be a string or a list, got {citation!r}"
        )
    return StimulusSet(
        name=str(meta.get("name", "")),
        language=str(meta.get("language", "")),
        license=str(meta.get("license", "")),
        source=str(meta.get("source", "")),
        citation=list(citation),
        design=str(meta.get("design", "")),
        items=items,
    )


def load_bundled_set(name: str) -> StimulusSet:
    """Load one of the stimulus sets that ship with readsync.

    The sets are installed with the package, so a script loads them by name,
    from any working directory and without a copy of the repository. They suit
    development and piloting. In the two controlled sets, the predictability
    of each target in its frame has not been normed, so a study norms it, by
    cloze or with a language model, before either contrast is analysed. The
    repository's stimuli/README.md describes each set, its licence and how a
    study rebuilds the sets with its own frequency norm.

    Parameters
    ----------
    name:
        The name of a set in :data:`BUNDLED_SETS`, such as
        ``"naturalistic_en"``, without the ``.json`` suffix.

    The file is read and checked by :func:`load_stimulus_set`. Raises
    ``ValueError``, naming the bundled sets, for any other name.
    """
    if name not in BUNDLED_SETS:
        raise ValueError(
            f"unknown stimulus set {name!r}: the bundled sets are "
            f"{', '.join(BUNDLED_SETS[:-1])} and {BUNDLED_SETS[-1]}"
        )
    # Where the package is imported from a zip archive, no file on disk holds
    # the set, so as_file writes a temporary copy for load_stimulus_set to open.
    with as_file(files("readsync") / "stimulus_sets" / f"{name}.json") as path:
        return load_stimulus_set(path)
