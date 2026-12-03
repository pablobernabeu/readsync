"""Word-level reading measures from an EyeLink recording made with readsync.

The recipe reads two files from a session: the EyeLink data file, converted to
ASC with SR Research's edf2asc, and the interest-area CSV that
``interest_areas_to_csv`` writes. From the tracker's own fixations, pymovements
(Krakowczyk et al., 2023, https://doi.org/10.1145/3588015.3590134) computes the
reading measures of every word in every trial. The recipe was last checked with
pymovements 0.28.0, the first release with ``compute_reading_measures``.
pymovements has not reached version 1.0, so a later release may need changes
here.

Requirements:

    pip install "pymovements>=0.28"

Usage:

    python examples/analyse_pymovements.py s01.asc interest_areas.csv measures.csv

A binocular recording needs ``--eye left`` or ``--eye right``. With
``--spaces split``, a fixation on the space between two words counts for the
nearer word (see :func:`reading_measures`).
"""

from __future__ import annotations

import argparse
import re
import warnings
from pathlib import Path

import polars as pl
import pymovements as pm
from pymovements.measure.reading import compute_reading_measures

EYES = ("left", "right")
SPACES = ("none", "split")

# readsync opens each trial with "TRIALID <passage>" before its drift check and
# closes it with "TRIAL_RESULT <code>" after its questions, or as soon as it
# stops early, so the two messages bracket the trial's recording.
_TRIALID = re.compile(r"TRIALID\s+(\S+)")
_TRIAL_RESULT = re.compile(r"TRIAL_RESULT\s+(-?\d+)\s*")
# EyeLinkMarkerSink writes "passage_onset" when the passage is drawn and
# "passage_offset" when it is cleared. Recording starts about 200 ms before the
# first, while the reader still looks at the drift-check target, and stops about
# 100 ms after the second.
_PASSAGE = re.compile(r"passage_(onset|offset)\s")
# pymovements names the fixations that it reads from EFIX lines this way.
_FIXATION = "fixation_eyelink"
_CSV_COLUMNS = ("passage", "word", "text", "line", "x1", "y1", "x2", "y2")


def reading_measures(
    asc: str | Path,
    interest_areas: str | Path,
    eye: str | None = None,
    spaces: str = "none",
) -> pl.DataFrame:
    """Return pymovements' reading measures for every word of every trial.

    Each trial runs from a ``TRIALID`` message, which names its passage, to
    the ``TRIAL_RESULT`` message that closes it. Its fixations are those that
    start while the passage is shown, from the ``passage_onset`` message to
    the ``passage_offset`` message, both of which
    :class:`readsync.markers.EyeLinkMarkerSink` writes into the data file. A
    fixation in progress when the passage appears, usually the one on the
    drift-check target, is left out, and one in progress when the passage is
    cleared ends there. A trial that stopped early has no ``passage_offset``,
    and the data file does not record the stop, so its fixations run on to
    the end of recording, about 100 ms later. The fixations are the tracker's
    own, each placed at the mean gaze of its samples and assigned to the word
    box that contains it.

    Parameters
    ----------
    asc:
        The session's EyeLink data file, converted to ASC by edf2asc with its
        default settings, which keep the samples, the events and the messages.
    interest_areas:
        The interest-area CSV of the session's passages, as
        :func:`readsync.export.interest_areas_to_csv` writes it.
    eye:
        The eye whose fixations are used, ``"left"`` or ``"right"``. A
        binocular recording holds the fixations of both eyes, so it needs one
        named. A monocular recording uses the eye recorded. If ``eye`` is
        given, it must name that eye.
    spaces:
        How a fixation on the space between two words is counted. With
        ``"none"``, the default, the boxes are readsync's own, with which the
        session also assigned gaze to words: the space belongs to no word, and
        pymovements leaves a fixation there out of the reading sequence. With
        ``"split"``, consecutive boxes on a line are widened to meet in the
        middle of the space between them, as Eyekit's ``autopad`` divides it,
        so a fixation on a space counts for the nearer word. Unlike Eyekit's
        ``autopad``, ``"split"`` leaves the outer edges of each line where
        they are, so a fixation beyond either end of a line still belongs to
        no word.

    Returns
    -------
    polars.DataFrame
        One row per word of each trial, in the order of the trials and the
        words. ``trial`` counts the trials from 1 in the order recorded, as
        the names of the interest-area sets do, and ``passage`` names the
        trial's passage. ``trial_result`` is the trial's ``TRIAL_RESULT``: 0
        for a trial that ran to its end and -1 for one that stopped early,
        whose words after the stop count as never fixated. ``word_index`` is
        the CSV's ``word``, counted from 0, and ``word`` is the CSV's
        ``text``. The other columns are pymovements' measures. Durations are
        offset minus onset, one sample shorter than the EyeLink's own figure
        (1 ms at 1000 Hz). ``FFD`` and ``FPRT`` are 0 for a word first fixated
        after a word to its right, and ``skipped`` marks a word never fixated,
        so first-pass skipping is ``FPF == 0``. The landing position ``LP``
        is the letter, counted from 1, under the word's first fixation in any
        pass. A word first fixated after a word to its right can therefore
        have an ``LP`` although its ``FFD`` is 0, so first-pass landing
        positions need ``FPF == 1``. ``LP`` is 0 for a word never fixated and,
        with ``spaces="split"``, null when the word's first fixation fell on a
        space.

    Raises
    ------
    ValueError
        For an unknown ``eye`` or ``spaces``, a binocular recording without
        ``eye`` or an ``eye`` that was not recorded. For a recording without
        trial messages, with trial messages that do not pair up or cannot be
        read, or without ``passage_onset`` messages, as from a session run
        without ``EyeLinkMarkerSink``. For a recording without fixations while
        its passages were shown, with a trial that has no fixations of
        ``eye``, or with fixations that have no samples of ``eye`` to place
        them, as in a file that edf2asc converted without samples. For a CSV
        that lacks readsync's columns or a passage, has an empty cell or a
        cell that is not a whole number where readsync writes one, or gives a
        word two different boxes.

    Warns
    -----
    UserWarning
        For a recording that was cut off inside its last trial, which then
        has no ``TRIAL_RESULT``. That trial is left out.
    """
    if eye is not None and eye not in EYES:
        raise ValueError(f"eye must be 'left', 'right' or None, got {eye!r}")
    if spaces not in SPACES:
        raise ValueError(f"spaces must be 'none' or 'split', got {spaces!r}")
    gaze = pm.gaze.from_asc(
        asc,
        events=True,
        messages=[r"^TRIALID\s", r"^TRIAL_RESULT\s", r"^passage_(?:onset|offset)\s"],
    )
    trials = _trials(gaze.messages)
    fixations = _in_trials(gaze.events.frame.filter(pl.col("name") == _FIXATION), trials)
    eye = _eye(fixations, eye)
    lacking = sorted(
        set(fixations["trial"].to_list())
        - set(fixations.filter(pl.col("eye") == eye)["trial"].to_list())
    )
    if lacking:
        raise ValueError(
            f"trial {lacking[0]} holds no fixation of the {eye} eye, only of the other, so the "
            f"{eye} eye's measures would count all its words as never fixated"
        )

    # pymovements 0.28 places an event at the mean of the first two components
    # of a sample column, which in a binocular recording are the left eye's. It
    # also joins the result to the events by name, onset and offset, without the
    # eye, so two eyes' fixations with the same times would each be doubled. The
    # chosen eye's fixations are therefore placed on their own, with its
    # components.
    first = 2 if gaze.n_components == 4 and eye == "right" else 0
    gaze.samples = gaze.samples.with_columns(
        pl.col("pixel").list.slice(first, 2).alias("eye_pixel")
    )
    gaze.events.frame = fixations.filter(pl.col("eye") == eye)
    gaze.compute_event_properties(("location", {"position_column": "eye_pixel"}), name=_FIXATION)
    # pymovements counts a fixation without a position as never made.
    x = pl.col("location").list.get(0)
    unplaced = gaze.events.frame.filter(x.is_null() | x.is_nan())
    if unplaced.height:
        raise ValueError(
            f"{unplaced.height} of the {eye} eye's {gaze.events.frame.height} fixations, the "
            f"first at {unplaced['onset'].min():.0f} ms, have no samples of that eye to place "
            "them: the data file was converted without samples, which edf2asc keeps by "
            "default, or the eyes recorded changed during the session"
        )

    table = _interest_areas(interest_areas, trials)
    boxes = pm.stimulus.TextStimulus(
        _boxes(table, spaces),
        aoi_column="text",
        start_x_column="area_x1",
        end_x_column="area_x2",
        start_y_column="y1",
        end_y_column="y2",
        trial_column="passage",
    )
    gaze.events.map_to_aois(boxes, verbose=False)
    # Every letter of a word in the fixed-width layout is (x2 - x1) / len(text)
    # pixels wide, so the letter under a fixation, and with it the landing
    # position, follows from the word's own box. A fixation on a space that
    # spaces="split" gave to the word lies on none of its letters.
    length = pl.col("text").str.len_chars()
    letter = (
        (pl.col("location_x") - pl.col("x1")) * length / (pl.col("x2") - pl.col("x1"))
    ).floor().cast(pl.Int64)
    fixations = gaze.events.frame.with_columns(
        pl.when(letter.is_between(0, length - 1)).then(letter).alias("char_idx")
    )

    # pymovements counts a landing position from the smallest char_idx of the
    # word in this table, and a fixation's char_idx counts within its word.
    words = table.select("passage", "word", "text", pl.lit(0).alias("char_idx"))
    per_trial = {
        trial: words.filter(pl.col("passage") == passage).drop("passage")
        for trial, passage in trials.select("trial", "passage").iter_rows()
    }
    measures = compute_reading_measures(
        fixations,
        per_trial,
        word_index_column="word",
        word_column="text",
        event_name=_FIXATION,
        group_columns=["trial"],
    )
    labels = ["trial", "passage", "trial_result"]
    return (
        measures.join(trials.select(labels), on="trial")
        .select(*labels, pl.exclude(labels))
        .sort("trial", "word_index")
    )


def _trials(messages: pl.DataFrame) -> pl.DataFrame:
    """One row per trial: its number, its passage, the time it opened, the
    times its passage was shown and hidden, and its ``TRIAL_RESULT``."""
    rows: list[dict[str, object]] = []
    opened: tuple[str, float] | None = None
    # The times of the open trial's first passage_onset and passage_offset.
    display: dict[str, float] = {}
    for time, content in messages.iter_rows():
        if match := _PASSAGE.match(content):
            if opened is not None:
                display.setdefault(match[1], time)
        elif match := _TRIALID.match(content):
            if opened is not None:
                raise ValueError(
                    f"the trial of passage {opened[0]!r} that opened at {opened[1]:.0f} ms is not "
                    f"closed by a TRIAL_RESULT before the next TRIALID, at {time:.0f} ms"
                )
            opened = (match[1], time)
            display = {}
        elif match := _TRIAL_RESULT.fullmatch(content):
            if opened is None:
                raise ValueError(f"the TRIAL_RESULT at {time:.0f} ms closes no trial")
            rows.append(
                {
                    "trial": len(rows) + 1,
                    "passage": opened[0],
                    "start": opened[1],
                    # A trial that stopped before its passage appeared has no
                    # passage_onset, so none of its fixations count. One that
                    # stopped while the passage was shown has no
                    # passage_offset, so its fixations count up to its
                    # TRIAL_RESULT.
                    "shown": display.get("onset"),
                    "hidden": display.get("offset", time),
                    "trial_result": int(match[1]),
                }
            )
            opened = None
        else:
            raise ValueError(f"cannot read the trial message {content!r} at {time:.0f} ms")
    if opened is not None:
        # readsync closes every trial it opens, even when the session stops
        # early, so only a crash or a lost link leaves a trial open. The trials
        # before it are complete, but its own end is unknown.
        cut = (
            f"the trial of passage {opened[0]!r} that opened at {opened[1]:.0f} ms has no "
            "TRIAL_RESULT, so the recording was cut off inside it"
        )
        if not rows:
            raise ValueError(f"{cut}, before any trial was complete")
        warnings.warn(f"{cut}, and that trial is left out", stacklevel=3)
    if not rows:
        raise ValueError("the recording holds no TRIALID message, so it has no trials")
    if all(row["shown"] is None for row in rows):
        raise ValueError(
            "the recording holds no passage_onset message, so when each passage appeared is "
            "unknown: readsync writes its markers into the data file only through "
            "EyeLinkMarkerSink"
        )
    return pl.DataFrame(rows, schema_overrides={"shown": pl.Float64, "hidden": pl.Float64})


def _in_trials(fixations: pl.DataFrame, trials: pl.DataFrame) -> pl.DataFrame:
    """The fixations that start while a trial's passage is shown, labelled with
    the trial's number and passage, each ending by the time the passage is
    cleared."""
    return (
        fixations.with_columns(pl.col("onset").cast(pl.Float64).alias("_onset"))
        .sort("_onset")
        .join_asof(
            trials.select("trial", "passage", "start", "shown", "hidden"),
            left_on="_onset",
            right_on="start",
            strategy="backward",
        )
        # A fixation in progress when the passage appears began on the
        # drift-check target, so it is left out. Shortened instead, it would
        # still be the trial's first fixation and take the first pass from
        # every word before the target. One in progress when the passage is
        # cleared began on the text, so it is cut short at passage_offset.
        .filter((pl.col("_onset") >= pl.col("shown")) & (pl.col("_onset") < pl.col("hidden")))
        .with_columns(
            offset=pl.min_horizontal("offset", pl.col("hidden").cast(fixations.schema["offset"]))
        )
        .with_columns(duration=pl.col("offset") - pl.col("onset"))
        .drop("_onset", "start", "shown", "hidden")
    )


def _eye(fixations: pl.DataFrame, eye: str | None) -> str:
    """The eye to analyse, checked against the eyes whose fixations were recorded."""
    eyes = sorted(set(fixations["eye"].to_list()))
    if not eyes:
        raise ValueError("the recording holds no fixation made while a passage was shown")
    if eye is None:
        if len(eyes) > 1:
            raise ValueError(
                "the recording holds fixations of both eyes, so choose the left or the right one"
            )
        return str(eyes[0])
    if eye not in eyes:
        raise ValueError(f"eye={eye!r}, but the recording holds only the {eyes[0]} eye's fixations")
    return eye


def _interest_areas(path: str | Path, trials: pl.DataFrame) -> pl.DataFrame:
    """readsync's word boxes, one row per word, checked against the trials."""
    # Read as text first, so that a passage id or a word that looks like a
    # number keeps its spelling.
    table = pl.read_csv(path, infer_schema=False)
    missing = [column for column in _CSV_COLUMNS if column not in table.columns]
    if missing:
        raise ValueError(
            f"{path} lacks the column(s) {', '.join(map(repr, missing))}, which readsync's "
            "interest-area CSV has"
        )
    numbers = ["word", "line", "x1", "y1", "x2", "y2"]
    table = table.with_columns(pl.col(numbers).cast(pl.Int64, strict=False))
    unreadable = [column for column in _CSV_COLUMNS if table[column].null_count()]
    if unreadable:
        raise ValueError(
            f"{path} has empty cells, or cells that are not whole numbers where readsync "
            f"writes one, in the column(s) {', '.join(map(repr, unreadable))}"
        )
    # A passage read in two trials has its rows in the CSV twice.
    table = table.unique(subset=list(_CSV_COLUMNS), keep="first", maintain_order=True)
    repeated = table.filter(pl.struct("passage", "word").is_duplicated())
    if repeated.height:
        passage, word = repeated.row(0)[:2]
        raise ValueError(f"{path} gives word {word} of passage {passage!r} two different boxes")
    absent = sorted(set(trials["passage"].to_list()) - set(table["passage"].to_list()))
    if absent:
        raise ValueError(f"{path} holds no words of the passage(s) {', '.join(map(repr, absent))}")
    return table


def _boxes(table: pl.DataFrame, spaces: str) -> pl.DataFrame:
    """The word table with the box that a fixation is tested against, from
    ``area_x1`` to ``area_x2``."""
    if spaces == "none":
        return table.with_columns(area_x1=pl.col("x1"), area_x2=pl.col("x2"))
    after_word_on_line = pl.col("line") == pl.col("line").shift(1).over("passage")
    before_word_on_line = pl.col("line") == pl.col("line").shift(-1).over("passage")
    return table.sort("passage", "word").with_columns(
        area_x1=pl.when(after_word_on_line)
        .then((pl.col("x2").shift(1).over("passage") + pl.col("x1")) / 2)
        .otherwise(pl.col("x1")),
        area_x2=pl.when(before_word_on_line)
        .then((pl.col("x2") + pl.col("x1").shift(-1).over("passage")) / 2)
        .otherwise(pl.col("x2")),
    )


def main(argv: list[str] | None = None) -> None:
    """Write the reading measures of a recording to a CSV."""
    parser = argparse.ArgumentParser(
        description="Write pymovements' reading measures for every word of a readsync "
        "EyeLink recording to a CSV."
    )
    parser.add_argument("asc", help="the EyeLink data file, converted to ASC with edf2asc")
    parser.add_argument("interest_areas", help="the session's interest-area CSV")
    parser.add_argument("out", help="the CSV to write the measures to")
    parser.add_argument(
        "--eye", choices=EYES, help="the eye to analyse, which a binocular recording needs"
    )
    parser.add_argument(
        "--spaces",
        choices=SPACES,
        default="none",
        help="'none' leaves a fixation on a space without a word, and 'split' gives it to "
        "the nearer word (default: none)",
    )
    args = parser.parse_args(argv)
    try:
        measures = reading_measures(args.asc, args.interest_areas, args.eye, args.spaces)
    except ValueError as exc:
        parser.error(str(exc))
    measures.write_csv(args.out)
    print(f"wrote {measures.height} rows, one for each word of each trial, to {args.out}")


if __name__ == "__main__":
    main()
