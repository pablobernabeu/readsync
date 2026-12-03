// Checks what the reading stage records for each camera frame (public/js/record.js).
// examples/webcam_live_demo.py records the same rows, and tests/test_webcam_demo.py
// checks it on the same cases.

import assert from "node:assert/strict";
import { test } from "node:test";

import { BLINK_OPENNESS, ReadingRecorder, usable } from "../public/js/record.js";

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

function reading() {
  const recorder = new ReadingRecorder(model);
  recorder.startSentence("s1", wordAt);
  return recorder;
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
  for (const t of [1, 2, 3]) events.push(...recorder.frame(signal(...centre(2)), t, WINDOW).events);
  assert.deepEqual(events, [
    { type: "gaze", t: 1, x: 500, y: 250, valid: true },
    { type: "word_enter", t: 1, passage: "s1", word: 2 },
    { type: "gaze", t: 2, x: 500, y: 250, valid: true },
    { type: "gaze", t: 3, x: 500, y: 250, valid: true },
  ]);
});

test("gaze is invalid once the head leaves the calibrated range or the window moves", () => {
  const moved = reading().frame(signal(...centre(1), { drift: 12.5 }), 1, WINDOW);
  assert.equal(moved.valid, false);
  assert.equal(moved.note, "you have moved; recalibrate");
  assert.deepEqual(moved.events.map((e) => e.type), ["gaze"]);
  const resized = reading().frame(signal(...centre(1)), 1, { ...WINDOW, resized: true });
  assert.equal(resized.valid, false);
  assert.equal(resized.note, "the window was moved or resized since calibration; recalibrate");
  assert.equal(resized.highlighted, -1);
});

test("a frame whose estimate is not finite reports that tracking was lost", () => {
  const shown = reading().frame(signal(Number.NaN, 0.5), 1, WINDOW);
  assert.equal(shown.note, "tracking lost");
  assert.equal(shown.dot, null);
});

test("gaze rows and word entries take each frame's own estimate", () => {
  const recorder = reading();
  const first = recorder.frame(signal(...centre(0)), 1, WINDOW);
  const second = recorder.frame(signal(...centre(4)), 2, WINDOW);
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
  for (const t of [1, 2, 3]) recorder.frame(signal(...centre(4)), t, WINDOW);
  recorder.startSentence("s2", wordAt);
  const shown = recorder.frame(signal(...centre(0)), 4, WINDOW);
  assert.deepEqual(shown.dot, centre(0));
  assert.equal(shown.highlighted, 0);
});
