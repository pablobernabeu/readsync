// Checks what the reading stage records for each camera frame (public/js/record.js).
// tests/test_webcam_demo.py checks examples/webcam_live_demo.py on the cases that
// both demos share.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BLINK_OPENNESS,
  ReadingRecorder,
  calibrationDetail,
  gazeCounts,
  usable,
} from "../public/js/record.js";

// A stand-in for the fitted model: each signal carries the screen position the
// model maps it to and the head's drift outside the calibrated range.
const model = {
  map: (signal) => [signal.nx, signal.ny],
  poseDriftDegrees: (signal) => signal.drift,
};

function signal(nx, ny, { drift = 0, openness = 0.3 } = {}) {
  return { fx: 0.5, fy: 0, yaw: 0, pitch: 0, roll: 0, openness, nx, ny, drift };
}

// A 1000 by 500 pixel window with one line of five words, each 200 pixels wide.
const WINDOW = { width: 1000, height: 500, resized: false };
const wordAt = (x, y) => (y >= 200 && y < 300 && x >= 0 && x < 1000 ? Math.floor(x / 200) : -1);
const centre = (word) => [(200 * word + 100) / 1000, 0.5];

// Times on the page's clock, in milliseconds: the session starts at 10 s and the
// first sentence is put on the page half a second later.
const ORIGIN = 10000;
const ONSET = ORIGIN + 500;

function reading() {
  const recorder = new ReadingRecorder(model, ORIGIN);
  recorder.startSentence("s1", ONSET, wordAt);
  return recorder;
}

// Shows the recorder the frame that the camera captured t seconds into the
// session, which the page finished processing 40 ms later.
function show(recorder, t, frameSignal, view = WINDOW) {
  const captured = ORIGIN + 1000 * t;
  const frame = { signal: frameSignal, frameTime: captured };
  return recorder.frame(frame, { now: captured + 40, ...view });
}

test("usable rejects a missing face, a blink and an implausible iris feature", () => {
  assert.equal(usable(null), false);
  assert.equal(usable(signal(0.5, 0.5, { openness: BLINK_OPENNESS - 0.01 })), false);
  assert.equal(usable({ ...signal(0.5, 0.5), fx: 2 }), false);
  assert.equal(usable({ ...signal(0.5, 0.5), fy: -2 }), false);
  assert.equal(usable(signal(0.5, 0.5)), true);
});

test("each frame logs a gaze row, and a word is entered only when it changes", () => {
  const recorder = reading();
  const events = [];
  for (const t of [1, 2, 3]) events.push(...show(recorder, t, signal(...centre(2))).events);
  assert.deepEqual(events, [
    { type: "gaze", t: 1, x: 500, y: 250, valid: true },
    { type: "word_enter", t: 1, passage: "s1", word: 2 },
    { type: "gaze", t: 2, x: 500, y: 250, valid: true },
    { type: "gaze", t: 3, x: 500, y: 250, valid: true },
  ]);
});

test("gaze is invalid once the head leaves the calibrated range or the window moves", () => {
  const moved = show(reading(), 1, signal(...centre(1), { drift: 12.5 }));
  assert.equal(moved.valid, false);
  assert.equal(moved.note, "you have moved; recalibrate");
  assert.deepEqual(moved.events.map((e) => e.type), ["gaze"]);
  const resized = show(reading(), 1, signal(...centre(1)), { ...WINDOW, resized: true });
  assert.equal(resized.valid, false);
  assert.equal(resized.note, "the window was moved or resized since calibration; recalibrate");
  assert.equal(resized.highlighted, -1);
});

test("a frame whose estimate is not finite reports that tracking was lost", () => {
  const shown = show(reading(), 1, signal(Number.NaN, 0.5));
  assert.equal(shown.note, "tracking lost");
  assert.equal(shown.dot, null);
});

test("gaze rows and word entries take each frame's own estimate", () => {
  const recorder = reading();
  const first = show(recorder, 1, signal(...centre(0)));
  const second = show(recorder, 2, signal(...centre(4)));
  assert.deepEqual([...first.events, ...second.events], [
    { type: "gaze", t: 1, x: 100, y: 250, valid: true },
    { type: "word_enter", t: 1, passage: "s1", word: 0 },
    { type: "gaze", t: 2, x: 900, y: 250, valid: true },
    { type: "word_enter", t: 2, passage: "s1", word: 4 },
  ]);
  // The dot and the highlighted word follow the smoothed point, which lags behind.
  assert.deepEqual(second.dot, [0.35 * 0.9 + 0.65 * 0.1, 0.5]);
  assert.equal(second.highlighted, 1);
});

test("the smoothing starts afresh with each sentence", () => {
  const recorder = reading();
  for (const t of [1, 2, 3]) show(recorder, t, signal(...centre(4)));
  recorder.startSentence("s2", ORIGIN + 3500, wordAt);
  const shown = show(recorder, 4, signal(...centre(0)));
  assert.deepEqual(shown.dot, centre(0));
  assert.equal(shown.highlighted, 0);
});

test("a sentence enters its first word, even one with the index last entered", () => {
  const recorder = reading();
  show(recorder, 1, signal(...centre(0)));
  recorder.startSentence("s2", ORIGIN + 1500, wordAt);
  const shown = show(recorder, 2, signal(...centre(0)));
  assert.deepEqual(shown.events.filter((e) => e.type === "word_enter"), [
    { type: "word_enter", t: 2, passage: "s2", word: 0 },
  ]);
});

test("during blinks, the dot stays at the last gaze position and is shown as invalid", () => {
  const recorder = reading();
  assert.equal(show(recorder, 1, signal(...centre(2))).valid, true);
  for (const t of [1.1, 1.2, 1.3]) {
    const shown = show(recorder, t, signal(...centre(4), { openness: BLINK_OPENNESS - 0.01 }));
    assert.deepEqual(shown.dot, centre(2));
    assert.equal(shown.valid, false);
  }
});

test("a gaze row carries the time at which the camera captured its frame", () => {
  const shown = show(reading(), 1.25, signal(...centre(0)));
  assert.equal(shown.events[0].t, 1.25);
});

test("a frame captured before the sentence was put on the page is not logged", () => {
  const recorder = reading();
  assert.equal(show(recorder, 0.45, signal(...centre(3))), null);
  const shown = show(recorder, 0.55, signal(...centre(0)));
  const logged = shown.events.map((e) => [e.type, e.word]);
  assert.deepEqual(logged, [["gaze", undefined], ["word_enter", 0]]);
});

test("the calibration event records the camera's resolution", () => {
  const detail = calibrationDetail(0.01234, true, { w: 1400, h: 700 }, 2, { w: 640, h: 480 });
  assert.equal(detail, "cv_error=0.0123 accepted=true viewport=1400x700 dpr=2 camera=640x480");
});

test("each frame not dropped gives a gaze row, with the reason when it has no estimate", () => {
  const recorder = reading();
  const failed = { signal: null, frameTime: ORIGIN + 1100, failed: true };
  const rows = [
    recorder.frame({ signal: null, frameTime: undefined }, { now: ORIGIN + 1000, ...WINDOW }),
    recorder.frame(failed, { now: ORIGIN + 1140, ...WINDOW }),
    show(recorder, 1.2, null),
    show(recorder, 1.3, signal(...centre(0), { openness: BLINK_OPENNESS - 0.01 })),
    show(recorder, 1.4, { ...signal(...centre(0)), fx: 2 }),
    show(recorder, 1.5, signal(Number.NaN, 0.5)),
  ].flatMap((shown) => shown.events);
  assert.deepEqual(rows, [
    { type: "gaze", t: 1, valid: false, detail: "no frame" },
    { type: "gaze", t: 1.1, valid: false, detail: "detection failed" },
    { type: "gaze", t: 1.2, valid: false, detail: "no face" },
    { type: "gaze", t: 1.3, valid: false, detail: "blink" },
    { type: "gaze", t: 1.4, valid: false, detail: "implausible feature" },
    { type: "gaze", t: 1.5, valid: false, detail: "non-finite estimate" },
  ]);
});

test("gaze beyond the edge of the window is invalid", () => {
  const shown = show(reading(), 1, signal(1.3, 0.5));
  assert.deepEqual(shown.events, [{ type: "gaze", t: 1, x: 1000, y: 250, valid: false }]);
  assert.equal(shown.note, "your gaze is off the window");
});

test("gaze beyond the other edges of the window is invalid", () => {
  for (const [nx, ny] of [[0.5, 1.3], [0.5, -0.2], [-0.1, 0.5]]) {
    const shown = show(reading(), 1, signal(nx, ny));
    assert.deepEqual(shown.events.map((e) => [e.type, e.valid]), [["gaze", false]], `${nx}, ${ny}`);
    assert.equal(shown.note, "your gaze is off the window", `${nx}, ${ny}`);
  }
});

// The watchdog's delivery when no frame has arrived since the delivery at since,
// handled by the page at now.
function noFrame(recorder, since, now) {
  return recorder.frame({ signal: null, frameTime: undefined, since }, { now, ...WINDOW });
}

test("a row for a missing frame is stamped when the gap began", () => {
  const recorder = reading();
  show(recorder, 1, signal(...centre(0)));
  const gap = noFrame(recorder, ORIGIN + 1040, ORIGIN + 1300);
  assert.deepEqual(gap.events, [{ type: "gaze", t: 1.04, valid: false, detail: "no frame" }]);
  // A frame captured during the gap and processed after the row is still logged.
  assert.equal(show(recorder, 1.25, signal(...centre(0))).events[0].t, 1.25);
});

test("a gap that began before the sentence is stamped at the onset", () => {
  const gap = noFrame(reading(), ORIGIN + 200, ORIGIN + 700);
  assert.equal(gap.events[0].t, 0.5);
});

test("a frame that falls behind a row for a missing frame is dropped", () => {
  const recorder = reading();
  show(recorder, 1, signal(...centre(0)));
  noFrame(recorder, ORIGIN + 1040, ORIGIN + 1300);
  const late = { signal: signal(...centre(0)), frameTime: ORIGIN + 1020 };
  assert.equal(recorder.frame(late, { now: ORIGIN + 1310, ...WINDOW }), null);
});

test("the gaze counts give the share of valid rows", () => {
  const events = [
    { type: "gaze", valid: true },
    { type: "word_enter" },
    { type: "gaze", valid: false },
    { type: "gaze", valid: true },
  ];
  assert.deepEqual(gazeCounts(events), { rows: 3, trusted: 2, percent: 67 });
  assert.deepEqual(gazeCounts([]), { rows: 0, trusted: 0, percent: 0 });
});
