"""Tests of the trigger codes, the sinks that send them and EYE-EEG's reading of them.

The EyeLink is replaced by a stand-in that records each message.
"""

from __future__ import annotations

import enum
import re
import time

import pytest

import readsync
from readsync.markers import (
    CODED_LABELS,
    DEFAULT_TRIGGER_CODES,
    TRIGGER_KEYWORD,
    EyeLinkMarkerSink,
    Marker,
    check_trigger_codes,
)

# The expression that EYE-EEG 1.01's parseeyelink applies to each message line of
# an ASC file when it is given a keyword: ['MSG\s(\d+)\s+', keyword, '\s?(\d+)'].
_EYE_EEG = re.compile(r"MSG\s(\d+)\s+" + TRIGGER_KEYWORD + r"\s?(\d+)")

Calls = list[tuple[str, object, float]]


class _Tracker:
    """Stands in for EyeLinkTracker, recording each message with its time."""

    def __init__(self, calls: Calls) -> None:
        self.calls = calls

    def send_message(self, text: str) -> None:
        self.calls.append(("msg", text, time.perf_counter()))


def _values(calls: Calls) -> list[object]:
    return [value for _, value, _ in calls]


def test_the_default_codes_pass_the_check_and_cannot_be_changed() -> None:
    assert check_trigger_codes(DEFAULT_TRIGGER_CODES) == {
        "passage_onset": 10, "passage_offset": 11, "prompt": 20, "response": 30,
    }
    assert tuple(DEFAULT_TRIGGER_CODES) == CODED_LABELS
    with pytest.raises(TypeError):
        DEFAULT_TRIGGER_CODES["prompt"] = 21  # type: ignore[index]


@pytest.mark.parametrize(
    ("codes", "message"),
    [
        ({"passage_onset": 0}, "'passage_onset' must be an integer from 1 to 255, got 0"),
        ({"passage_onset": 256}, "got 256"),
        ({"passage_onset": True}, "got True"),
        ({"passage_onset": 10.0}, "got 10.0"),
        ({"passage_onset": "10"}, "got '10'"),
        ({"passage_onset": 10, "response": 10}, "'passage_onset' and 'response' share"),
        ({"word_enter": 40}, "'word_enter' cannot have a trigger code"),
        ({"region_enter": 40}, "'region_enter' cannot have a trigger code"),
        ({"passage_onest": 10}, "'passage_onest' cannot have a trigger code"),
    ],
    ids=[
        "zero", "above a byte", "bool", "float", "text", "shared code", "word",
        "region", "misspelt label",
    ],
)
def test_a_table_that_breaks_the_rules_is_refused(codes: object, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        check_trigger_codes(codes)  # type: ignore[arg-type]


@pytest.mark.parametrize("codes", [[("passage_onset", 10)], False, "passage_onset"])
def test_a_table_that_is_not_a_mapping_is_refused(codes: object) -> None:
    with pytest.raises(TypeError, match="mapping of marker labels to codes"):
        check_trigger_codes(codes)  # type: ignore[arg-type]


def test_the_checked_table_is_a_copy_that_holds_plain_integers() -> None:
    class Code(enum.IntEnum):
        RESPONSE = 31

    given = {"response": Code.RESPONSE, "passage_onset": 1}
    checked = check_trigger_codes(given)
    given["passage_onset"] = 0
    assert checked == {"response": 31, "passage_onset": 1}
    assert list(checked) == ["response", "passage_onset"]
    assert type(checked["response"]) is int
    assert check_trigger_codes({}) == {}


def test_eye_eeg_reads_the_code_from_the_trigger_message_alone() -> None:
    calls: Calls = []
    sink = EyeLinkMarkerSink(_Tracker(calls))
    sink.send(Marker("passage_onset", 0.0, {"passage": "p01h"}, code=10))
    sink.send(Marker("word_enter", 0.1, {"passage": "p01h", "word": 12}))
    sink.send(Marker("response", 2.0, {"passage": "p01h", "question": "q1"}, code=30))
    # edf2asc writes a message as MSG, a tab, the time on the EyeLink's clock
    # and the text.
    lines = [f"MSG\t{2050 + i} {text}" for i, text in enumerate(_values(calls))]
    assert [_EYE_EEG.findall(line) for line in lines] == [
        [], [("2051", "10")], [], [], [("2054", "30")],
    ]


def test_the_trigger_names_are_exported_by_the_package() -> None:
    for name in (
        "TRIGGER_KEYWORD", "CODED_LABELS", "DEFAULT_TRIGGER_CODES", "check_trigger_codes",
    ):
        assert name in readsync.__all__
        assert getattr(readsync, name) is getattr(readsync.markers, name)
