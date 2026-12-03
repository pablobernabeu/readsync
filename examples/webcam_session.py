"""Run a reading session with a webcam in place of the eye-tracker.

A session needs only a different tracker. A :class:`WebcamTracker` driving a
camera and a gaze estimator takes the place of ``EyeLinkTracker``, and the
presentation, the encrypted log and the export work as before.

The passages come from the frequency set that ships with readsync. The session
shows one presentation list, which holds one member of each matched pair in the
set. --list chooses the list, and --seed fixes the order, which is new on each
run without it. The session records the order in its session_start event. A
study passes each participant's running number as --list, so that the lists
rotate across participants, and gives each participant a seed of their own.

    python examples/webcam_session.py --list 0 --seed 1

Requirements:

    pip install -e ".[present,webcam]"   # from the repository root: PsychoPy and MediaPipe

Fetch the FaceLandmarker model into models/ first, as models/README.md
describes.

The estimator needs a calibration for each participant, fitted before the
session. The placeholder below is fitted from a few synthetic points so that the
script runs as a check of the set-up. A study fits a ``HeadAwareGazeModel`` from
the reader's own eyes, as examples/webcam_live_demo.py does, and passes it as
``model``. It also passes the calibration's outcome, such as the model's
cross-validated error, to ``WebcamTracker`` as ``calibration_note``. The session
logs the note as its calibration event, and its ``session_start`` event records
the tracker's settings, the fitted map and the SHA-256 of the model file.

Without a camera, the session stops with an error before it writes any record.
To try the script without one, pass ``frame_timeout=None`` to ``WebcamTracker``,
and the session then completes and records no gaze.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from readsync import (
    EventLog,
    FixedWidthLayout,
    PsychoPyPresenter,
    ReadingSession,
    WebcamTracker,
    load_bundled_set,
    log_to_csv,
    new_data_key,
    pseudonymise,
)
from readsync.webcam import AffineCalibration, MediaPipeIrisEstimator

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent / "models" / "face_landmarker.task"


def _placeholder_calibration() -> AffineCalibration:
    # Stand-in only. A real study fits this from the reader's own eye while they
    # look at known screen positions. These synthetic pairs map a centred iris
    # feature to the middle of the screen.
    features = [(0.4, 0.4), (0.6, 0.4), (0.4, 0.6), (0.6, 0.6), (0.5, 0.5)]
    targets = [(0.3, 0.3), (0.7, 0.3), (0.3, 0.7), (0.7, 0.7), (0.5, 0.5)]
    return AffineCalibration.fit(features, targets)


def main(list_number: int = 0, seed: int | None = None) -> None:
    """Run one session over presentation list ``list_number``, ordered by ``seed``."""
    # In a study, keep both keys apart from the data.
    data_key = new_data_key()
    participant = pseudonymise("demo-participant", key=new_data_key())
    items = load_bundled_set("controlled_freq_en").presentation_list(list_number, seed=seed)

    size = (1280, 720)
    layout = FixedWidthLayout(char_width=16, line_height=40, max_chars_per_line=70, x0=80, y0=320)

    estimator = MediaPipeIrisEstimator(
        calibration=_placeholder_calibration(), model_path=str(MODEL)
    )
    tracker = WebcamTracker(
        estimator=estimator,
        screen_size=size,
        max_rate_hz=30.0,
        calibration_note="placeholder affine map fitted to synthetic points",
    )

    log = EventLog(f"data/{participant}-s1.log", key=data_key)
    session = ReadingSession(
        participant=participant,
        tracker=tracker,
        presenter=PsychoPyPresenter(size=size, fullscreen=False),
        log=log,
        layout=layout,
    )

    result = session.run_items(items)
    out = log_to_csv(log, f"export/{participant}-s1.csv")
    print(f"recorded {result.n_events} events for {result.participant}")
    print(f"exported to {out}")


if __name__ == "__main__":
    # The raw formatter keeps the docstring's paragraphs and its indented
    # commands, which the default formatter runs into one paragraph.
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--list", type=int, default=0,
                        help="presentation list to show. Each list holds one member of each "
                             "matched pair, and a participant's running number can be given "
                             "directly")
    parser.add_argument("--seed", type=int, default=None,
                        help="seed that fixes the order of the passages. Without it, the order "
                             "differs on each run. The log records the order")
    args = parser.parse_args()
    main(args.list, args.seed)
