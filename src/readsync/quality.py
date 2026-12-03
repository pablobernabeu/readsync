"""Per-session data-quality report.

Every session should leave a record of how much gaze was captured, how much
was lost and what the calibration and drift checks reported, which are among
the items that the minimal reporting guideline for eye-tracking research asks
studies to report (Dunn et al., 2024, https://doi.org/10.3758/s13428-023-02187-1).
This module computes that report from the verified event log. It summarises the
gaze polled during each passage and the logged checks. The tracker's own data
file remains the full-rate record.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .storage import EventLog

__all__ = [
    "PassageQuality",
    "QualityReport",
    "log_quality",
    "quality_to_json",
    "session_quality",
]


@dataclass(frozen=True)
class PassageQuality:
    """Quality figures for one passage's recording.

    ``duration`` runs from the passage onset to its offset, so samples missing
    at the start or end of a passage count as lost. ``n_samples`` counts the
    polled samples and ``n_stale`` those that repeat the previous sample's
    tracker time, which happens when the tracker stops delivering new samples.
    A stale sample does not count as received, so a link that stalls shows in
    the figures that follow. ``observed_rate_hz`` is the number of intervals
    between new samples over the duration, and ``sample_loss`` is the share of
    the expected samples that did not arrive as new samples. Samples are
    expected at ``expected_rate_hz`` where it is given. Without it, an EyeLink
    or ``NullTracker`` session expects one sample per frame where the log
    records the frames, since those trackers deliver a new sample on every
    frame. Otherwise ``sample_loss`` is ``None``. ``largest_gap`` is the
    longest stretch without a new sample, including the stretches from the
    onset to the first sample and from the last new sample to the offset.
    ``invalid_proportion`` is the share of the polled samples marked invalid.
    ``complete`` is false for a passage whose offset never arrived, after a
    crash or an abort, and its figures then run to the last sample recorded.
    ``n_frames`` is the number of frames in the passage, on each of which the
    tracker was polled once, and ``dropped_frames`` is the number of frames
    the presenter reported dropped. Each is ``None`` where the log does not
    record it, as in older logs and for a passage whose offset never arrived.
    """

    passage: str
    duration: float
    n_samples: int
    n_invalid: int
    invalid_proportion: float
    observed_rate_hz: float
    sample_loss: float | None
    largest_gap: float
    n_stale: int
    complete: bool = True
    n_frames: int | None = None
    dropped_frames: int | None = None


@dataclass(frozen=True)
class QualityReport:
    """Quality figures for a whole session.

    ``status`` is the closing ``session_end`` status, ``completed`` or
    ``aborted``, or ``None`` when the log has no closing event, as after a crash
    that left the log cut short. ``n_planned`` is the number of passages the
    session set out to present. ``observed_rate_hz`` is the rate of new samples
    over the recorded passages. Over those passages, ``sample_loss`` is the
    share of the expected samples that did not arrive as new samples, with the
    samples expected as in :class:`PassageQuality`. Without
    ``expected_rate_hz``, it covers only the passages with a ``sample_loss``
    of their own, so a passage whose offset never arrived is left out.
    Because the session polls once per display frame, this measures the
    polled stream, while the tracker's data file holds the full-rate record.
    ``calibration`` and ``drift_errors`` collect the logged tracker checks,
    and ``n_responses`` and ``n_correct`` summarise the comprehension record.
    """

    participant: str | None
    session: str | None
    status: str | None
    n_planned: int | None
    n_passages: int
    n_samples: int
    invalid_proportion: float
    observed_rate_hz: float
    expected_rate_hz: float | None
    sample_loss: float | None
    largest_gap: float
    n_stale: int
    calibration: list[str]
    drift_errors: list[float | None]
    n_responses: int
    n_correct: int
    passages: list[PassageQuality]


# The backends, as ``describe`` records them in ``session_start``, of the
# trackers that deliver samples at least as fast as a display refreshes.
# Without a rate, only their passages expect one new sample per frame.
_PER_FRAME_BACKENDS = ("eyelink", "null")


def _expected_samples(duration: float, rate_hz: float) -> float:
    """Samples expected over ``duration`` when the first falls at the onset."""
    return duration * rate_hz + 1.0


def _refuse_low_rate(passages: list[PassageQuality], rate_hz: float) -> None:
    """Raise ``ValueError`` when a passage shows ``rate_hz`` to be too low.

    Frame times jitter around the nominal rate, so the loss is clamped at
    zero. A rate below the one at which new samples arrived would therefore
    report no loss, whatever was lost. A passage with more new samples than
    the rate allows shows that the rate is too low. The allowance adds 2% to
    the rate, for a display that runs slightly fast, and one sample, for the
    timing of a short passage's first and last frames.
    """
    for p in passages:
        new = p.n_samples - p.n_stale
        if new > _expected_samples(p.duration, 1.02 * rate_hz) + 1:
            raise ValueError(
                f"passage {p.passage!r} received {new} new samples in {p.duration} s, "
                f"more than expected_rate_hz={rate_hz} allows, so its loss would read "
                "as zero. Pass the lower of the display's refresh rate and the rate at "
                "which the tracker delivers new samples."
            )


def _passage_quality(
    passage: str,
    onset: float,
    gaze: list[dict[str, Any]],
    *,
    offset: float | None,
    expected_rate_hz: float | None,
    frames: int | None = None,
    dropped_frames: int | None = None,
    sample_per_frame: bool = False,
) -> PassageQuality:
    times = [float(e["t"]) for e in gaze]
    end = offset if offset is not None else (times[-1] if times else onset)
    duration = max(0.0, end - onset)
    tracker_times = [e.get("tracker_t") for e in gaze]
    # A sample that repeats the previous sample's tracker time carries no new
    # gaze, as when the link stops delivering samples and the newest one keeps
    # being returned. It is counted as stale and left out of the loss, the
    # gaps and the rate.
    new = [
        times[i]
        for i in range(len(gaze))
        if i == 0 or tracker_times[i] is None or tracker_times[i] != tracker_times[i - 1]
    ]
    bounds = [onset, *new, end]
    gaps = [b - a for a, b in zip(bounds, bounds[1:], strict=False)]
    invalid = sum(1 for e in gaze if not e.get("valid", True))
    loss = None
    if expected_rate_hz is not None:
        loss = max(0.0, 1.0 - len(new) / _expected_samples(duration, expected_rate_hz))
    elif frames is not None and sample_per_frame:
        loss = 1.0 - len(new) / frames
    return PassageQuality(
        passage=passage,
        duration=round(duration, 3),
        n_samples=len(gaze),
        n_invalid=invalid,
        invalid_proportion=round(invalid / len(gaze), 4) if gaze else 0.0,
        observed_rate_hz=round((len(new) - 1) / duration, 1)
        if duration > 0 and len(new) > 1
        else 0.0,
        sample_loss=round(loss, 4) if loss is not None else None,
        largest_gap=round(max(gaps), 4) if gaps else 0.0,
        n_stale=len(gaze) - len(new),
        complete=offset is not None,
        n_frames=frames,
        dropped_frames=dropped_frames,
    )


def session_quality(
    events: Sequence[dict[str, Any]], *, expected_rate_hz: float | None = None
) -> QualityReport:
    """Compute a :class:`QualityReport` from a session's events.

    ``events`` is the verified list from :meth:`readsync.storage.EventLog.events`
    or :func:`log_quality`, from one session. Gaze samples are grouped by the
    passage being read, using the passage onset and offset events, so
    between-passage intervals do not count as loss, while missing samples
    anywhere within a passage do. A passage whose offset never arrived, from a
    crashed or aborted session, is still reported, marked incomplete.

    Events that hold more than one ``session_start`` raise ``ValueError``.
    Because a session refuses a log that already holds records, a session that
    crashed and its restart have separate logs, each with its own report. A
    log written by readsync 0.1.0, which appended every session of a
    participant to one log without a session identifier, is still reported
    whole.

    The samples expected in a passage come from ``expected_rate_hz`` when it
    is given. Without it, they come from the frames recorded with the
    passage's offset, one sample per frame, since the session polls the
    tracker once per frame. The frames are used only when ``session_start``
    gives the tracker's backend as ``eyelink`` or ``null``, which
    ``EyeLinkTracker`` and ``NullTracker`` record. Those trackers deliver
    samples at least as fast as a display refreshes. On a slower tracker,
    such as a ``WebcamTracker``, the frames without a new sample would count
    as lost. For any other tracker, for a log that records no tracker and for
    a log that records no frames, ``sample_loss`` is ``None`` unless
    ``expected_rate_hz`` is given.

    ``expected_rate_hz`` must be a finite positive rate when given. Pass the lower of
    the display's refresh rate and the rate at which the tracker delivers new
    samples. For an EyeLink that samples faster than the display refreshes,
    that is the refresh rate. For a ``WebcamTracker``, it is the lowest of the
    refresh rate, the tracker's ``max_rate_hz`` and the camera's frame rate.
    A passage that received more new samples than ``expected_rate_hz``
    allows, after 2% is added to the rate and one sample to the count, raises
    ``ValueError``, because its loss would otherwise read as zero. The
    allowance is for frame timing, so a rate up to about 2% too low, or more
    for a passage of a second or two, still reports no loss. Heavy loss can
    still hide a rate that is too low, since the new samples then arrive more
    slowly than the true rate, so measure the rate on the display used.
    """
    if expected_rate_hz is not None and not (
        math.isfinite(expected_rate_hz) and expected_rate_hz > 0
    ):
        raise ValueError(
            f"expected_rate_hz must be a finite positive rate when given, got {expected_rate_hz!r}"
        )
    participant: str | None = None
    session: str | None = None
    status: str | None = None
    n_planned: int | None = None
    calibration: list[str] = []
    drift_errors: list[float | None] = []
    n_responses = 0
    n_correct = 0
    passages: list[PassageQuality] = []
    current: str | None = None
    onset = 0.0
    gaze: list[dict[str, Any]] = []
    started = False
    sample_per_frame = False
    for event in events:
        kind = event.get("type")
        if kind == "session_start":
            # A report headed by one session's identifier, status and plan
            # would misdescribe the passages of another. readsync 0.1.0 wrote
            # no identifier and appended each session of a participant to
            # the same log, so such a log is still reported whole.
            if started and (
                session is not None
                or event.get("session") is not None
                or str(event.get("participant")) != participant
            ):
                raise ValueError(
                    "the events hold more than one session, so report each session's "
                    "log separately"
                )
            started = True
            participant = str(event.get("participant"))
            session = event.get("session")
            planned = event.get("planned")
            n_planned = len(planned) if isinstance(planned, list) else None
            tracker = event.get("tracker")
            sample_per_frame = (
                isinstance(tracker, dict) and tracker.get("backend") in _PER_FRAME_BACKENDS
            )
        elif kind == "session_end":
            status = event.get("status")
        elif kind == "calibration":
            calibration.append(str(event.get("detail")))
        elif kind == "drift_check":
            error = event.get("error")
            drift_errors.append(float(error) if error is not None else None)
        elif kind == "passage_onset":
            if current is not None:
                passages.append(
                    _passage_quality(
                        current, onset, gaze, offset=None, expected_rate_hz=expected_rate_hz
                    )
                )
            current = str(event.get("passage"))
            onset = float(event.get("t", 0.0))
            gaze = []
        elif kind == "gaze" and current is not None:
            gaze.append(event)
        elif kind == "passage_offset" and current is not None:
            frames = event.get("frames")
            dropped = event.get("dropped_frames")
            passages.append(
                _passage_quality(
                    current,
                    onset,
                    gaze,
                    offset=float(event.get("t", onset)),
                    expected_rate_hz=expected_rate_hz,
                    frames=int(frames) if frames is not None else None,
                    dropped_frames=int(dropped) if dropped is not None else None,
                    sample_per_frame=sample_per_frame,
                )
            )
            current, gaze = None, []
        elif kind == "response":
            n_responses += 1
            n_correct += bool(event.get("correct"))
    if current is not None:
        passages.append(
            _passage_quality(current, onset, gaze, offset=None, expected_rate_hz=expected_rate_hz)
        )
    if expected_rate_hz is not None:
        _refuse_low_rate(passages, expected_rate_hz)
    n_samples = sum(p.n_samples for p in passages)
    n_new = sum(p.n_samples - p.n_stale for p in passages)
    invalid = sum(p.n_invalid for p in passages)
    # Every passage counts towards the session figures, including one that
    # recorded no samples, so a passage with no data shows up as loss.
    total_duration = sum(p.duration for p in passages)
    intervals = sum(max(p.n_samples - p.n_stale - 1, 0) for p in passages)
    observed = intervals / total_duration if total_duration > 0 else 0.0
    loss = None
    if expected_rate_hz is not None and passages:
        expected = sum(_expected_samples(p.duration, expected_rate_hz) for p in passages)
        loss = max(0.0, 1.0 - n_new / expected)
    elif expected_rate_hz is None:
        # Without a rate, only the passages whose own loss used their frames
        # have known expected samples. That leaves out a passage whose offset
        # never arrived and the passages of any tracker other than the
        # EyeLink and the NullTracker.
        framed = [
            (p.n_samples - p.n_stale, p.n_frames)
            for p in passages
            if p.n_frames is not None and p.sample_loss is not None
        ]
        if framed:
            loss = 1.0 - sum(received for received, _ in framed) / sum(n for _, n in framed)
    return QualityReport(
        participant=participant,
        session=session,
        status=status,
        n_planned=n_planned,
        n_passages=len(passages),
        n_samples=n_samples,
        invalid_proportion=round(invalid / n_samples, 4) if n_samples else 0.0,
        observed_rate_hz=round(observed, 1),
        expected_rate_hz=expected_rate_hz,
        sample_loss=round(loss, 4) if loss is not None else None,
        largest_gap=max((p.largest_gap for p in passages), default=0.0),
        n_stale=sum(p.n_stale for p in passages),
        calibration=calibration,
        drift_errors=drift_errors,
        n_responses=n_responses,
        n_correct=n_correct,
        passages=passages,
    )


def quality_to_json(report: QualityReport, path: str | Path) -> Path:
    """Write ``report`` as JSON beside the session's exports and return the path."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return out


def log_quality(
    log: EventLog, *, expected_rate_hz: float | None = None
) -> QualityReport:
    """Decrypt and verify ``log``, then compute its quality report.

    Without ``expected_rate_hz``, the loss of an EyeLink or ``NullTracker``
    session is measured against the frames polled, one sample per frame,
    since those trackers deliver a new sample on every frame. Any other
    tracker, such as a ``WebcamTracker``, needs ``expected_rate_hz`` for a
    loss figure, as does a log that records no frames. :func:`session_quality`
    says which rate to pass.

    Raises the same errors as :func:`readsync.export.log_to_csv` if the log
    fails verification.
    """
    return session_quality(log.events(), expected_rate_hz=expected_rate_hz)
