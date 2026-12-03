// Checks the camera helpers (public/js/camera.js).

import assert from "node:assert/strict";
import { test } from "node:test";

import { frameTime, stopCamera } from "../public/js/camera.js";

test("frames are timed by their capture where the browser reports it", () => {
  assert.equal(frameTime({ captureTime: 980.5, presentationTime: 1012.25 }), 980.5);
  assert.equal(frameTime({ presentationTime: 1012.25 }), 1012.25);
});

test("stopping the camera stops its tracks and hides the self-view", () => {
  const stopped = [];
  const hidden = [];
  const track = (kind) => ({ stop: () => stopped.push(kind) });
  const video = {
    srcObject: { getTracks: () => [track("video"), track("audio")] },
    classList: { remove: (name) => hidden.push(name) },
  };
  stopCamera(video);
  assert.deepEqual(stopped, ["video", "audio"]);
  assert.equal(video.srcObject, null);
  assert.deepEqual(hidden, ["show"]);
  stopCamera(video);
  assert.deepEqual(stopped, ["video", "audio"]);
});
