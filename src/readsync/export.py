"""Export session data for analysis.

readsync records and synchronises, and leaves analysis to established tools.
This module writes the decrypted, verified event log to a CSV with one row per
event, and the interest areas of a set of passages to a CSV with one row per
word. The second file carries the geometry that the session used for its word
and region events, so fixations detected later, from the tracker's own data
file, can be assigned to the same boxes. Given the session's log, the
interest-area export takes the layout from the log and checks the passages
against it.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from .stimuli import StimulusItem
from .storage import EventLog
from .text import FixedWidthLayout, Passage, Region, interest_areas

__all__ = ["events_to_csv", "interest_area_rows", "interest_areas_to_csv", "log_to_csv"]

INTEREST_AREA_COLUMNS = (
    "passage", "word", "text", "line", "x1", "y1", "x2", "y2", "region", "layer", "role",
)


def _columns(events: Sequence[dict[str, Any]]) -> list[str]:
    seen: dict[str, None] = {}
    for event in events:
        for key in event:
            seen.setdefault(key, None)
    # Put the common keys first for readability.
    preferred = [
        k
        for k in ("type", "t", "tracker_t", "passage", "word", "x", "y", "valid")
        if k in seen
    ]
    rest = [k for k in seen if k not in preferred]
    return preferred + rest


def _cell(value: Any) -> Any:
    """Lists and mappings, such as the planned passages, are written as JSON."""
    return json.dumps(value) if isinstance(value, (list, dict)) else value


def events_to_csv(
    events: Iterable[dict[str, Any]], path: str | Path, *, include_start_time: bool = False
) -> Path:
    """Write event dicts to a CSV, one row per event, and return the path.

    ``events`` is read once, so it can be a generator. Because the CSV is not
    encrypted, a ``started_utc`` field is left out of every event unless
    ``include_start_time`` is true. ``session_start`` uses it for the date and
    time of the session, which could let anyone who knows when a participant
    came pick out their session.
    """
    # The columns and the rows both come from this one reading of the events.
    rows = [
        {k: v for k, v in event.items() if include_start_time or k != "started_utc"}
        for event in events
    ]
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cols = _columns(rows)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({k: _cell(v) for k, v in row.items()} for row in rows)
    return out


def log_to_csv(log: EventLog, path: str | Path, *, include_start_time: bool = False) -> Path:
    """Decrypt and verify ``log``, then write it to CSV.

    Raises :class:`readsync.security.DecryptionError` or
    :class:`readsync.storage.IntegrityError` if the log fails verification, so a
    tampered log halts the export. The session's start time is left out unless
    ``include_start_time`` is true, as in :func:`events_to_csv`.
    """
    return events_to_csv(log.events(), path, include_start_time=include_start_time)


def _layout_from_log(
    items: Iterable[StimulusItem | Passage], layout: FixedWidthLayout | None, log: EventLog
) -> FixedWidthLayout:
    """Return the layout that ``log`` records, once ``layout``, where given, and
    the text of every passage in ``items`` have been checked against the log."""
    starts = [event for event in log.events() if event.get("type") == "session_start"]
    if not starts:
        raise ValueError("the log holds no session_start event, so it records no layout")
    if len(starts) > 1:
        raise ValueError(
            f"the log holds {len(starts)} session_start events, so it is not one session's log"
        )
    logged = starts[0].get("layout")
    if not isinstance(logged, dict):
        raise ValueError(
            "the log does not record the session's layout, as in a log written before "
            "readsync recorded it, so leave out the log and pass the layout that the session used"
        )
    if layout is None:
        names = {field.name for field in dataclasses.fields(FixedWidthLayout)}
        if set(logged) != names:
            raise ValueError(
                f"the logged layout has the fields {sorted(logged)}, which do not match "
                f"FixedWidthLayout's {sorted(names)}"
            )
        layout = FixedWidthLayout(**logged)
    else:
        given = dataclasses.asdict(layout)
        changed = sorted(k for k in given.keys() | logged.keys() if given.get(k) != logged.get(k))
        if changed:
            detail = ", ".join(
                f"{k} {given.get(k)!r} given, {logged.get(k)!r} logged" for k in changed
            )
            raise ValueError(f"the layout differs from the one the session logged: {detail}")
    # A stimulus file edited after the session can keep its ids while its words,
    # and with them the boxes, move. The hash of each text ties it to the session.
    hashes = starts[0].get("passages_sha256")
    hashes = hashes if isinstance(hashes, dict) else {}
    for item in items:
        passage = item.passage if isinstance(item, StimulusItem) else item
        if passage.id not in hashes:
            raise ValueError(f"passage {passage.id!r} is not among the passages the log records")
        if hashes[passage.id] != hashlib.sha256(passage.text.encode("utf-8")).hexdigest():
            raise ValueError(
                f"the text of passage {passage.id!r} does not match the SHA-256 digest "
                "that the session logged for it"
            )
    return layout


def interest_area_rows(
    items: Iterable[StimulusItem | Passage],
    layout: FixedWidthLayout | None = None,
    *,
    log: EventLog | None = None,
) -> list[dict[str, Any]]:
    """One row per word: its passage, index, text, line and box, and its region.

    ``layout`` must be the one the session used. Without ``log``, it defaults to
    :class:`readsync.text.FixedWidthLayout`, as in the session.

    Given the session's ``log``, which is verified as it is read, ``layout``
    defaults to the layout the session logged, and the layout and the text of
    each passage are checked against the log. ``ValueError`` is raised when the
    layout differs from the logged one or the log records none, as in a log
    written before readsync recorded it. It is also raised when the log has no
    digest for a passage, or the SHA-256 digest of its text differs from the
    logged one.

    Words outside every annotated region have empty region fields, and a word
    inside several overlapping regions lists them all, joined by ``|`` in
    annotation order. ``line`` counts from 0, as ``word`` does. ``items`` is
    read once, so it can be a generator.
    """
    # The check against the log and the rows both need every item.
    items = list(items)
    if log is not None:
        layout = _layout_from_log(items, layout, log)
    layout = layout if layout is not None else FixedWidthLayout()
    rows: list[dict[str, Any]] = []
    for item in items:
        passage = item.passage if isinstance(item, StimulusItem) else item
        regions: list[Region] = item.regions if isinstance(item, StimulusItem) else []
        for area in interest_areas(passage.words, layout):
            here = [r for r in regions if r.contains_word(area.word.index)]
            rows.append(
                {
                    "passage": passage.id,
                    "word": area.word.index,
                    "text": area.word.text,
                    "line": (area.y1 - layout.y0) // layout.line_height,
                    "x1": area.x1,
                    "y1": area.y1,
                    "x2": area.x2,
                    "y2": area.y2,
                    "region": "|".join(r.id for r in here),
                    "layer": "|".join(r.layer for r in here),
                    "role": "|".join(r.role for r in here),
                }
            )
    return rows


def interest_areas_to_csv(
    items: Iterable[StimulusItem | Passage],
    path: str | Path,
    layout: FixedWidthLayout | None = None,
    *,
    log: EventLog | None = None,
) -> Path:
    """Write the word interest areas of ``items`` to a CSV and return the path.

    ``items``, ``layout`` and ``log`` are as for :func:`interest_area_rows`, and
    the file is written only once every check has passed.
    """
    rows = interest_area_rows(items, layout, log=log)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(INTEREST_AREA_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return out
