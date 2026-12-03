# NOTES-D: the webcam module, the webcam examples and the browser demo

Branch `impl/D`. Findings:

- webcam 0 to 9
- prose 1, 4, 17, 18, 21 and 22
- engineering 9 and 12
- interface 6
- text-stimuli 2, for the examples

The coordinator's requests on the accuracy wording, the live demo's provenance and the quality report are covered below, and so is the review of this branch.

## Commits

- 74e0967 (webcam 9): rewraps the ragged docstrings and comments in `src/readsync/webcam`, words unchanged.
- d094f38 (engineering 9, webcam 5): `tests/test_webcam.py::test_the_browser_parity_fixture_matches_the_python_code` rebuilds the parity fixture with `web-demo/test/make_parity_fixture.py` and compares it with the committed file, floats to within rounding.
- 6a90546 (engineering 12): `FACE_LANDMARKER_SHA256` holds the digest that the browser demo pins. `MediaPipeIrisEstimator(expected_sha256=FACE_LANDMARKER_SHA256)` refuses a model file with another digest, and `None` skips the check. The new `prepare()` checks and loads the model at once. The live demo calls it before it opens the camera.
- b29ee5f (webcam 2): `WebcamTracker.connect` calls the estimator's optional `prepare` and then waits up to `frame_timeout` seconds (5 by default) for a first camera frame. Either failure raises before calibration. `frame_timeout=None` skips the wait.
- 632c6b0 (coordinator): the package docstring says that the EyeLink in the Kaduk et al. comparison ran in remote mode with the head free to move.
- 0d981fd (webcam 3, interface 6, engineering 12): `describe()` on `WebcamTracker`, `MediaPipeIrisEstimator`, `HeadAwareGazeModel`, `AffineCalibration` and `PolynomialCalibration`. `WebcamTracker` takes `calibration_note` and offers `last_calibration_message`, which the session logs as its calibration event.
- e728dc3 (webcam 6): corrects the estimator's docstring on a partly closed eye, with a test of the division by the lid gap.
- 364fd51 (groundwork for webcam 0, 1 and 4): moves the browser demo's per-frame reading record from `app.js` into `public/js/record.js`, which Node can test. No change in behaviour, checked in headless Chrome.
- e70fde9 (webcam 1, prose 1): both demos log each frame's own estimate and take word entries from it. Only the dot and the highlighted word are smoothed, and the smoothing restarts with each sentence or passage.
- 7e44243 (webcam 4): the browser demo times each gaze row by the frame's `captureTime` where the browser reports it, by its `presentationTime` otherwise and by the start of the display refresh without `requestVideoFrameCallback`. It drops frames captured before the sentence was on the page. Both demos record the camera's resolution with each calibration.
- 183e616 (coordinator, interface 7): the live demo's `session_start` records `software`, `started_utc`, `layout` and `passages_sha256`, computed as `ReadingSession` computes them after A1's merge. The layout is now the module constant `LAYOUT`.
- 1fafc2f (webcam 0): during reading, each frame that either demo processes gives a gaze row, apart from the frames that the browser demo drops (see 7e44243 and 46e9271). A frame without an estimate gives an invalid row with the reason in `detail`, and gaze off the window is invalid with a note saying so. The counts at the end give the share of valid rows.
- a37f204 (webcam 7): the browser demo stops the camera's tracks when it logs the end of the session, and when a later start-up step fails. The Done screen says that the camera is off.
- 4b63d98 (webcam 8, prose 21): the second calibration pose asks for a turn of the head, about 10 to 15 degrees, at the same distance from the screen. With `--poses` 3 or more, each further pose in the live demo turns the head the other way. Head positions become head angles in the intro page, the README, the `--poses` help, the docstrings and the comments.
- 6a73c7d (prose 18), e15c52a: rewords the module docstrings of `gaze.py` and `tracker.py`, the design-terms comment in `gaze.py` and its JavaScript twin in `gaze.js`, and the frame-loop comment in `app.js`.
- d1233e9 (prose 17), 5b67e77 (prose 22), e913917 (prose 4), fb7323f (engineering 12): `web-demo/README.md`.
- 8b5beb8 (coordinator, after E's trial merge): the tests that run the live demo's `main()` read the events from the log, so they no longer depend on what `log_to_csv` exports. The unused `# noqa: N802` is gone.

The review of the branch added these (finding numbers from `reviews/show.py D`):

- 46e9271 (review 0): the browser demo stamps a row for a missing frame at the delivery before the gap, or at the sentence's onset when the gap began earlier. A frame captured during the gap and processed after the row is now logged. Only a frame that reaches the page more than 250 ms after its capture can still fall behind such a row, and it is dropped.
- 91c56e3 (review 15 and 16), 1da62ea (review 22), 20e2f60 (review 25), efb4648 (review 26), ab71e63: the README, the live demo's docstring and the comments say which frames give gaze rows, that a turn of the head beyond 12° makes gaze invalid and other movement does not, what `frameTime` holds and why the window is recorded with a calibration.
- 638d0a7 (review 17), d525cfd (review 27): the docstrings of `connect()` and of the package.
- 56cda4e (review 13): `connect()`'s error names the causes to check and no longer offers `frame_timeout=None`.
- 68641ec (review 18): `WebcamTracker.max_rate_hz` is a read-only property, so the recorded cap is always the one applied.
- e07a35f (review 19), 1d5234b (review 28): a comment in the live demo and a test docstring.
- eab655f (review 3 and 20): when the model file differs from the pin, the live demo adds that it loads only the pinned model and prints the command that downloads it.
- da31b2f (review 2, 6 and 8), 921ac76 (review 10), 984896e (review 4 and 9), 32ce210 (review 11), 6220ea3 (review 12), e09c6e5 (review 6 and 7), 6b9409c (review 5): tests.

## What the shared documents must say

### ARCHITECTURE.md

- :26 lists a tracker's optional capabilities. `WebcamTracker` now offers `last_calibration_message` and `describe`, and it looks up an optional `prepare` on its estimator.
- :72, add (webcam 2 and engineering 12): "`MediaPipeIrisEstimator` checks the model file against the SHA-256 that the browser demo pins, `FACE_LANDMARKER_SHA256`, and refuses a file that differs. Pass `expected_sha256` to use another build, or `None` to skip the check. `WebcamTracker.connect` loads the model through the estimator's `prepare` and waits up to `frame_timeout` seconds, 5 by default, for a first camera frame, so a missing or mismatched model and an absent or busy camera stop the session before calibration. `frame_timeout=None` skips the wait, to try out a script without a camera. The session then records no gaze."
- :72, add (webcam 3 and interface 6): "The webcam is calibrated before the session. `WebcamTracker` takes the outcome, such as the cross-validated error, as `calibration_note`, and the session logs it as its calibration event, unless the estimator reports a calibration message of its own. `session_start` records the tracker's settings, which are the screen size, the rate cap, the confidence threshold and the frame timeout. From the estimator, it records the mediapipe version, the model file's name and SHA-256, the blink and drift thresholds and the fitted map, with the term that each coefficient multiplies. The model file's path is left out, since it names the experimenter's folders."
- :74 is false for a lean (webcam 8). Replace "Calibrating at more than one head position gives the pose terms variation to learn from" with "Calibrating with the head turned to more than one angle gives the pose terms variation to learn from".
- :76 is false on the lid gap (webcam 6). Replace "Because the vertical iris feature is divided by the lid gap, a partly closed eye shifts the estimate downwards while the sample remains valid." with the verifier's text: "Because the vertical iris feature is divided by the lid gap, a partly closed eye moves the vertical estimate while the sample remains valid, upwards if the iris sits above the line between the eye corners and downwards if it sits below. The landmark model may also place the iris centre lower as the lid covers it, so the net shift has not been measured."
- :76, add (webcam 8): "The model has no input for the head's distance from the screen, so moving closer or further away than at calibration changes the gain of the mapping and adds error." In the same paragraph, "a head position inside that range" would read better as "a head orientation inside that range", as in the `HeadAwareGazeModel` docstring.
- :78 is false on the poses (webcam 8). Replace "at two head positions by default" with "at two head angles by default, first with the head straight and then turned a little to one side". Add (webcam 0, 1 and 4, 183e616 and review 0, 15 and 16): "Both demos log each frame's own gaze estimate, and a word entry when that estimate first falls on a new word. Only the dot and the highlighted word on screen are smoothed, and the smoothing restarts with each passage. During reading, each frame they process gives a gaze row, except that the browser drops a frame captured before the sentence was put on the page and a frame that reaches the page more than 250 ms after its capture, behind a row for a missing frame. A row is invalid during blinks, when no face is found, when gaze falls off the window and once the head has turned more than 12° beyond the calibrated range. In the browser, it is also invalid once the window has moved at all or its width or height has changed by more than 3%. A row without an estimate gives the reason in `detail`. Each calibration event records the camera's resolution. The live demo's `session_start` records the software versions, the platform, the start time in UTC, the layout and a SHA-256 digest of each passage's text, as `ReadingSession` does. The browser demo times each gaze row by the camera's capture of its frame where the browser reports it, and it switches the camera off when the session ends."

### CHANGELOG.md (Unreleased)

- :7 is incomplete. "(the EyeLink and PsychoPy backends do)" should read "(the EyeLink, webcam and PsychoPy backends do)", with any backend that A1 or C give a `describe()`.
- New features, at :7 (with review 18 and 23): "`WebcamTracker` gains `describe()`, `calibration_note`, `frame_timeout`, `last_calibration_message` and a read-only `max_rate_hz`, and `MediaPipeIrisEstimator` gains `prepare()`, `describe()` and `expected_sha256`. `FACE_LANDMARKER_SHA256` gives the digest of the pinned model file. `HeadAwareGazeModel`, `AffineCalibration` and `PolynomialCalibration` describe their fitted maps."
- Fixes, at :9: "The second calibration pose in the browser demo and in `examples/webcam_live_demo.py` now asks for a turn of the head. It used to offer a lean, which the model has no input for. The browser demo left the camera on after the session had ended. The estimator's docstring said that a partly closed eye shifts the estimate downwards, but the direction depends on where the iris sits. A test now rebuilds the browser demo's parity fixture from the Python code and fails when the committed fixture differs."
- At :15, changes that break scripts:
  - BREAKS SCRIPTS: "`MediaPipeIrisEstimator` refuses a model file whose SHA-256 differs from `FACE_LANDMARKER_SHA256`. To use another build, pass its digest as `expected_sha256`, or pass `None` to skip the check."
  - BREAKS SCRIPTS (with review 13): "`WebcamTracker.connect` loads the estimator's model and waits up to 5 s for a camera frame, and it raises if either fails, so a missing model file or a camera that is absent or in use stops the session before calibration. In 0.1.0, a missing camera gave a session marked completed with no gaze, and a missing model failed at the first frame of the first passage. To try a script without a camera, pass `frame_timeout=None`. The session then records no gaze."
- At :15, changes that alter recorded data:
  - ALTERS DATA: "A webcam session's `session_start` records the tracker's settings, the model's SHA-256 and the fitted map, and its `calibration` event holds the `calibration_note`."
  - ALTERS DATA: "Both webcam demos now log each frame's own gaze estimate and take word entries from it. In 0.1.0, they logged the smoothed point drawn on screen, and the smoothing ran on from one passage into the next, so the logs held word entries that the reader never made, for example on skipped words."
  - ALTERS DATA (with review 0): "The browser demo and `examples/webcam_live_demo.py` now log an invalid `gaze` row, with the reason in `detail`, for each frame without a usable gaze estimate, and they mark gaze off the window invalid, so their logs and end-of-session counts show the data lost. While the camera delivers no frames, the browser demo adds such a row for each stretch of about 250 ms without a frame, stamped at the start of the stretch."
  - ALTERS DATA (with review 0): "The browser demo stamps each gaze row with the time at which the camera captured its frame, where the browser reports it. In 0.1.0, it used the time at which face detection finished. It no longer logs frames captured before a sentence was put on the page, and it drops a frame that reaches the page more than 250 ms after its capture, behind a row for a missing frame, to keep the rows in time order. Both demos record the camera's resolution with each calibration."
  - ALTERS DATA: "The live demo's `session_start` records the readsync and Python versions, the platform, the start time in UTC, the layout and a SHA-256 digest of each passage's text."

### README.md

- :17 should qualify the Kaduk et al. comparison as the package docstring now does: "In a comparison with an EyeLink 1000 in remote mode, with the head free to move, a webcam system erred by 1.45° on average against the EyeLink's 0.91° (Kaduk et al., 2024)."

### SECURITY.md

- :7 stays true. The docs pass may add that the log of a webcam session holds the tracker's settings and the model file's SHA-256 but not its path, and that the live demo's log holds the platform string and the start time in UTC. After A2's merge, the live demo's CSV has no `started_utc` column, since the demo does not ask for one. The demo still names the log and the CSV after the participant code and the local start time to the second (`data/<code>-<YYYYmmddTHHMMSS>.log` and `export/<same stem>.csv`), so SECURITY.md should not say that the demo's CSV leaves the start time out (review 21).

### models/README.md

- :10, add: "Check the download with `sha256sum face_landmarker.task`, which should print `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`. readsync refuses a file with another digest (`readsync.webcam.FACE_LANDMARKER_SHA256`), and the live demo then stops before it opens the camera and prints the command that downloads the pinned model."

### CONTRIBUTING.md

- :15, add: "The tests of `examples/webcam_live_demo.py`, in `tests/test_webcam_demo.py`, run only when OpenCV and NumPy are installed, for example with the `webcam` extra or with `opencv-python-headless` and `numpy`. CI runs them in the package job, which installs the wheel with the `webcam` extra."
- After :15, add: "After a deliberate change to the gaze maths, regenerate the browser demo's parity fixture with `python web-demo/test/make_parity_fixture.py`. A test in `tests/test_webcam.py` fails until the fixture matches the Python code."

## CI (for E)

- The parity check needs no change to CI. It runs in the existing pytest job on every OS and Python version and needs no extras.
- `tests/test_webcam_demo.py` (16 tests) needs OpenCV (`cv2`) and NumPy, and it is skipped when either is missing. The package job on impl/E installs the wheel with the `webcam` extra, so these tests run there (review 1). No other test of mine needs an extra: the 74 tests in `tests/test_webcam.py` pass without OpenCV, NumPy or MediaPipe. On this branch, the full suite gives 229 passed with the `webcam` extra (mediapipe 0.10.35 with its opencv-contrib-python 5.1.0). With only opencv-python-headless 5.1.0.95 and numpy 2.5.5, it gives 228 passed and 1 skipped (the skip is pylink's). With cv2, numpy and mediapipe hidden, as in the test jobs, it gives 213 passed and 16 skipped.
- If OpenCV is ever installed in a test job, install it after the Type-check step. opencv-python-headless ships type information, so mypy in that job would otherwise check `tracker.py` against it, unlike every other job.
- No test runs the MediaPipe landmark path. I ran it by hand with mediapipe 0.10.35 and the pinned model.
- `web-demo/test/record.test.mjs`, `camera.test.mjs` and `app.test.mjs` run in the existing `node --test` steps, including the package job's run from the sdist, whose include list holds the files they read. `app.test.mjs` uses `module.register`, which needs Node 20.6 or later. I ran the Node tests under Node 22.23 and 24.22.
- `tests/test_webcam.py` now reads `examples/webcam_live_demo.py` and `web-demo/public/js/record.js` as text, and both are in impl/E's sdist include list. I ran pytest and `node --test` from a copy of the paths that list takes, on the trial merge below, and both passed.
- With pytest 9, `importorskip` skips only on `ModuleNotFoundError`, which is what a missing package raises.

## New test files

- `tests/test_webcam_demo.py`, in the webcam area: drives `examples/webcam_live_demo.py` with scripted frames and stand-ins for the camera and the window.
- `web-demo/test/record.test.mjs`, `web-demo/test/camera.test.mjs` and `web-demo/test/app.test.mjs`, under `web-demo/`, which I own.

## After B's merge (text-stimuli 2)

I left the stimulus selection as it is. These lines must switch to `StimulusSet.presentation_list` once B's change is in:

- `examples/webcam_session.py:38` imports `load_passages`, which becomes `load_stimulus_set`.
- `examples/webcam_session.py:63`, `passages = load_passages(STIMULI)`, becomes `items = load_stimulus_set(STIMULI).presentation_list(0, seed=...)`.
- `examples/webcam_session.py:87`, `result = session.run(passages)`, becomes `result = session.run_items(items)`, because `run()` takes passages.
- `examples/webcam_live_demo.py:62` imports `load_passages`, which becomes `load_stimulus_set`.
- `examples/webcam_live_demo.py:423`, `passages = load_passages(args.stimuli)`, becomes `passages = [item.passage for item in load_stimulus_set(args.stimuli).presentation_list(args.list, seed=args.seed)]`, with new `--list` and `--seed` options next to `--stimuli` at :394. On the trial merge, list 0 holds the same members as the browser demo's selection (p01h, p02l, p03h and so on). `session_start` should then record the list number and the seed.
- `examples/webcam_live_demo.py:132`, in the `_provenance` docstring, names `load_passages` as what refuses a repeated id. It should name `load_stimulus_set`, which refuses them too.
- `tests/test_webcam_demo.py:390` replaces `demo.load_passages`. It must replace the new loader in the same change, or `monkeypatch.setattr` fails on the missing name.

`_provenance` at :424 and the passage loop at :290 need no change.

## Other clusters

- A1: the live demo and `tests/test_webcam_demo.py` import `__version__` from `readsync`, which comes from `readsync._version` after A1's merge. Nothing needs to change.
- A2: `log_to_csv` leaves `started_utc` out unless `include_start_time=True`. The live demo does not pass it, so its CSV has no `started_utc` column and its log keeps the field. The CSV's file name still gives the local start time (see SECURITY.md above).
- Quality (interface 8, the coordinator's first request, and review 14): neither webcam example builds a quality report, so I changed nothing. A quality report on a webcam session should pass `expected_rate_hz` equal to the lowest of the display's refresh rate, the tracker's `max_rate_hz` (30 by default) and the camera's frame rate, as the docstring of `session_quality` and NOTES-A1 say. The session polls the tracker once per display frame. The tracker returns a sample only when the camera gives a frame, and no more than `max_rate_hz` samples a second on average. After A1's change to interface 8, a webcam session without `expected_rate_hz` reports `sample_loss` as `None`, since the frames give the expected samples only for the EyeLink and the null tracker. The documentation must therefore tell webcam users to pass the rate, or they get no loss figure at all. `session_start` now records the rate cap as `max_rate_hz`.
- I merged all six branches in a scratch clone (A1 6d59ff5, A2 7ede864, B 7cf0f75, C eff125c, E b8de5aa and this branch's final code), with no conflicts. ruff passed, also with RUF100 selected, and so did mypy. pytest gave 520 passed with the `webcam` extra. With only OpenCV's headless build and NumPy, it gave 518 passed and 2 skipped, and with cv2, numpy and mediapipe hidden, 503 passed and 17 skipped. `node --test` gave 38 passed under Node 22 and 24.

## Accuracy wording

The Kaduk et al. comparison appears in my files only in `src/readsync/webcam/__init__.py:11-17`, now with the remote-mode qualifier (632c6b0) and the WebGazer evaluation in a sentence of its own (d525cfd). `web-demo/README.md:27` makes the general comparison without figures and now says "coarser", as the package docstring does (e913917). `README.md:17` is outside my files (above).

## Rejected, deferred and left undone

- Prose 1: its sentences saying that the log holds the smoothed dot are superseded by webcam 1, after which the log holds each frame's own estimate. Its other points, that blinks leave no gaze and that a note, not the dot, asks for a recalibration, are applied in e70fde9 and 1fafc2f.
- Prose 21: superseded by webcam 8, whose verified text I used. Its proposal to "tilt it up or down" was not taken up, because webcam 8's verifier tested a turn of the head and its text asks for one.
- Webcam 8: the verifier's Python text ends "Turn rather than lean.", a formula the prose rules exclude. The line says "and hold it there at the same distance from the screen." instead.
- Webcam 0: the verifier's single reason "no face or no frame" is split in the browser into "no frame" (the watchdog's row), "detection failed" and "no face", because these are different losses.
- Webcam 0: the live demo writes no row for a failed camera read, which the verified fix does not cover. It retries, and it raises after 300 failures in a row, so the gap shows in the times.
- Webcam 4: in the live demo, `passage_onset` is logged and the first frame of each passage is read before the passage is first drawn, so the first row can come from a frame that showed the previous screen. Webcam 4 and its verified fix cover the browser demo only. What OpenCV reports as a camera frame's time (`CAP_PROP_POS_MSEC`) depends on the capture backend, so the live demo cannot reliably tell which frames came before the onset, and a fix needs a design of its own.
- Engineering 12: the 0.15 openness and 12° drift thresholds have no source that I could recover, and ARCHITECTURE.md:76 already says that how much error the 12° limit allows has not been measured. A `# TODO: justify` would add the kind of pending to-do that prose 22 removes. The demos keep their own constants, because the browser cannot read Python's defaults and the live demo mirrors `record.js`. A test now keeps the copies equal to each other and to the estimator's defaults (6220ea3, review 12).
- Engineering 12 and webcam 3: the live demo's `session_start` does not record the estimator's description, because the demo applies its own thresholds and smoothing to the signals. Recording its settings would need a description of the demo's own, which no finding asks for.
- Prose 4: the proposed "and many observations" is left out, since the cited evidence gives the print sizes but not the number of observations.
- Prose 22, recorded as an issue: neither the demo nor MediaPipe tasks-vision 0.10.35 starts a worker, so `worker-src 'self' blob:` in `web-demo/firebase.json` could probably be narrowed to `'self'`. Check the page in a browser with the narrower policy before changing it.
- Prose 22: the advice moved from Versions follows the sentence on `connect-src`, not the end of the paragraph, because it qualifies that sentence. "Beacon" joins the requests that sentence lists, as the moved advice already said.
- Review 13: on the coordinator's decision, the error names what to check and leaves `frame_timeout=None` out, so the verifier's qualified pointer is not used. The parameter's docstring and `examples/webcam_session.py` still describe the option and its cost.
- Review 20: the advice to download the pinned model is printed only when the file's digest differs from the pin, so that another error from `prepare()`, such as a missing mediapipe, is not answered with a download.
- Review 5: the resolve hooks are given to `module.register` as a module's source. A hooks file under `web-demo/test/` would run as a test file of its own, and one under `web-demo/scripts/` would be missing from impl/E's sdist, whose include list takes only `scripts/assets-manifest.mjs`, so the package job's `node --test` would fail. The headless-browser test of how `app.js` uses the modules is not added, because the repository has no browser tooling. The README says that this is checked by hand.
- Review 12: the live demo's constants are compared in `tests/test_webcam.py`, read from its source, so the check runs in every test job and needs no OpenCV.

## Checks

On this branch, ruff (also with RUF100 on my files) and mypy pass, pytest gives 229 passed and `node --test` gives 38 passed. The browser changes were checked in headless Chrome with a fake camera, the vendored assets verified against the manifest and the security headers applied. After the review's changes, a run gave 274 gaze rows in time order, the camera off at the Done screen and no exceptions.
