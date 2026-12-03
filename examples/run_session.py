"""Run a full reading session on a real screen.

The example pseudonymises a participant, opens a PsychoPy window, presents
passages with word-level interest areas, asks each passage's comprehension
question (answer with the Y and N keys), records to an encrypted log and exports
the events, the interest areas and a quality report. Press the space bar to
advance through each passage. Escape stops the session, and what it recorded
is still exported.

The passages are the naturalistic set that ships with readsync, so a copy of
this script also runs outside the repository. The session shows them in an
order fixed by --seed, or in a new order on each run without it, and records
the order in its session_start event. In a set of matched pairs, such as
controlled_freq_en, --list chooses the presentation list, which holds one
member of each pair. A study passes each participant's running number as
--list, so that the lists rotate across participants, and gives each
participant a seed of their own. The naturalistic set has no pairs, so every
list holds all of its passages.

    python examples/run_session.py --list 0 --seed 1

Requirements:

    pip install -e ".[present]"      # from the repository root: PsychoPy and a display

PsychoPy 2026.2 needs Python 3.10 to 3.12.

NullTracker stands in for the eye-tracker, so the example runs on any machine
with a screen. With an EyeLink, the tracker is an EyeLinkTracker whose
screen_size matches the window. Open the presenter full screen at the display's
resolution, which on a Retina display is the resolution it looks like. Pass
EyeLinkMarkerSink(tracker) as the marker sink, so that the markers reach the
data file. To calibrate in the presenter's window, as SR
Research's PsychoPy examples do, install the psychopy-eyelink-coregraphics
package from PyPI and give the tracker
graphics_factory=lambda link: EyeLinkCoreGraphicsPsychoPy(link, presenter.window).
Without it, pylink's built-in graphics need SDL2 libraries from the EyeLink
Developers Kit and draw in a full-screen window of their own.
examples/webcam_session.py shows the webcam tracker in the same place.
"""

from __future__ import annotations

import argparse

from readsync import (
    EventLog,
    FixedWidthLayout,
    NullTracker,
    PsychoPyPresenter,
    ReadingSession,
    SessionAborted,
    interest_areas_to_csv,
    load_bundled_set,
    log_quality,
    log_to_csv,
    new_data_key,
    pseudonymise,
    quality_to_json,
)


def main(list_number: int = 0, seed: int | None = None) -> None:
    """Run one session over presentation list ``list_number``, ordered by ``seed``."""
    # In a study, keep both keys in the institution's secrets store, apart from
    # the data. Here they are generated for the demonstration only.
    data_key = new_data_key()
    id_key = new_data_key()
    participant = pseudonymise("demo-participant", key=id_key)
    items = load_bundled_set("naturalistic_en").presentation_list(list_number, seed=seed)

    size = (1280, 720)
    layout = FixedWidthLayout(char_width=16, line_height=40, max_chars_per_line=70, x0=80, y0=320)

    log = EventLog(f"data/{participant}-s1.log", key=data_key)
    session = ReadingSession(
        participant=participant,
        # The synthetic gaze from NullTracker exercises the screen path without a
        # device.
        tracker=NullTracker(width=size[0], height=size[1]),
        presenter=PsychoPyPresenter(size=size, fullscreen=False),
        log=log,
        layout=layout,
    )

    try:
        result = session.run_items(items)
    except SessionAborted:
        # The session has closed and logged its end as aborted.
        print("the session was stopped with Escape")
    else:
        print(f"recorded {result.n_events} events for {result.participant}")
    out = log_to_csv(log, f"export/{participant}-s1.csv")
    interest_areas_to_csv(items, "export/interest_areas.csv", layout, log=log)
    # No rate is given, so each passage's loss is measured against the frames
    # it polled, which its passage_offset records. One new sample per frame is
    # right for NullTracker, which returns a sample at every frame, and for an
    # EyeLink, which samples faster than a display refreshes. A fixed rate
    # would be wrong on any display that does not refresh at that rate.
    report = log_quality(log)
    report_path = quality_to_json(report, f"export/{participant}-s1.quality.json")
    print(f"comprehension: {report.n_correct}/{report.n_responses} correct")
    print(f"exported to {out}; quality report at {report_path}")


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
