"""Run a full reading session on a real screen.

The example pseudonymises a participant, opens a PsychoPy window, presents
passages with word-level interest areas, asks each passage's comprehension
question (answer with the Y and N keys), records to an encrypted log and exports
the events, the interest areas and a quality report. Press the space bar to
advance through each passage. Escape stops the session, and what it recorded
is still exported.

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

from pathlib import Path

from readsync import (
    EventLog,
    FixedWidthLayout,
    NullTracker,
    PsychoPyPresenter,
    ReadingSession,
    SessionAborted,
    interest_areas_to_csv,
    load_stimulus_set,
    log_quality,
    log_to_csv,
    new_data_key,
    pseudonymise,
    quality_to_json,
)

SETS = Path(__file__).resolve().parent.parent / "src" / "readsync" / "stimulus_sets"
STIMULI = SETS / "naturalistic_en.json"


def main() -> None:
    # In a study, keep both keys in the institution's secrets store, apart from
    # the data. Here they are generated for the demonstration only.
    data_key = new_data_key()
    id_key = new_data_key()
    participant = pseudonymise("demo-participant", key=id_key)
    items = load_stimulus_set(STIMULI).items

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
    main()
