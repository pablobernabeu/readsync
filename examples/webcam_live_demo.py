"""An on-screen webcam eye-tracking demo for a laptop.

The script runs the webcam path end to end without an eye-tracker or PsychoPy. It
calibrates against on-screen targets, shows reading passages with a live gaze dot
and the word under it, and records everything to an encrypted, tamper-evident log
that it exports to CSV. It uses readsync for the gaze signals, the head-aware
calibration, the interest areas, the log and the export, and OpenCV for the
camera and the window.

Calibration runs at two head angles by default (set with --poses), first with the
head straight and then turned a little to one side, so that the model can learn
how head yaw and pitch shift the mapping. Its error is estimated by
cross-validation that holds out each target at every head angle, and the
calibration can be redone before reading starts. While reading, the dot turns
amber and a note asks for a recalibration once the head turns more than 12 degrees
beyond the calibrated range. During blinks, the dot stays at its last position.
The log records each frame's own gaze estimate and a word entry when that estimate
first falls on a new word. Only the dot and the highlighted word are smoothed.
Each frame that the demo processes gives a gaze row, which is marked invalid
during a blink, when no face is found, when gaze falls off the window and once the
head has turned more than 12 degrees beyond the calibrated range. A row without an
estimate gives the reason in its detail. All events share one session clock,
including across recalibrations, and each calibration is logged with its
cross-validated error and the camera's resolution.

The passages come from the frequency set that ships with readsync, or from the
bundled set or stimulus file that --stimuli names. The demo shows one
presentation list, which holds one member of each matched pair in the set.
--list chooses the list, and --seed fixes the order, which is new on each run
without it. The log records the order in its session_start event.

Webcam gaze is coarse and noisy, so sit facing a light so that your face is evenly
lit, keep your head reasonably still and recalibrate when prompted.

Requirements:

    pip install -e ".[webcam]"       # from the repository root: OpenCV and MediaPipe

The MediaPipe FaceLandmarker model file has to be downloaded once. If it is
missing, the script prints where to get it. If its SHA-256 differs from the
digest that readsync pins, the script says so, prints the command that downloads
the pinned model and stops before opening the camera.

Controls:
    During calibration, look at each dot until it moves on.
    While reading, press SPACE for the next passage, C to recalibrate, ESC to stop.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import platform
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from readsync import (
    BUNDLED_SETS,
    EventLog,
    FixedWidthLayout,
    __version__,
    interest_areas,
    load_bundled_set,
    load_stimulus_set,
    locate,
    log_to_csv,
    new_data_key,
    pseudonymise,
)
from readsync.webcam import (
    FACE_LANDMARKER_SHA256,
    FACE_LANDMARKER_URL,
    GazeSignals,
    HeadAwareGazeModel,
    MediaPipeIrisEstimator,
    aggregate_signals,
    cross_validated_error,
)

WINDOW = "readsync webcam eye-tracking demo"
WIDTH, HEIGHT = 1280, 720
BACKGROUND = 30
FONT = cv2.FONT_HERSHEY_SIMPLEX

# A three by three grid of calibration targets, as fractions of the screen. The
# grid is shown once per head pose. Calibrating at more than one pose pools
# enough points for cross-validation and gives the head-aware model the range of
# head angles it needs to allow for a turn of the head.
_AXIS = (0.1, 0.5, 0.9)
CALIB_TARGETS = [(x, y) for y in _AXIS for x in _AXIS]
SETTLE_SECONDS = 0.7
SAMPLES_PER_TARGET = 20

# A plausible iris feature sits near [0, 1] horizontally and near 0 vertically.
# Values well outside this come from a lost face, so they give no gaze estimate.
FX_RANGE, FY_RANGE = (-0.6, 1.6), (-1.6, 1.6)
# An eye-aspect ratio below this is treated as a blink, during which the dot holds
# its position and the gaze rows are marked invalid. The ratio is computed in
# coordinates normalised by the frame's width and height, so its meaning depends
# on the camera's aspect ratio.
BLINK_OPENNESS = 0.15
# Gaze is marked invalid once the head is this far outside the calibrated range.
DRIFT_LIMIT_DEG = 12.0
# Flag a calibration whose cross-validated error exceeds this fraction of the screen.
MAX_CV_ERROR = 0.06
# Ridge penalty for the calibration fit.
RIDGE = 1e-3
# The weight of each new estimate in the exponential smoothing of the dot and the
# highlighted word. Lower is steadier but lags more. The log records each frame's
# own estimate.
EMA_ALPHA = 0.35
# Give up on a camera that stops returning frames rather than spin forever.
MAX_DROPPED_FRAMES = 300

# The layout of the passages on the screen, which the session's start records.
LAYOUT = FixedWidthLayout(char_width=20, line_height=54, max_chars_per_line=54, x0=90, y0=210)

HERE = Path(__file__).resolve().parent
DEFAULT_MODEL = HERE.parent / "models" / "face_landmarker.task"


def _read_rgb(cap: cv2.VideoCapture) -> tuple[np.ndarray | None, np.ndarray | None]:
    ok, bgr = cap.read()
    if not ok:
        return None, None
    return bgr, cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _provenance(passages: list) -> dict[str, object]:
    """What ``session_start`` records about the software and the materials.

    The fields are those that :class:`readsync.ReadingSession` records, computed
    in the same way. ``planned`` gives the passage ids in the order the passages
    are to be shown. ``load_stimulus_set`` refuses an id that appears twice, so
    each id names one text. The demo sends no markers, so its table of trigger
    codes is empty.
    """
    return {
        "planned": [p.id for p in passages],
        "trigger_codes": {},
        "passages_sha256": {
            p.id: hashlib.sha256(p.text.encode("utf-8")).hexdigest() for p in passages
        },
        "layout": asdict(LAYOUT),
        "software": {
            "readsync": __version__,
            "python": platform.python_version(),
            # The platform string gives the operating system, its release and the
            # processor, never the computer's name or its user.
            "platform": platform.platform(),
        },
    }


def _usable(signals: GazeSignals | None) -> bool:
    """True if a frame's signals are present, the eyes open and the feature plausible."""
    if signals is None or signals.openness < BLINK_OPENNESS:
        return False
    return FX_RANGE[0] <= signals.fx <= FX_RANGE[1] and FY_RANGE[0] <= signals.fy <= FY_RANGE[1]


def _unusable_reason(signals: GazeSignals | None) -> str:
    """Why a frame's signals give no gaze estimate, as its gaze row records it."""
    if signals is None:
        return "no face"
    return "blink" if signals.openness < BLINK_OPENNESS else "implausible feature"


def _summary(events: list[dict]) -> str:
    """The line printed at the end, with the share of gaze rows that are valid."""
    gaze = [e for e in events if e["type"] == "gaze"]
    valid = sum(1 for e in gaze if e.get("valid"))
    words = sum(1 for e in events if e["type"] == "word_enter")
    # Rounded half up, as the browser demo rounds it.
    percent = math.floor(100 * valid / max(1, len(gaze)) + 0.5)
    return (f"recorded {len(events)} events ({len(gaze)} gaze rows, {valid} trusted, "
            f"{percent}%, {words} word entries)")


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def _thumbnail(canvas: np.ndarray, bgr: np.ndarray, found: bool) -> None:
    canvas[10:118, 10:202] = cv2.resize(cv2.flip(bgr, 1), (192, 108))
    colour = (0, 200, 0) if found else (0, 0, 200)
    cv2.rectangle(canvas, (10, 10), (202, 118), colour, 2)
    cv2.putText(canvas, "eyes found" if found else "no eyes", (16, 134), FONT, 0.5, colour, 1)


def _prompt(lines: list[str]) -> None:
    """Show an instruction screen and wait for SPACE. ESC quits."""
    while True:
        canvas = np.full((HEIGHT, WIDTH, 3), BACKGROUND, np.uint8)
        for k, line in enumerate(lines):
            cv2.putText(canvas, line, (60, 230 + k * 48), FONT, 0.85, (220, 220, 220), 2)
        cv2.imshow(WINDOW, canvas)
        key = cv2.waitKey(1) & 0xFF
        if key == 32:
            return
        if key == 27:
            raise KeyboardInterrupt


def _pose_instructions(index: int, total: int) -> list[str]:
    head = f"Calibration pose {index + 1} of {total}"
    if index == 0:
        return [head, "Sit naturally and look straight at the screen.",
                "Follow each dot with your eyes.", "Press SPACE to begin."]
    # The model learns from the head's angle and has no input for its distance
    # from the screen. Each further pose turns the head the other way from the
    # last, so that consecutive poses differ.
    side = "one side" if index % 2 else "the other side"
    return [head, f"Turn your head a little to {side} (about 10 to 15 degrees)",
            "and hold it there at the same distance from the screen.",
            "Keep following the dots. Press SPACE to begin."]


def run_calibration_pass(
    cap: cv2.VideoCapture, estimator: MediaPipeIrisEstimator
) -> tuple[list[list[GazeSignals]], list[tuple[float, float]]]:
    """Show each target once and collect usable gaze signals while it is fixated."""
    per_target: list[list[GazeSignals]] = []
    for tx, ty in CALIB_TARGETS:
        px, py = int(tx * WIDTH), int(ty * HEIGHT)
        samples: list[GazeSignals] = []
        start = time.perf_counter()
        dropped = 0
        while len(samples) < SAMPLES_PER_TARGET:
            bgr, rgb = _read_rgb(cap)
            if rgb is None:
                dropped += 1
                if dropped > MAX_DROPPED_FRAMES:
                    raise RuntimeError("camera stopped returning frames")
                if cv2.waitKey(1) == 27:
                    raise KeyboardInterrupt
                continue
            dropped = 0
            signals = estimator.signals(rgb)
            settling = (time.perf_counter() - start) < SETTLE_SECONDS
            if _usable(signals) and not settling:
                samples.append(signals)  # type: ignore[arg-type]

            canvas = np.full((HEIGHT, WIDTH, 3), BACKGROUND, np.uint8)
            cv2.circle(canvas, (px, py), 18, (255, 255, 255), -1)
            cv2.circle(canvas, (px, py), 6, (0, 0, 255), -1)
            cv2.putText(canvas, f"Look at the dot  ({len(samples)}/{SAMPLES_PER_TARGET})",
                        (40, HEIGHT - 40), FONT, 0.8, (200, 200, 200), 2)
            _thumbnail(canvas, bgr, _usable(signals))
            cv2.imshow(WINDOW, canvas)
            if cv2.waitKey(1) == 27:  # Esc aborts
                raise KeyboardInterrupt
        per_target.append(samples)
    return per_target, list(CALIB_TARGETS)


def confirm_calibration(cv_error: float) -> bool:
    """Show the calibration accuracy and ask whether to use it. True to accept."""
    percent = cv_error * 100.0
    while True:
        canvas = np.full((HEIGHT, WIDTH, 3), BACKGROUND, np.uint8)
        ok = cv_error <= MAX_CV_ERROR
        colour = (0, 200, 0) if ok else (0, 165, 255)
        cv2.putText(canvas, f"Calibration error: {percent:.1f}% of the screen",
                    (60, 300), FONT, 1.0, colour, 2)
        verdict = "good" if ok else "poor; more light and a steadier head will help"
        cv2.putText(canvas, verdict, (60, 350), FONT, 0.8, colour, 2)
        cv2.putText(canvas, "SPACE use this    R redo    ESC quit", (60, 430),
                    FONT, 0.8, (200, 200, 200), 2)
        cv2.imshow(WINDOW, canvas)
        key = cv2.waitKey(1) & 0xFF
        if key == 32:
            return True
        if key in (ord("r"), ord("R")):
            return False
        if key == 27:
            raise KeyboardInterrupt


def run_reading(
    cap: cv2.VideoCapture,
    estimator: MediaPipeIrisEstimator,
    model: HeadAwareGazeModel,
    passages: list,
    log: EventLog,
    clock: float,
    start: int = 0,
    alpha: float = EMA_ALPHA,
) -> tuple[str, int]:
    """Show passages from ``start`` with a gaze dot. Returns (status, resume index).

    ``clock`` is the ``time.perf_counter`` value at the start of the session, so
    times stay on one session clock across recalibrations.
    """
    for idx in range(start, len(passages)):
        passage = passages[idx]
        areas = interest_areas(passage.words, LAYOUT)
        log.append({"type": "passage_onset", "t": time.perf_counter() - clock,
                    "passage": passage.id})
        current_word: int | None = None
        # The smoothing starts afresh, so the dot does not glide over the new
        # passage from where the reader looked in the last one.
        smoothed: tuple[float, float] | None = None
        dropped = 0
        while True:
            _, rgb = _read_rgb(cap)
            if rgb is None:
                dropped += 1
                if dropped > MAX_DROPPED_FRAMES:
                    raise RuntimeError("camera stopped returning frames")
                if cv2.waitKey(1) == 27:
                    log.append({"type": "passage_offset", "t": time.perf_counter() - clock,
                                "passage": passage.id})
                    return "quit", idx
                continue
            dropped = 0
            t = time.perf_counter() - clock
            signals = estimator.signals(rgb)

            canvas = np.full((HEIGHT, WIDTH, 3), BACKGROUND, np.uint8)
            for area in areas:
                cv2.rectangle(canvas, (area.x1, area.y1), (area.x2, area.y2), (70, 70, 70), 1)
                cv2.putText(canvas, area.word.text, (area.x1 + 2, area.y2 - 16), FONT, 0.9,
                            (230, 230, 230), 2)

            note = ""
            if not _usable(signals):
                note = "blink" if signals is not None else "searching for your eyes"
                log.append({"type": "gaze", "t": t, "valid": False,
                            "detail": _unusable_reason(signals)})
            else:
                nx, ny = model.map(signals)  # type: ignore[arg-type]
                drift = model.pose_drift_degrees(signals)  # type: ignore[arg-type]
                if math.isfinite(nx) and math.isfinite(ny):
                    if smoothed is None:
                        smoothed = (nx, ny)
                    else:
                        smoothed = (alpha * nx + (1 - alpha) * smoothed[0],
                                    alpha * ny + (1 - alpha) * smoothed[1])
                    # The logged point is clamped to the window, so gaze beyond an
                    # edge would otherwise be recorded as a valid sample on that edge.
                    on_window = 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0
                    valid = on_window and drift <= DRIFT_LIMIT_DEG
                    # The log and the word entries take this frame's own estimate,
                    # since the lag of the smoothing would enter words the reader
                    # passed over.
                    gx = _clamp01(nx) * (WIDTH - 1)
                    gy = _clamp01(ny) * (HEIGHT - 1)
                    log.append({"type": "gaze", "t": t, "x": round(gx, 1), "y": round(gy, 1),
                                "valid": valid})
                    hit = locate(areas, gx, gy) if valid else None
                    if hit is not None and hit.word.index != current_word:
                        log.append({"type": "word_enter", "t": t, "passage": passage.id,
                                    "word": hit.word.index})
                        current_word = hit.word.index
                    sx = _clamp01(smoothed[0]) * (WIDTH - 1)
                    sy = _clamp01(smoothed[1]) * (HEIGHT - 1)
                    shown = locate(areas, sx, sy) if valid else None
                    if shown is not None:
                        cv2.rectangle(canvas, (shown.x1, shown.y1), (shown.x2, shown.y2),
                                      (0, 215, 255), 2)
                    cv2.circle(canvas, (int(sx), int(sy)), 9,
                               (0, 230, 0) if valid else (0, 165, 255), -1)
                    if not valid:
                        note = ("you have moved; press C to recalibrate"
                                if drift > DRIFT_LIMIT_DEG else "your gaze is off the window")
                else:
                    note = "tracking lost"
                    log.append({"type": "gaze", "t": t, "valid": False,
                                "detail": "non-finite estimate"})

            if note:
                if smoothed is not None:  # hold the last gaze, dimmed, during a blink
                    lx = int(_clamp01(smoothed[0]) * (WIDTH - 1))
                    ly = int(_clamp01(smoothed[1]) * (HEIGHT - 1))
                    cv2.circle(canvas, (lx, ly), 7, (90, 90, 90), -1)
                cv2.putText(canvas, note, (40, 60), FONT, 0.7, (0, 165, 255), 2)
            cv2.putText(canvas, "SPACE next    C recalibrate    ESC quit", (40, HEIGHT - 30),
                        FONT, 0.7, (160, 160, 160), 2)
            cv2.imshow(WINDOW, canvas)
            key = cv2.waitKey(1) & 0xFF
            if key == 32:
                break
            if key == 27:
                log.append({"type": "passage_offset", "t": t, "passage": passage.id})
                return "quit", idx
            if key in (ord("c"), ord("C")):
                log.append({"type": "passage_offset", "t": t, "passage": passage.id})
                return "recalibrate", idx
        log.append({"type": "passage_offset", "t": time.perf_counter() - clock,
                    "passage": passage.id})
    return "done", len(passages)


def main() -> None:
    # The raw formatter keeps the docstring's paragraphs and its indented
    # commands, which the default formatter runs into one paragraph.
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--camera", type=int, default=0, help="camera index")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="FaceLandmarker model")
    parser.add_argument("--stimuli", default="controlled_freq_en",
                        help=f"bundled stimulus set ({', '.join(BUNDLED_SETS[:-1])} or "
                             f"{BUNDLED_SETS[-1]}) or the path of a stimulus JSON file. The "
                             "default is controlled_freq_en")
    parser.add_argument("--list", type=int, default=0,
                        help="presentation list to show. Each list holds one member of each "
                             "matched pair, and a participant's running number can be given "
                             "directly")
    parser.add_argument("--seed", type=int, default=None,
                        help="seed that fixes the order of the passages. Without it, the order "
                             "differs on each run. The log records the order")
    parser.add_argument("--smoothing", type=float, default=EMA_ALPHA,
                        help="weight of each new estimate in the smoothing of the dot, in "
                             "(0, 1]. Lower is steadier but lags more. The log records "
                             "each frame's own estimate")
    parser.add_argument("--poses", type=int, default=2,
                        help="head angles to calibrate at. Two or more let the model "
                             "compensate for head pose, and 1 gives a quick calibration")
    args = parser.parse_args()

    if not args.model.is_file():
        print(f"Model file not found at {args.model}.")
        print("Download it once with, for example:")
        print(f"  curl -L -o {args.model} {FACE_LANDMARKER_URL}")
        return
    estimator = MediaPipeIrisEstimator(model_path=str(args.model))
    try:
        # Checks the model file's SHA-256 and loads the model before the camera
        # and the window open.
        estimator.prepare()
    except RuntimeError as exc:
        print(exc)
        # The estimator's message also offers another digest, which this demo has
        # no option for.
        if hashlib.sha256(args.model.read_bytes()).hexdigest() != FACE_LANDMARKER_SHA256:
            print("This demo loads only the pinned model. Download it again with:")
            print(f"  curl -L -o {args.model} {FACE_LANDMARKER_URL}")
        return

    if args.stimuli in BUNDLED_SETS:
        stimuli = load_bundled_set(args.stimuli)
    elif Path(args.stimuli).is_file():
        stimuli = load_stimulus_set(args.stimuli)
    else:
        parser.error(
            f"--stimuli {args.stimuli!r} is neither a bundled set "
            f"({', '.join(BUNDLED_SETS[:-1])} or {BUNDLED_SETS[-1]}) nor a file"
        )
    passages = [item.passage for item in stimuli.presentation_list(args.list, seed=args.seed)]
    provenance = _provenance(passages)
    # In a study, keep both keys apart from the data. Here they are generated for
    # the demonstration only.
    data_key = new_data_key()
    participant = pseudonymise("webcam-demo", key=new_data_key())
    log = EventLog(f"data/{participant}-{time.strftime('%Y%m%dT%H%M%S')}.log", key=data_key)

    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        print(f"Could not open camera {args.camera}.")
        return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    # The eye features depend on the camera's resolution, which can differ from
    # the one requested, so each calibration records it.
    camera = f"{int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}"
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, WIDTH, HEIGHT)

    clock = time.perf_counter()
    status = "aborted"
    try:
        log.append({
            "type": "session_start",
            "t": 0.0,
            "participant": participant,
            "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **provenance,
        })
        index = 0
        while True:
            signals: list[GazeSignals] = []
            targets: list[tuple[float, float]] = []
            groups: list[int] = []
            for pose in range(max(1, args.poses)):
                _prompt(_pose_instructions(pose, max(1, args.poses)))
                per_target, grid = run_calibration_pass(cap, estimator)
                for i, samples in enumerate(per_target):
                    signals.append(aggregate_signals(samples))
                    targets.append(grid[i])
                    groups.append(i)
            model = HeadAwareGazeModel.fit(signals, targets, ridge=RIDGE)
            cv_error = cross_validated_error(signals, targets, ridge=RIDGE, groups=groups)
            print(f"calibration cross-validated error: {cv_error * 100:.1f}% of the screen")
            accepted = confirm_calibration(cv_error)
            log.append({"type": "calibration", "t": time.perf_counter() - clock,
                        "detail": f"cross-validated error {cv_error:.4f} of the screen",
                        "accepted": accepted, "camera": camera})
            if not accepted:
                continue
            reading, index = run_reading(
                cap, estimator, model, passages, log, clock, index, args.smoothing
            )
            if reading != "recalibrate":
                status = "completed" if reading == "done" else "aborted"
                break
    except KeyboardInterrupt:
        print("stopped early")
    finally:
        log.append({"type": "session_end", "t": time.perf_counter() - clock,
                    "participant": participant, "status": status})
        cap.release()
        cv2.destroyAllWindows()

    out = log_to_csv(log, f"export/{log.path.stem}.csv")
    print(_summary(log.events()))
    print(f"exported to {out}")


if __name__ == "__main__":
    main()
