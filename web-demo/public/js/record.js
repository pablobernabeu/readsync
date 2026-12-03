// What the reading stage records for each camera frame, and what it shows. The
// page passes in each frame's signals and the state of the window, and draws
// and logs what comes back. The logic has no browser dependency, so the Node
// tests run it, and it follows examples/webcam_live_demo.py.

export const BLINK_OPENNESS = 0.15;
// A plausible iris feature sits near [0, 1] horizontally and near 0 vertically.
// Values well outside these ranges come from a lost face.
export const FX_RANGE = [-0.6, 1.6];
export const FY_RANGE = [-1.6, 1.6];
// The weight of each new estimate in the exponential smoothing of the dot and the
// highlighted word. The log records each frame's own estimate.
export const EMA_ALPHA = 0.35;
export const DRIFT_LIMIT_DEG = 12;

export const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);

export function usable(signal) {
  if (!signal || signal.openness < BLINK_OPENNESS) return false;
  return (
    signal.fx >= FX_RANGE[0] && signal.fx <= FX_RANGE[1] &&
    signal.fy >= FY_RANGE[0] && signal.fy <= FY_RANGE[1]
  );
}

// Why a frame gives no gaze estimate, as its gaze row records it. frameTime is
// undefined when no frame arrived, and failed marks a frame on which detection
// failed.
function unusableReason({ signal, frameTime, failed }) {
  if (frameTime === undefined) return "no frame";
  if (failed) return "detection failed";
  if (!signal) return "no face";
  return signal.openness < BLINK_OPENNESS ? "blink" : "implausible feature";
}

// The gaze rows in a log, how many are valid and that share as a whole percentage.
export function gazeCounts(events) {
  const rows = events.filter((e) => e.type === "gaze");
  const trusted = rows.filter((e) => e.valid).length;
  const percent = Math.round((100 * trusted) / Math.max(1, rows.length));
  return { rows: rows.length, trusted, percent };
}

// The calibration event's detail. The eye features depend on the camera's
// resolution, and the calibration targets are placed at fractions of the
// window. A calibration holds only for both, so both are recorded.
export function calibrationDetail(cvError, accepted, viewport, dpr, camera) {
  return (
    `cv_error=${cvError.toFixed(4)} accepted=${accepted} ` +
    `viewport=${viewport.w}x${viewport.h} dpr=${dpr} camera=${camera.w}x${camera.h}`
  );
}

// Follows the reading stage between two calibrations. Call startSentence for
// each sentence and frame for each frame. Times are in milliseconds on the
// page's clock, that of performance.now(), and origin is the session's start.
export class ReadingRecorder {
  constructor(model, origin) {
    this.model = model;
    this.origin = origin;
    this.smoothed = null;
    this.passage = null;
    this.wordAt = () => -1;
    this.currentWord = -1;
    this.latest = -Infinity;
  }

  // onset is the time at which the sentence was put on the page, and wordAt(x, y)
  // gives the index of the word at a point in window pixels, or -1. The smoothing
  // starts afresh, so the dot does not glide over the new sentence from where the
  // reader looked in the last one.
  startSentence(passage, onset, wordAt) {
    this.passage = passage;
    this.wordAt = wordAt;
    this.currentWord = -1;
    this.smoothed = null;
    this.latest = onset;
  }

  // Takes one frame as the detection loop delivers it, as
  // { signal, frameTime, failed }. signal is the frame's signals or null.
  // frameTime is the frame's capture time where the browser reports one, and the
  // closest known time otherwise (see startDetection in app.js). It is undefined
  // when no frame arrived, and such a delivery carries since, the time of the
  // delivery before it. failed is set when detection failed. Also takes the
  // current time, the window's size in pixels and whether the window has moved
  // since calibration. Returns the events to log, the dot to draw as normalised
  // coordinates (or null), whether the dot is valid, the index of the word to
  // highlight (or -1) and the note to show.
  //
  // A frame captured before the sentence was put on the page shows the previous
  // screen. A frame that reaches the page more than 250 ms after its capture can
  // fall behind a row for a missing frame, and logging it would put the rows out
  // of time order. Both are dropped, and null is returned. Every other frame
  // gives a gaze row.
  frame(delivered, { now, width, height, resized }) {
    const { signal, frameTime } = delivered;
    // A row for a missing frame is stamped when the gap began, at the delivery
    // before it, so that a frame captured during the gap and processed after the
    // row still follows it. A gap that began before the sentence starts at the
    // onset.
    const at = frameTime ?? Math.max(this.latest, delivered.since ?? now);
    if (at < this.latest) return null;
    this.latest = at;
    const t = (at - this.origin) / 1000;
    const shown = { events: [], dot: null, valid: false, highlighted: -1, note: "" };
    if (!usable(signal)) {
      shown.note = signal ? "blink" : "searching for your eyes";
      shown.dot = this.smoothed;
      shown.events.push({ type: "gaze", t, valid: false, detail: unusableReason(delivered) });
      return shown;
    }
    const [nx, ny] = this.model.map(signal);
    if (!Number.isFinite(nx) || !Number.isFinite(ny)) {
      shown.note = "tracking lost";
      shown.events.push({ type: "gaze", t, valid: false, detail: "non-finite estimate" });
      return shown;
    }
    this.smoothed = this.smoothed
      ? [
          EMA_ALPHA * nx + (1 - EMA_ALPHA) * this.smoothed[0],
          EMA_ALPHA * ny + (1 - EMA_ALPHA) * this.smoothed[1],
        ]
      : [nx, ny];
    const drift = this.model.poseDriftDegrees(signal);
    // The logged point is clamped to the window, so gaze beyond an edge would
    // otherwise be recorded as a valid sample on that edge.
    const onWindow = nx >= 0 && nx <= 1 && ny >= 0 && ny <= 1;
    const valid = onWindow && drift <= DRIFT_LIMIT_DEG && !resized;
    shown.valid = valid;
    shown.dot = this.smoothed;
    // The log and the word entries take this frame's own estimate, since the lag
    // of the smoothing would enter words the reader passed over.
    const gx = clamp01(nx) * width;
    const gy = clamp01(ny) * height;
    shown.events.push({ type: "gaze", t, x: Math.round(gx), y: Math.round(gy), valid });
    if (valid) {
      const word = this.wordAt(gx, gy);
      if (word >= 0 && word !== this.currentWord) {
        shown.events.push({ type: "word_enter", t, passage: this.passage, word });
        this.currentWord = word;
      }
      const [sx, sy] = this.smoothed;
      shown.highlighted = this.wordAt(clamp01(sx) * width, clamp01(sy) * height);
    } else if (resized) {
      shown.note = "the window was moved or resized since calibration; recalibrate";
    } else if (drift > DRIFT_LIMIT_DEG) {
      shown.note = "you have moved; recalibrate";
    } else {
      shown.note = "your gaze is off the window";
    }
    return shown;
  }
}
