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

// Follows the reading stage between two calibrations. Call startSentence for
// each sentence and frame for each frame.
export class ReadingRecorder {
  constructor(model) {
    this.model = model;
    this.smoothed = null;
    this.passage = null;
    this.wordAt = () => -1;
    this.currentWord = -1;
  }

  // wordAt(x, y) gives the index of the word at a point in window pixels, or -1.
  // The smoothing starts afresh, so the dot does not glide over the new sentence
  // from where the reader looked in the last one.
  startSentence(passage, wordAt) {
    this.passage = passage;
    this.wordAt = wordAt;
    this.currentWord = -1;
    this.smoothed = null;
  }

  // Takes one frame's signals, or null, at session time t, with the window's
  // size in pixels and whether it has moved since calibration. Returns the
  // events to log, the dot to draw as normalised coordinates (or null), whether
  // the dot is valid, the index of the word to highlight (or -1) and the note
  // to show.
  frame(signal, t, { width, height, resized }) {
    const shown = { events: [], dot: null, valid: false, highlighted: -1, note: "" };
    if (!usable(signal)) {
      shown.note = signal ? "blink" : "searching for your eyes";
      shown.dot = this.smoothed;
      return shown;
    }
    const [nx, ny] = this.model.map(signal);
    if (!Number.isFinite(nx) || !Number.isFinite(ny)) {
      shown.note = "tracking lost";
      return shown;
    }
    this.smoothed = this.smoothed
      ? [
          EMA_ALPHA * nx + (1 - EMA_ALPHA) * this.smoothed[0],
          EMA_ALPHA * ny + (1 - EMA_ALPHA) * this.smoothed[1],
        ]
      : [nx, ny];
    const drift = this.model.poseDriftDegrees(signal);
    const valid = drift <= DRIFT_LIMIT_DEG && !resized;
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
    } else {
      shown.note = "you have moved; recalibrate";
    }
    return shown;
  }
}
