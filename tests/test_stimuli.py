"""Tests for the stimulus loader, the bundled annotated sets and the examples' use of them."""

from __future__ import annotations

import importlib.util
import json
import re
import runpy
import shutil
import string
import sys
import unicodedata
import warnings
import zipfile
from collections import Counter
from importlib.resources import files
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import readsync
from readsync.stimuli import (
    BUNDLED_SETS,
    StimulusItem,
    StimulusSet,
    load_bundled_set,
    load_passages,
    load_stimulus_set,
)
from readsync.text import FixedWidthLayout, InterestArea, Passage, interest_areas
from readsync.trackers import GazeSample

_ROOT = Path(__file__).resolve().parent.parent
_STIMULI = _ROOT / "stimuli"
# The sets as the installed package serves them, so that a run against a built
# wheel checks the files the wheel ships.
_SETS = files("readsync") / "stimulus_sets"
_CONTROLLED = _SETS / "controlled_freq_en.json"
_LENGTH = _SETS / "controlled_length_en.json"
_NATURAL = _SETS / "naturalistic_en.json"


def test_loads_list_form(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps([{"id": "a", "text": "one two"}, {"id": "b", "text": "three"}]),
        encoding="utf-8",
    )
    passages = load_passages(path)
    assert [p.id for p in passages] == ["a", "b"]
    assert passages[0].words[1].text == "two"


def test_loads_object_passages_form(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps({"language": "en", "passages": [{"id": "x", "text": "hello world"}]}),
        encoding="utf-8",
    )
    passages = load_passages(path)
    assert len(passages) == 1 and passages[0].id == "x"


def test_malformed_item_raises(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(json.dumps([{"id": "a"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object with 'id' and 'text'"):
        load_passages(path)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_passages(tmp_path / "absent.json")


def test_plain_list_loads_as_unannotated_set(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(json.dumps([{"id": "a", "text": "one two three"}]), encoding="utf-8")
    stim = load_stimulus_set(path)
    assert len(stim.items) == 1
    assert stim.items[0].condition is None
    assert stim.items[0].target_index is None


def test_controlled_set_is_a_clean_frequency_manipulation() -> None:
    stim = load_stimulus_set(_CONTROLLED)
    assert stim.license == "CC-BY-SA-4.0"
    assert stim.citation  # provenance is recorded
    highs = [i for i in stim.items if i.condition == "high"]
    lows = [i for i in stim.items if i.condition == "low"]
    assert len(highs) == len(lows) == 15

    # Every target is annotated, sits inside the sentence, and is frequency-typed.
    for item in highs:
        assert item.target_index is not None
        assert item.properties["zipf"] >= 4.5
        assert item.word_zipf[item.target_index] == item.properties["zipf"]
    for item in lows:
        assert item.properties["zipf"] <= 3.6

    # Matched pairs share target position and target length, differing in frequency.
    by_pair: dict[str, dict[str, object]] = {}
    for item in stim.items:
        by_pair.setdefault(str(item.properties["pair"]), {})[item.condition] = item
    assert len(by_pair) == 15
    for cells in by_pair.values():
        hi, lo = cells["high"], cells["low"]
        assert hi.target_index == lo.target_index
        assert hi.properties["length"] == lo.properties["length"]
        assert hi.properties["zipf"] > lo.properties["zipf"]


def test_length_set_is_a_clean_length_manipulation() -> None:
    stim = load_stimulus_set(_LENGTH)
    assert stim.name.lower().startswith("controlled word-length")
    shorts = [i for i in stim.items if i.condition == "short"]
    longs = [i for i in stim.items if i.condition == "long"]
    assert len(shorts) == len(longs) >= 8

    by_pair: dict[str, dict[str, object]] = {}
    for item in stim.items:
        by_pair.setdefault(str(item.properties["pair"]), {})[item.condition] = item
    for cells in by_pair.values():
        short, long = cells["short"], cells["long"]
        # Length differs by at least three letters, and frequency stays within
        # 0.6 in each pair.
        assert long.properties["length"] - short.properties["length"] >= 3
        assert abs(short.properties["zipf"] - long.properties["zipf"]) <= 0.6
    # Frequency is also matched on average, so it cannot stand in for length.
    gaps = [
        cells["short"].properties["zipf"] - cells["long"].properties["zipf"]
        for cells in by_pair.values()
    ]
    assert abs(sum(gaps) / len(gaps)) <= 0.1


def test_each_list_of_the_length_set_is_matched_on_mean_frequency() -> None:
    # A participant reads one list, so the match must hold within each list.
    stim = load_stimulus_set(_LENGTH)
    for n in (0, 1):
        zipfs: dict[str, list[float]] = {}
        for item in stim.presentation_list(n, seed=0):
            zipfs.setdefault(str(item.condition), []).append(item.properties["zipf"])
        means = {c: sum(v) / len(v) for c, v in zipfs.items()}
        assert abs(means["short"] - means["long"]) <= 0.1


def test_naturalistic_set_has_per_word_frequencies_and_questions() -> None:
    stim = load_stimulus_set(_NATURAL)
    assert len(stim.items) == 6
    for item in stim.items:
        assert item.condition is None
        assert len(item.word_zipf) == len(item.passage.words)
        assert item.question and item.question.endswith("?")
        assert isinstance(item.answer, bool)


def _build_script(path: Path = _STIMULI / "build_stimuli.py") -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_stimuli", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_target_word_recurs_in_another_bundled_item() -> None:
    # A target read again elsewhere in a session would carry a repetition effect.
    # The check uses the build script's own definitions of a word and its forms.
    build = _build_script()
    items = [i for name in BUNDLED_SETS for i in load_stimulus_set(_SETS / f"{name}.json").items]

    def group(item: StimulusItem) -> str:
        return str(item.properties.get("pair", item.passage.id))

    def words(item: StimulusItem) -> set[str]:
        text = " ".join([item.passage.text, *(q.text for q in item.questions)])
        found: set[str] = build.words_of(text)
        return found

    for item in items:
        if item.target_index is None:
            continue
        word = item.passage.words[item.target_index].text.strip(string.punctuation).lower()
        forms: set[str] = build.inflections(word)
        clashes = [o.passage.id for o in items if group(o) != group(item) and forms & words(o)]
        assert not clashes, f"{word!r} of {item.passage.id} also appears in {clashes}"


def _length_build(zipfs: dict[str, float], targets: list[tuple[str, str]]) -> ModuleType:
    """The build script with a stand-in frequency table and one length pair per
    pair of target words."""
    build = _build_script()
    build._lookup = zipfs.get
    build.LENGTH_PAIRS = [
        {"pair": f"T{n}", "short": f"They saw the {short} today.",
         "long": f"They saw the {long} today."}
        for n, (short, long) in enumerate(targets, start=1)
    ]
    return build


def test_the_length_build_keeps_a_pair_exactly_at_the_zipf_limit() -> None:
    # 4.87 - 4.27 is 0.6000000000000005 in floating point.
    build = _length_build({"cat": 4.87, "elephant": 4.27}, [("cat", "elephant")])
    assert [item["id"] for item in build.build_length()["items"]] == ["T1s", "T1l"]


def test_the_length_build_drops_a_pair_just_over_the_zipf_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    build = _length_build({"cat": 4.88, "elephant": 4.27}, [("cat", "elephant")])
    assert build.build_length()["items"] == []
    assert "drop T1: zipf gap 0.61 > 0.6" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("short", "long", "warns"), [(4.87, 4.77, False), (4.94, 4.80, True), (4.50, 4.90, True)]
)
def test_the_length_build_warns_when_the_means_differ_by_more_than_the_limit(
    capsys: pytest.CaptureFixture[str], short: float, long: float, warns: bool
) -> None:
    # In floating point, 4.87 - 4.77 is 0.10000000000000053.
    zipfs = {"cat": short, "dog": short, "elephant": long, "crocodile": long}
    _length_build(zipfs, [("cat", "elephant"), ("dog", "crocodile")]).build_length()
    assert ("warning: the condition means differ" in capsys.readouterr().out) is warns


def test_the_bundled_sets_hold_the_build_scripts_frames() -> None:
    # CI installs no frequency source, so the texts are compared without a rebuild.
    # The order matters too, because the lists alternate the conditions over it.
    build = _build_script()
    for path, frames, keys in (
        (_LENGTH, build.LENGTH_PAIRS, (("s", "short"), ("l", "long"))),
        (_CONTROLLED, build.PAIRS, (("h", "hi"), ("l", "lo"))),
    ):
        texts = [(item.passage.id, item.passage.text) for item in load_stimulus_set(path).items]
        assert texts == [(f"{f['pair']}{s}", f[k]) for f in frames for s, k in keys]


def test_the_build_writes_the_sets_into_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A copy of the script runs in a tree of its own, so the test checks where the
    # script writes relative to itself and cannot overwrite the repository's sets.
    (tmp_path / "stimuli").mkdir()
    sets = tmp_path / "src" / "readsync" / "stimulus_sets"
    sets.mkdir(parents=True)
    script = tmp_path / "stimuli" / "build_stimuli.py"
    shutil.copy(_STIMULI / "build_stimuli.py", script)
    # The script puts its tree's src folder first on the import path.
    monkeypatch.setattr(sys, "path", [*sys.path])
    build = _build_script(script)
    # A build from an empty SUBTLEX-UK table needs neither wordfreq nor a real
    # export. It drops every pair but still writes each file, which is all this
    # test needs.
    table = tmp_path / "subtlex.csv"
    table.write_text("Spelling,Zipf\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["build_stimuli.py", "--subtlex", str(table)])
    build.main()
    assert sorted(p.name for p in sets.iterdir()) == sorted(p.name for p in _SETS.iterdir())
    assert f"to {sets}" in capsys.readouterr().out
    assert not list((tmp_path / "stimuli").glob("*.json"))
    # No copy is left where the build wrote before, so none can go stale there.
    assert not list(_STIMULI.glob("*.json"))


def test_the_readme_gives_the_means_the_length_build_recorded() -> None:
    means = re.findall(r"\d\.\d\d and \d\.\d\d", load_stimulus_set(_LENGTH).design)
    readme = (_STIMULI / "README.md").read_text(encoding="utf-8")
    assert len(means) == 3
    assert all(pair in readme for pair in means)


def test_the_length_build_reports_and_records_the_condition_means(
    capsys: pytest.CaptureFixture[str],
) -> None:
    zipfs = {"cat": 5.0, "elephant": 4.6, "dog": 5.0, "crocodile": 4.7}
    targets = [("cat", "elephant"), ("dog", "crocodile")]
    design = _length_build(zipfs, targets).build_length()["design"]
    out = capsys.readouterr().out
    assert "mean Zipf: short 5.00, long 4.65" in out
    assert "warning: the condition means differ by more than 0.1" in out
    assert "the short and long targets have mean Zipf values of 5.00 and 4.65" in design

    zipfs = {"cat": 4.8, "elephant": 4.7, "dog": 4.6, "crocodile": 4.7}
    _length_build(zipfs, targets).build_length()
    out = capsys.readouterr().out
    assert "mean Zipf: short 4.70, long 4.70" in out
    assert "warning" not in out


def test_the_length_build_reports_and_records_the_means_of_each_list(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The set means match, but list 0 shows the frequent long target and the rare
    # short one, and list 1 the other two.
    zipfs = {"cat": 5.0, "elephant": 5.0, "dog": 4.0, "crocodile": 4.0}
    targets = [("cat", "elephant"), ("dog", "crocodile")]
    design = _length_build(zipfs, targets).build_length()["design"]
    out = capsys.readouterr().out
    assert "warning: the condition means differ" not in out
    assert "list 0 mean Zipf: short 4.00, long 5.00" in out
    assert "warning: the condition means of list 0 differ by more than 0.1" in out
    assert "list 1 mean Zipf: short 5.00, long 4.00" in out
    assert "warning: the condition means of list 1 differ by more than 0.1" in out
    assert "In presentation list 0, their means are 4.00 and 5.00, and in list 1, 5.00" in design


def test_inflections_cover_regular_and_listed_irregular_forms() -> None:
    build = _build_script()
    assert {"planned", "planning", "plans"} <= build.inflections("plan")
    assert "planes" not in build.inflections("plan")
    assert "feed" not in build.inflections("fee")
    assert {"strategies", "fathered", "churches"} <= (
        build.inflections("strategy") | build.inflections("father") | build.inflections("church")
    )
    assert {"women", "women's"} <= build.inflections("woman")
    assert {"doctor's", "farm", "house"} <= build.words_of("the doctor\u2019s farm-house")


def test_load_passages_reads_the_annotated_controlled_set() -> None:
    passages = load_passages(_CONTROLLED)
    assert len(passages) == 30
    assert all(p.words for p in passages)


def _ids(items: list[StimulusItem]) -> list[str]:
    return [item.passage.id for item in items]


def _set_of(tmp_path: Path, items: list[dict[str, object]]) -> StimulusSet:
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": items}), encoding="utf-8")
    return load_stimulus_set(path)


@pytest.mark.parametrize("path", [_CONTROLLED, _LENGTH])
def test_a_presentation_list_shows_one_member_of_each_pair(path: Path) -> None:
    stim = load_stimulus_set(path)
    pairs = sorted({str(item.properties["pair"]) for item in stim.items})
    shown: list[str] = []
    for list_number in (0, 1):
        chosen = stim.presentation_list(list_number, seed=1)
        assert sorted(str(item.properties["pair"]) for item in chosen) == pairs
        counts = Counter(item.condition for item in chosen)
        assert len(counts) == 2 and max(counts.values()) - min(counts.values()) <= 1
        shown += _ids(chosen)
    # Across the two lists, every item is read once.
    assert sorted(shown) == sorted(_ids(stim.items))


def test_the_seed_fixes_the_order_and_list_numbers_wrap() -> None:
    stim = load_stimulus_set(_CONTROLLED)
    first = _ids(stim.presentation_list(0, seed=7))
    assert _ids(stim.presentation_list(0, seed=7)) == first
    assert _ids(stim.presentation_list(2, seed=7)) == first
    assert _ids(stim.presentation_list(0, seed=8)) != first
    assert sorted(_ids(stim.presentation_list(0, seed=8))) == sorted(first)


def test_list_zero_shows_the_members_the_browser_demo_shows() -> None:
    # web-demo/public/js/stimuli.js shows the high-frequency member of the
    # first, third, fifth ... pair and the low-frequency member of the others.
    stim = load_stimulus_set(_CONTROLLED)
    pairs = list(dict.fromkeys(str(item.properties["pair"]) for item in stim.items))
    expected = {(pair, "high" if k % 2 == 0 else "low") for k, pair in enumerate(pairs)}
    chosen = stim.presentation_list(0, seed=0)
    assert {(str(item.properties["pair"]), item.condition) for item in chosen} == expected


def test_unpaired_items_appear_in_every_list(tmp_path: Path) -> None:
    # The filler's id equals the pair's label, which must not merge them.
    stim = _set_of(tmp_path, [
        {"id": "a1", "text": "one", "pair": "a", "condition": "x"},
        {"id": "a2", "text": "two", "pair": "a", "condition": "y"},
        {"id": "a", "text": "filler"},
    ])
    assert sorted(_ids(stim.presentation_list(0, seed=0))) == ["a", "a1"]
    assert sorted(_ids(stim.presentation_list(1, seed=0))) == ["a", "a2"]


def test_fillers_between_pairs_leave_the_conditions_balanced(tmp_path: Path) -> None:
    items: list[dict[str, object]] = []
    for k in range(6):
        items += [
            {"id": f"p{k}h", "text": "high", "pair": f"p{k}", "condition": "high"},
            {"id": f"p{k}l", "text": "low", "pair": f"p{k}", "condition": "low"},
            {"id": f"f{k}", "text": "filler"},
        ]
    stim = _set_of(tmp_path, items)
    for list_number in (0, 1):
        counts = Counter(item.condition for item in stim.presentation_list(list_number))
        assert counts == {"high": 3, "low": 3, None: 6}


def test_members_rotate_in_condition_order_whatever_their_file_order(tmp_path: Path) -> None:
    items: list[dict[str, object]] = []
    for k in range(4):
        members: list[dict[str, object]] = [
            {"id": f"p{k}h", "text": "a", "pair": f"p{k}", "condition": "high"},
            {"id": f"p{k}l", "text": "b", "pair": f"p{k}", "condition": "low"},
        ]
        items += members if k % 2 == 0 else members[::-1]
    stim = _set_of(tmp_path, items)
    assert sorted(_ids(stim.presentation_list(0, seed=0))) == ["p0h", "p1l", "p2h", "p3l"]
    assert sorted(_ids(stim.presentation_list(1, seed=0))) == ["p0l", "p1h", "p2l", "p3h"]
    # The bundled length set lists the short member of each pair first, and
    # 'long' sorts before 'short'.
    length = load_stimulus_set(_LENGTH).presentation_list(0, seed=0)
    assert Counter(item.condition for item in length) == {"long": 9, "short": 8}


def test_pair_members_are_ordered_by_condition_not_by_id(tmp_path: Path) -> None:
    stim = _set_of(tmp_path, [
        {"id": "a", "text": "one", "pair": "p", "condition": "y"},
        {"id": "b", "text": "two", "pair": "p", "condition": "x"},
    ])
    assert _ids(stim.presentation_list(0)) == ["b"]


def test_a_presentation_list_rotates_three_conditions(tmp_path: Path) -> None:
    # Each pair lists its members out of condition order, which the rotation must ignore.
    stim = _set_of(tmp_path, [
        {"id": f"p{k}{c}", "text": "word", "pair": f"p{k}", "condition": c}
        for k in range(6) for c in "cab"
    ])
    shown: list[str] = []
    for n in range(3):
        chosen = stim.presentation_list(n, seed=0)
        assert Counter(item.condition for item in chosen) == {"a": 2, "b": 2, "c": 2}
        shown += _ids(chosen)
    assert sorted(shown) == sorted(_ids(stim.items))
    # List n takes member (k + n) mod 3 of the k-th pair, its members ordered by condition.
    assert sorted(_ids(stim.presentation_list(1, seed=0))) == [
        "p0b", "p1c", "p2a", "p3b", "p4c", "p5a"]


def test_an_unseeded_list_is_shuffled_afresh_on_each_call() -> None:
    # Three shuffles of 15 items all agree with a probability of (1/15!) ** 2.
    stim = load_stimulus_set(_CONTROLLED)
    assert len({tuple(_ids(stim.presentation_list(0))) for _ in range(3)}) > 1


@pytest.mark.parametrize(
    ("conditions", "message"),
    [
        ([("a", "x"), ("a", "x")], "pair 'a' has two members with the same condition"),
        ([("a", "x"), ("a", "y"), ("b", "x"), ("b", "z")], "earlier pairs"),
        ([("a", None), ("a", None)], "pair 'a' has two members without a condition"),
    ],
)
def test_a_presentation_list_refuses_unmatched_pairs(
    tmp_path: Path, conditions: list[tuple[str, str | None]], message: str
) -> None:
    stim = _set_of(tmp_path, [
        {"id": f"i{n}", "text": "word", "pair": pair}
        | ({"condition": condition} if condition is not None else {})
        for n, (pair, condition) in enumerate(conditions)
    ])
    with pytest.raises(ValueError, match=message):
        stim.presentation_list(0)


def _regions_item(**extra: object) -> dict[str, object]:
    item: dict[str, object] = {
        "id": "r1",
        "text": "the cat sat on the mat",
        "regions": [
            {"id": "target", "start": 1, "end": 3, "layer": "decoding"},
            {"id": "control", "start": 4, "end": 6, "layer": "decoding", "role": "comparison"},
        ],
        "questions": [
            {"id": "q1", "text": "Did the cat sit?", "answer": True,
             "kind": "literal", "region": "target"},
        ],
    }
    item.update(extra)
    return item


def test_regions_and_questions_load_and_validate(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(json.dumps([_regions_item()]), encoding="utf-8")
    item = load_stimulus_set(path).items[0]
    assert [r.id for r in item.regions] == ["target", "control"]
    assert item.regions[0].layer == "decoding"
    assert item.regions[0].role == "target"
    assert item.regions[1].role == "comparison"
    assert item.questions[0].region == "target"
    assert item.questions[0].answer is True
    # backward-compatible mirrors
    assert item.question == "Did the cat sit?"
    assert item.answer is True
    assert item.question_position == "after"


def test_region_beyond_the_passage_raises(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    bad = _regions_item(regions=[{"id": "r", "start": 4, "end": 9, "layer": "decoding"}])
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="spans words"):
        load_stimulus_set(path)


def test_question_probing_unknown_region_raises(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    bad = _regions_item(
        questions=[{"id": "q1", "text": "x?", "answer": False, "region": "absent"}]
    )
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown region"):
        load_stimulus_set(path)


def test_single_question_form_becomes_a_question_list(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps([{"id": "a", "text": "one two", "question": "Two words?", "answer": True}]),
        encoding="utf-8",
    )
    item = load_stimulus_set(path).items[0]
    assert len(item.questions) == 1
    assert item.questions[0].id == "a-q1"
    assert item.questions[0].kind == "literal"


def test_question_position_is_validated(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps([_regions_item(question_position="sideways")]), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="question_position"):
        load_stimulus_set(path)


def test_duplicate_region_id_raises(tmp_path: Path) -> None:
    bad = _regions_item(regions=[
        {"id": "r", "start": 0, "end": 1, "layer": "decoding"},
        {"id": "r", "start": 2, "end": 3, "layer": "decoding"},
    ])
    path = tmp_path / "s.json"
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate region id"):
        load_stimulus_set(path)


def test_duplicate_question_id_raises(tmp_path: Path) -> None:
    bad = _regions_item(questions=[
        {"id": "q", "text": "a?", "answer": True},
        {"id": "q", "text": "b?", "answer": False},
    ])
    path = tmp_path / "s.json"
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate question id"):
        load_stimulus_set(path)


def test_non_boolean_answer_raises(tmp_path: Path) -> None:
    # bool("no") is True, so a string answer must be refused, not coerced.
    bad = _regions_item(questions=[{"id": "q1", "text": "a?", "answer": "no"}])
    path = tmp_path / "s.json"
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="boolean answer"):
        load_stimulus_set(path)


def test_unknown_question_kind_raises(tmp_path: Path) -> None:
    bad = _regions_item(questions=[
        {"id": "q1", "text": "a?", "answer": True, "kind": "literall"},
    ])
    path = tmp_path / "s.json"
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="kind"):
        load_stimulus_set(path)


def test_id_with_whitespace_raises(tmp_path: Path) -> None:
    # Ids travel in key=value marker messages, so whitespace would corrupt them.
    bad = _regions_item(regions=[{"id": "r 1", "start": 0, "end": 1, "layer": "decoding"}])
    path = tmp_path / "s.json"
    path.write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="whitespace"):
        load_stimulus_set(path)


def test_the_browser_demo_uses_the_bundled_frequency_set() -> None:
    demo = _ROOT / "web-demo" / "public" / "stimuli" / "controlled_freq_en.json"
    assert demo.read_bytes() == _CONTROLLED.read_bytes()


def test_bundled_sets_names_every_set_in_the_package() -> None:
    found = sorted(path.name for path in _SETS.iterdir())
    assert found == sorted(f"{name}.json" for name in BUNDLED_SETS)


@pytest.mark.parametrize("name", BUNDLED_SETS)
def test_each_bundled_set_loads_by_name(name: str) -> None:
    assert load_bundled_set(name) == load_stimulus_set(_SETS / f"{name}.json")


def test_an_unknown_set_name_is_refused_with_the_names_of_the_bundled_sets() -> None:
    # A file name is the likeliest mistake.
    message = (
        "unknown stimulus set 'controlled_freq_en.json': the bundled sets are "
        "controlled_freq_en, controlled_length_en and naturalistic_en"
    )
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        load_bundled_set("controlled_freq_en.json")


# Only the names in BUNDLED_SETS are accepted, so a name that differs in case,
# or that leads to another file, is refused on every file system.
@pytest.mark.parametrize(
    "name",
    [
        "NATURALISTIC_EN",
        "Naturalistic_en",
        "../stimulus_sets/naturalistic_en",
        "./naturalistic_en",
        "naturalistic_en_v2",
    ],
)
def test_a_name_outside_bundled_sets_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match=f"^unknown stimulus set {re.escape(repr(name))}: "):
        load_bundled_set(name)


def test_the_path_of_a_file_outside_the_package_is_refused(tmp_path: Path) -> None:
    (tmp_path / "mine.json").write_text('[{"id": "x1", "text": "mine"}]', encoding="utf-8")
    with pytest.raises(ValueError, match="^unknown stimulus set "):
        load_bundled_set(str(tmp_path / "mine"))


def test_a_bundled_set_loads_from_a_package_in_a_zip_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No file on disk holds the set, so load_stimulus_set cannot open it directly.
    archive = tmp_path / "readsync.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("readsync/stimulus_sets/naturalistic_en.json", _NATURAL.read_bytes())
    monkeypatch.setattr("readsync.stimuli.files", lambda package: zipfile.Path(archive) / package)
    assert load_bundled_set("naturalistic_en") == load_stimulus_set(_NATURAL)


def test_the_package_exports_the_bundled_set_loader() -> None:
    assert readsync.load_bundled_set is load_bundled_set
    assert readsync.BUNDLED_SETS is BUNDLED_SETS
    assert {"load_bundled_set", "BUNDLED_SETS"} <= set(readsync.__all__)


def _run_example(
    script: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *options: str,
    tracker: readsync.NullTracker | None = None,
    seconds_per_passage: float = 0.1,
) -> list[dict[str, Any]]:
    """Run an example as a script with ``options`` and return its session's events.

    A headless presenter, which shows each passage for ``seconds_per_passage``,
    takes the place of PsychoPy. ``tracker``, or else the synthetic tracker,
    takes the place of the webcam. The example's log is kept, so that its
    events can be read.
    """
    logs: list[readsync.EventLog] = []

    class _Log(readsync.EventLog):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            logs.append(self)

    def presenter(**kwargs: Any) -> readsync.HeadlessPresenter:
        return readsync.HeadlessPresenter(seconds_per_passage=seconds_per_passage)

    webcam = tracker if tracker is not None else readsync.NullTracker()
    monkeypatch.setattr(readsync, "EventLog", _Log)
    monkeypatch.setattr(readsync, "PsychoPyPresenter", presenter)
    monkeypatch.setattr(readsync, "WebcamTracker", lambda **kwargs: webcam)
    monkeypatch.setattr(sys, "argv", [script, *options])
    monkeypatch.chdir(tmp_path)
    runpy.run_path(str(_ROOT / "examples" / script), run_name="__main__")
    (log,) = logs
    return log.events()


@pytest.mark.parametrize(
    ("script", "name"),
    [("run_session.py", "naturalistic_en"), ("webcam_session.py", "controlled_freq_en")],
)
def test_the_examples_show_a_list_of_a_bundled_set_in_the_order_of_the_seed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, script: str, name: str
) -> None:
    events = _run_example(script, monkeypatch, tmp_path, "--list", "1", "--seed", "3")
    (start,) = [e for e in events if e["type"] == "session_start"]
    chosen = load_bundled_set(name).presentation_list(1, seed=3)
    assert start["planned"] == [item.passage.id for item in chosen]


@pytest.mark.parametrize("script", ["run_session.py", "webcam_session.py"])
def test_the_examples_help_shows_the_docstring_as_written(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], script: str
) -> None:
    path = _ROOT / "examples" / script
    doc = runpy.run_path(str(path), run_name="example")["__doc__"]
    monkeypatch.setattr(sys, "argv", [script, "--help"])
    with pytest.raises(SystemExit):
        runpy.run_path(str(path), run_name="__main__")
    assert doc in capsys.readouterr().out


def test_without_options_webcam_session_shows_list_0_in_a_new_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    orders: list[list[str]] = []
    for run in ("a", "b"):
        (tmp_path / run).mkdir()
        events = _run_example("webcam_session.py", monkeypatch, tmp_path / run)
        (start,) = [e for e in events if e["type"] == "session_start"]
        orders.append(start["planned"])
    chosen = load_bundled_set("controlled_freq_en").presentation_list(0)
    assert set(orders[0]) == set(orders[1]) == {item.passage.id for item in chosen}
    # Two shuffles of 15 passages agree once in 15! pairs of runs.
    assert orders[0] != orders[1]


def test_without_options_run_session_leaves_the_order_unseeded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Six passages have 720 orders, too few to compare two runs, so the list and
    # the seed that the example asks for are checked instead.
    calls: list[tuple[int, int | None]] = []
    original = StimulusSet.presentation_list

    def spy(self: StimulusSet, list_number: int, *, seed: int | None = None) -> list[StimulusItem]:
        calls.append((list_number, seed))
        return original(self, list_number, seed=seed)

    monkeypatch.setattr(StimulusSet, "presentation_list", spy)
    _run_example("run_session.py", monkeypatch, tmp_path)
    assert calls == [(0, None)]


class _Reader(readsync.NullTracker):
    """Looks at the centre of each word of the passage in turn, for three frames each.

    The session gives it each passage's word boxes through ``begin_trial``,
    which ``WebcamTracker`` does not have.
    """

    def begin_trial(self, passage_id: str, areas: list[InterestArea]) -> None:
        self._areas, self._polls = areas, 0

    def poll(self, t: float) -> GazeSample | None:
        if not self._recording:
            return None
        area = self._areas[(self._polls // 3) % len(self._areas)]
        self._polls += 1
        return GazeSample(t=t, x=(area.x1 + area.x2) / 2, y=(area.y1 + area.y2) / 2, valid=True)


def test_the_webcam_example_logs_region_events_for_its_target_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The example runs stimulus items, which carry the target regions. Plain
    # passages, which 0.1.0 ran, carry none.
    events = _run_example(
        "webcam_session.py", monkeypatch, tmp_path, tracker=_Reader(), seconds_per_passage=1.0
    )
    (start,) = [e for e in events if e["type"] == "session_start"]
    entered = [e for e in events if e["type"] == "region_enter"]
    assert {e["region"] for e in entered} == {"target"}
    assert {e["passage"] for e in entered} == set(start["planned"])


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([{"id": "a", "text": "x"}, {"id": "a", "text": "y"}], "more than once"),
        ([{"id": "a", "text": "one two", "target": {"word_index": 2}}], "outside"),
        ([{"id": "a", "text": "one two", "target": {"word_index": "1"}}], "integer"),
        ([{"id": "a", "text": "one two.", "target": {"word_index": 0, "word": "two"}}], "points"),
        ([{"id": "a", "text": "one", "words": [{"index": 3, "zipf": 4.0}]}], "outside"),
        # Values of the wrong type are refused, where str() and int() converted them.
        ([{"id": "a", "text": None}], "'text' must be a string that is not blank"),
        ([{"id": "a", "text": ["one", "two"]}], "'text' must be a string that is not blank"),
        ([{"id": "a", "text": "   "}], "'text' must be a string that is not blank"),
        ([{"id": None, "text": "one two"}], "'id' must be a string or an integer"),
        ([{"id": True, "text": "one two"}], "'id' must be a string or an integer"),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": True, "end": 2, "layer": "x"}]}],
            "region 'r': start must be an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0.9, "end": 2, "layer": "x"}]}],
            "region 'r': start must be an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": "0", "end": 2, "layer": "x"}]}],
            "region 'r': start must be an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 2, "layer": None}]}],
            "region 'r': layer must be a string that is not blank",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 2, "layer": "x", "role": None}]}],
            "region 'r': role must be a string that is not blank",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": None, "start": 0, "end": 2, "layer": "x"}]}],
            "region id must be a string or an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": True, "start": 0, "end": 1, "layer": "x"}]}],
            "region id must be a string or an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 1.9, "layer": "x"}]}],
            "region 'r': end must be an integer",
        ),
        (
            [{"id": "a", "text": "one two", "target": {"word_index": 0.9}}],
            "target word_index must be an integer",
        ),
        ([{"id": "a", "text": "one two", "words": [{"index": -1, "zipf": 4.0}]}], "outside"),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 0.9, "zipf": 4.0}]}],
            "word frequency index must be an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"id": "q", "text": None, "answer": True}]}],
            "the text of question 1 must be a string that is not blank",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"id": None, "text": "Q?", "answer": True}]}],
            "question id must be a string or an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"id": True, "text": "Q?", "answer": True}]}],
            "question id must be a string or an integer",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"id": 1.5, "text": "Q?", "answer": True}]}],
            "question id must be a string or an integer",
        ),
        # Each per-word frequency entry must name its word of the text, once.
        (
            [{"id": "a", "text": "one two", "words": [{"index": 0, "text": "two"}]}],
            "word 0 is 'one' in the text but 'two'",
        ),
        (
            [{"id": "a", "text": "a \u2013 b", "words": [{"index": 1, "text": "\u2014"}]}],
            "in the text but",
        ),
        (
            [{"id": "a", "text": "one two",
              "words": [{"index": 1, "zipf": 4.0}, {"index": 1, "zipf": 5.0}]}],
            "word 1 has more than one frequency entry",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"text": "two", "zipf": 4.0}]}],
            "must be an object with an 'index'",
        ),
        (
            [{"id": "a", "text": "one two", "words": ["two"]}],
            "must be an object with an 'index'",
        ),
        ([{"id": "a", "text": "one two", "words": {"1": 4.0}}], "'words' must be a list"),
        ([{"id": "a", "text": "one", "words": [{"index": 3, "zipf": None}]}], "outside"),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "zipf": "4.0"}]}],
            "Zipf value of word 1 must be a finite number or null",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "zipf": True}]}],
            "Zipf value of word 1 must be a finite number or null",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "zipf": float("nan")}]}],
            "Zipf value of word 1 must be a finite number or null",
        ),
        # A misspelt field or role would otherwise fall back silently on its default.
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 1, "layer": "x",
                           "role": "comparision"}]}],
            "role must be 'target' or 'comparison', got 'comparision'",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 1, "layer": "x", "rol": "comparison"}]}],
            "unknown field 'rol'; did you mean 'role'",
        ),
        (
            [{"id": "a", "text": "one two",
              "regions": [{"id": "r", "start": 0, "end": 1, "layer": "x", "colour": "red"}]}],
            "unknown field 'colour'",
        ),
        (
            [{"id": "a", "text": "one two",
              "region": [{"id": "r", "start": 0, "end": 1, "layer": "x"}]}],
            "unknown field 'region'; did you mean 'regions'",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"text": "Q?", "answer": True, "knd": "inferential"}]}],
            "unknown field 'knd'; did you mean 'kind'",
        ),
        (
            [{"id": "a", "text": "one two",
              "questions": [{"text": "Q?", "answer": True, "hint": "x"}]}],
            "unknown field 'hint'",
        ),
        (
            [{"id": "a", "text": "one two", "question": "Q1?", "answer": True,
              "questions": [{"text": "Q2?", "answer": False}]}],
            "not both",
        ),
        ([{"id": "a", "text": "one two", "answer": True}], "'answer' is given without"),
        (
            [{"id": "a", "text": "one two", "question_position": "before"}],
            "no questions to show",
        ),
        ([{"id": "a", "text": "one two", "regions": ["r"]}], "each region must be an object"),
        ([{"id": "a", "text": "one two", "questions": ["Q?"]}], "question 1 must be an object"),
        (
            [{"id": "a", "text": "one two", "target": {"word_idx": 1, "word": "two"}}],
            "target: unknown field 'word_idx'; did you mean 'word_index'",
        ),
        (
            [{"id": "a", "text": "one two", "target": {"word_index": 1, "lenght": 3}}],
            "target: unknown field 'lenght'; did you mean 'length'",
        ),
        (
            [{"id": "a", "text": "one two", "target": {"word_index": 1, "wrd": "one"}}],
            "target: unknown field 'wrd'; did you mean 'word'",
        ),
        (
            [{"id": "a", "text": "one two", "target": {"word_index": 1, "zpf": 4.0}}],
            "target: unknown field 'zpf'; did you mean 'zipf'",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "text": "two", "zpf": 4.0}]}],
            "an entry in 'words': unknown field 'zpf'; did you mean 'zipf'",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "txt": "one", "zipf": 4.0}]}],
            "an entry in 'words': unknown field 'txt'; did you mean 'text'",
        ),
        # A missing field or a value of the wrong shape is a ValueError too.
        (
            [{"id": "a", "text": "one two", "regions": [{"id": "r", "end": 2, "layer": "x"}]}],
            "region 'r' lacks start",
        ),
        (
            [{"id": "a", "text": "one two", "regions": [{"start": 0, "end": 2}]}],
            "region None lacks id, layer",
        ),
        (
            [{"id": "a", "text": "one two", "questions": [{"id": "q", "answer": True}]}],
            "question 1 has no 'text'",
        ),
        ([{"id": "a", "text": "one two", "regions": 5}], "'regions' must be a list"),
        ([{"id": "a", "text": "one two", "questions": 5}], "'questions' must be a list"),
        ([{"id": "a", "text": "one two", "target": "two"}], "'target' must be an object"),
        ([{"id": "a", "text": "one two", "target": 0}], "'target' must be an object, got 0"),
        # str() would turn ["two"] into "['two']", whose brackets strip as punctuation.
        (
            [{"id": "a", "text": "one two", "target": {"word_index": 1, "word": ["two"]}}],
            "the target word must be a string or a number",
        ),
        (
            [{"id": "a", "text": "one True", "target": {"word_index": 1, "word": True}}],
            "the target word must be a string or a number",
        ),
        (
            [{"id": "a", "text": "one two", "words": [{"index": 1, "text": ["two"]}]}],
            "the text of word 1 must be a string or a number",
        ),
    ],
)
def test_loader_refuses_inconsistent_items(
    tmp_path: Path, items: list[dict[str, object]], message: str
) -> None:
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": items}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_stimulus_set(path)


def test_a_number_may_name_a_numeral(tmp_path: Path) -> None:
    item = {
        "id": "a",
        "text": "In 1990 it cost 3.5 pounds.",
        "target": {"word_index": 1, "word": 1990},
        "words": [{"index": 4, "text": 3.5, "zipf": 3.0}],
    }
    loaded = _set_of(tmp_path, [item]).items[0]
    assert (loaded.target_index, loaded.word_zipf) == (1, {4: 3.0})


def test_target_word_may_carry_punctuation_in_the_text(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    item = {"id": "a", "text": "one two.", "target": {"word_index": 1, "word": "two"}}
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    assert load_stimulus_set(path).items[0].target_index == 1


def test_a_misspelt_set_field_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    data = {"licence": "CC-BY-4.0", "items": [{"id": "a", "text": "one two"}]}
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="did you mean 'license'"):
        load_stimulus_set(path)


def test_other_unknown_item_and_set_fields_load_with_a_warning(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    data = {"notes": "pilot", "items": [{"id": "a", "text": "one two", "notes": "check"}]}
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.warns(UserWarning, match="unknown field 'notes'") as caught:
        stim = load_stimulus_set(path)
    assert stim.items[0].passage.text == "one two"
    assert [str(w.message) for w in caught] == [
        "stimulus file: ignoring unknown field 'notes'",
        "item 'a': ignoring unknown field 'notes'",
    ]
    # The warning points at the caller, not at the loader's internals.
    assert all(w.filename == __file__ for w in caught)


def test_a_field_close_only_to_a_field_present_loads_with_a_warning(tmp_path: Path) -> None:
    # 'word' and 'region' are close to 'words' and 'regions', which the item has,
    # and 'version' is not close enough to 'question' to count as its misspelling.
    item = {"id": "a", "text": "one two", "words": [{"index": 0, "zipf": 5.0}], "word": "two",
            "regions": [], "region": "r", "version": 2}
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    with pytest.warns(UserWarning) as caught:
        load_stimulus_set(path)
    assert [str(w.message) for w in caught] == [
        "item 'a': ignoring unknown field 'region'",
        "item 'a': ignoring unknown field 'version'",
        "item 'a': ignoring unknown field 'word'",
    ]


@pytest.mark.parametrize("name", BUNDLED_SETS)
def test_the_bundled_sets_load_without_warnings(name: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        load_bundled_set(name)


def test_every_documented_field_loads_without_a_warning(tmp_path: Path) -> None:
    # A documented field missing from the loader's list of fields would load with
    # a false warning that it is ignored, and its misspellings would load too.
    data = {"name": "n", "language": "en", "license": "CC0-1.0", "source": "s",
            "citation": ["c"], "design": "d", "passages": [
        {"id": "a", "text": "one two", "condition": "x", "pair": "p",
         "target": {"word_index": 1, "word": "two", "zipf": 4.0, "length": 3},
         "words": [{"index": 0, "text": "one", "zipf": 5.0}],
         "regions": [{"id": "r", "start": 0, "end": 1, "layer": "x", "role": "target"}],
         "questions": [{"id": "q", "text": "Q?", "answer": True, "kind": "literal", "region": "r"}],
         "question_position": "before"},
        {"id": "b", "text": "three", "question": "Q?", "answer": False}]}
    path = tmp_path / "set.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        load_stimulus_set(path)


def test_an_unknown_field_in_a_words_entry_loads_with_a_warning(tmp_path: Path) -> None:
    words = [
        {"index": 0, "text": "one", "zipf": 5.0, "surprisal": 7.2},
        {"index": 1, "text": "two", "zipf": 4.0, "surprisal": 3.1},
    ]
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [{"id": "a", "text": "one two", "words": words}]}))
    with pytest.warns(UserWarning) as caught:
        stim = load_stimulus_set(path)
    assert stim.items[0].word_zipf == {0: 5.0, 1: 4.0}
    assert {str(w.message) for w in caught} == {
        "item 'a': an entry in 'words': ignoring unknown field 'surprisal'"
    }
    assert all(w.filename == __file__ for w in caught)


def test_other_target_fields_are_kept_as_properties(tmp_path: Path) -> None:
    item = {"id": "a", "text": "one two", "target": {"word_index": 1, "syllables": 1}}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        loaded = _set_of(tmp_path, [item]).items[0]
    assert (loaded.target_index, loaded.properties) == (1, {"syllables": 1})


def test_null_question_and_answer_mean_no_question(tmp_path: Path) -> None:
    # A spreadsheet with question and answer columns writes nulls for an item
    # without a question.
    path = tmp_path / "set.json"
    item = {"id": "a", "text": "one two", "question": None, "answer": None}
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    assert load_stimulus_set(path).items[0].questions == []


def test_null_single_question_fields_beside_a_questions_list(tmp_path: Path) -> None:
    stim = _set_of(tmp_path, [{"id": "a", "text": "one two", "question": None, "answer": None,
                               "questions": [{"text": "Two?", "answer": True}]}])
    assert [q.text for q in stim.items[0].questions] == ["Two?"]


def test_null_lists_mean_no_annotation(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    item = {"id": "a", "text": "one two", "words": None, "regions": None, "questions": None}
    path.write_text(json.dumps({"citation": None, "items": [item]}), encoding="utf-8")
    stim = load_stimulus_set(path)
    assert stim.citation == []
    assert (stim.items[0].word_zipf, stim.items[0].regions, stim.items[0].questions) == (
        {}, [], []
    )


def test_a_null_question_position_means_after(tmp_path: Path) -> None:
    item = {"id": "a", "text": "one two", "question": "Two?", "answer": True,
            "question_position": None}
    assert _set_of(tmp_path, [item]).items[0].question_position == "after"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (5, "must hold a list of items"),
        (None, "must hold a list of items"),
        ({"items": 5}, "must hold a list of items"),
        ({"citation": 5, "items": [{"id": "a", "text": "one"}]}, "'citation' must be"),
    ],
)
def test_a_file_of_the_wrong_shape_raises_value_error(
    tmp_path: Path, data: object, message: str
) -> None:
    path = tmp_path / "set.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_stimulus_set(path)


def test_decomposed_text_and_questions_load_in_nfc_form(tmp_path: Path) -> None:
    # Text pasted from a PDF or a macOS application is often decomposed (NFD),
    # which gives each accent a cell of its own in a fixed-width layout.
    text, question = "Le café était fermé.", "Was the café open?"
    item = {
        "id": "a",
        "text": unicodedata.normalize("NFD", text),
        "questions": [{"text": unicodedata.normalize("NFD", question), "answer": False}],
    }
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    nfc_text = unicodedata.normalize("NFC", text)
    assert load_passages(path)[0].text == nfc_text
    loaded = load_stimulus_set(path).items[0]
    assert loaded.passage.text == nfc_text
    assert loaded.questions[0].text == unicodedata.normalize("NFC", question)
    layout = FixedWidthLayout()
    boxes = [(a.x1, a.x2) for a in interest_areas(loaded.passage.words, layout)]
    nfc_words = Passage(id="a", text=nfc_text).words
    assert boxes == [(a.x1, a.x2) for a in interest_areas(nfc_words, layout)]


def test_frequency_entries_may_name_their_word_in_lookup_form(tmp_path: Path) -> None:
    # Case, punctuation and the Unicode normalisation form may differ from the token.
    words = [
        {"index": 0, "text": "un", "zipf": 6.0},
        {"index": 1, "text": "cafe\u0301", "zipf": 4.0},
        {"index": 2, "text": "noir", "zipf": 3.5},
    ]
    item = {"id": "a", "text": "Un caf\u00e9 “noir”.", "words": words}
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    assert load_stimulus_set(path).items[0].word_zipf == {0: 6.0, 1: 4.0, 2: 3.5}


def test_a_text_edited_without_rebuilding_its_frequencies_is_refused(tmp_path: Path) -> None:
    data = json.loads(_CONTROLLED.read_text(encoding="utf-8"))
    item = next(i for i in data["items"] if i["id"] == "p01h")
    item["text"] = item["text"].replace("metal", "copper")
    path = tmp_path / "set.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="'copper' in the text but 'metal'"):
        load_stimulus_set(path)


@pytest.mark.parametrize(
    ("text", "word"),
    [("He saw the “river”.", "“river”"), ("Un caf\u00e9 noir.", "cafe\u0301")],
)
def test_target_word_matches_with_partial_punctuation_or_another_normal_form(
    tmp_path: Path, text: str, word: str
) -> None:
    index = 3 if text.startswith("He") else 1
    item = {"id": "a", "text": text, "target": {"word_index": index, "word": word}}
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    assert load_stimulus_set(path).items[0].target_index == index


def test_load_passages_refuses_text_that_is_not_a_string(tmp_path: Path) -> None:
    # A spreadsheet's empty cell arrives as null, which str() showed as 'None'.
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "a", "text": None}]), encoding="utf-8")
    with pytest.raises(ValueError, match="must be a string that is not blank"):
        load_passages(path)


def test_integer_ids_still_load_as_strings(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": 7, "text": "one two"}]), encoding="utf-8")
    assert load_passages(path)[0].id == "7"
    assert load_stimulus_set(path).items[0].passage.id == "7"


def test_whole_numbers_written_as_floats_load_as_integers(tmp_path: Path) -> None:
    # pandas writes an integer column with a missing cell as floats, such as 1.0.
    item = {
        "id": "a",
        "text": "one two three",
        "target": {"word_index": 1.0},
        "regions": [{"id": "r", "start": 1.0, "end": 3.0, "layer": "x"}],
        "words": [{"index": 2.0, "zipf": 4.0}],
    }
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    loaded = load_stimulus_set(path).items[0]
    assert loaded.target_index == 1
    assert (loaded.regions[0].start, loaded.regions[0].end) == (1, 3)
    assert loaded.word_zipf == {2: 4.0}


def test_load_passages_refuses_repeated_ids(tmp_path: Path) -> None:
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "a", "text": "x"}, {"id": "a", "text": "y"}]))
    with pytest.raises(ValueError, match="more than once"):
        load_passages(path)


@pytest.mark.parametrize(
    ("text", "word"),
    [("He saw the river.", "river."), ("He saw the “river”", "river"), ("River flows.", "river")],
)
def test_target_word_matches_the_token_with_or_without_punctuation_or_case(
    tmp_path: Path, text: str, word: str
) -> None:
    index = 3 if not text.startswith("River") else 0
    path = tmp_path / "set.json"
    item = {"id": "a", "text": text, "target": {"word_index": index, "word": word}}
    path.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    assert load_stimulus_set(path).items[0].target_index == index
