# Notes from A1: session, quality report and version

Branch `impl/A1`. Files changed: `src/readsync/session.py`, `quality.py`, `__init__.py`, the new `src/readsync/_version.py`, the `[tool.hatch.version]` table of `pyproject.toml` (its path and the comment above it), `tests/test_session.py`, `tests/test_quality.py`, `tests/test_metadata.py` and one new test file, `tests/test_session_provenance.py`, named for this area as the shared rules allow. The suite has 257 tests, up from 184, and ruff and mypy pass.

Each section below gives the commits, the facts that the shared documentation must now state, the documented claims that have become false (file and line on the base commit) and a CHANGELOG line. CHANGELOG lines are marked **breaks scripts**, **alters recorded data** or **alters reported figures** where that applies. The report's figures are derived from the log, so a change marked **alters reported figures** leaves the recorded data as it was.

## Marker sink and layout defaults (core 2, commit 72045cc)

- `ReadingSession` now keeps a `marker_sink` or `layout` that evaluates as false. It used to replace such an object with the default, so a sink built on a list received no markers and raised no error.
- No documented claim is false. `export.py:83` has the same `layout or FixedWidthLayout()` pattern, which is A2's.
- CHANGELOG (defects): A marker sink that evaluates as false, such as a list subclass that holds no markers yet, was replaced by the in-memory sink, so it received no markers.

## A marker sink without `send` (core 3, session part, commits d824c43 and 6d9b47f)

- `ReadingSession` raises `TypeError` when it is built with a marker sink that has no callable `send`, or with a sink class in place of an instance. Such a sink failed at the first marker, after calibration.
- The check does not use `isinstance(sink, MarkerSink)`. That check accepts a class that was never instantiated, and from Python 3.12 it refuses a sink that provides `send` through `__getattr__`, such as a forwarding proxy (checked on Python 3.13).
- If A2 adds a shared sink check to `markers.py`, the session could call it after the merge.
- CHANGELOG (behaviour changes): `ReadingSession` refuses a marker sink without a `send` method when it is built, where it failed only at the first marker, after calibration.

## Stale samples in the quality report (core 1, commit 432e4c5)

- A gaze sample whose `tracker_t` equals the previous sample's is stale. It is counted in `n_stale` and no longer counts as received in `sample_loss`, `largest_gap` and `observed_rate_hz`, for each passage and for the session. `n_samples` and `invalid_proportion` still cover every polled sample.
- False claims: ARCHITECTURE.md:68 "the longest stretch without a sample" is now the longest stretch without a new sample, and the stale count should say that these samples do not count as received.
- CHANGELOG (defects, **alters reported figures**): The quality report counted a sample that the EyeLink returned again, when no new one had arrived, as received, so a link that stopped mid-passage showed no loss.

## A rate too low for the samples received (core 0, commits 882f0e8, 13e8d6f, 80f8e82 and 0322c35)

- `session_quality` and `log_quality` raise `ValueError` when `expected_rate_hz` is below the rate at which any passage received new samples. The allowance adds 2% to the rate and one sample. Because the loss is clamped at zero, a rate set too low used to report no loss whatever was lost. Heavy loss can still hide a rate that is too low, because the new samples then arrive below the true rate.
- False or incomplete claims: ARCHITECTURE.md:68 should add that a rate below the one at which a passage received new samples is refused, because its loss would read as zero. README.md:62 is right for `HeadlessPresenter`, whose clock advances 60 frames a second by default, but on a screen the rate must be measured, or left out with an EyeLink (see the frames section below).
- For C: `examples/run_session.py:68` passes `expected_rate_hz=60` whatever the display, which now raises on a faster display. `log_quality(log)` measures the loss of an EyeLink or `NullTracker` session against the frames polled.
- CHANGELOG (behaviour changes, **breaks scripts**, **alters reported figures**): `session_quality` and `log_quality` refuse an `expected_rate_hz` that a passage's new samples exceed by more than 2% and one sample, which 0.1.0 reported as no loss.

## Passages left open and logs of several sessions (core 8, commits 417df63, 3999812, 61e78c9 and 03e8290)

- A passage still open when the next `passage_onset` arrives is reported as incomplete. It was dropped. The session never writes that order, but other producers of events can.
- `session_quality` reported events that hold several `session_start` events under the last session's identifier, status and plan. It now raises `ValueError` at a second `session_start` when either session has an identifier or the two sessions have different participants. A session that crashed and its restart write separate logs, so each is reported on its own. A log written by readsync 0.1.0, which appended every session of a participant to one log without a session identifier, is still reported whole.
- If the documentation tells users how to report the sessions of a 0.1.0 log one by one, it should split the events after each `session_end`, not at each `session_start`, because 0.1.0 logged each session's calibration before its `session_start`.
- CHANGELOG (behaviour changes, **breaks scripts**, **alters reported figures**): `session_quality` and `log_quality` refuse events from two sessions when either has an identifier or their participants differ, such as two logs joined together. A 0.1.0 log of one participant is reported with all its sessions together. A passage left open by the next onset is reported as incomplete.

## Renamed unreleased fields (core 9, commit 321b936)

- `drift_check.status` is now `drift_status`, and `session_end.error` is now `exception`. Neither field was in 0.1.0, so the released format is unchanged. Under the old names, the event CSV, which merges fields by name, put drift statuses and session statuses in one column, and drift errors and exception names in another. `drift_check.error` and `session_end.status` keep their names.
- False claims: ARCHITECTURE.md:53, the `drift_check` row, lists `status`, and ARCHITECTURE.md:60, the `session_end` row, lists `error` and says the type "is given in `error`".
- CHANGELOG (behaviour changes): `drift_check` events give the tracker's status as `drift_status` and `session_end` events give the type of the exception that stopped a session as `exception`, so that each CSV column holds one kind of value. Scripts written against the unreleased fields `status` and `error` of these events need the new names.

## Tests of the offline guard, the tracker clock and the per-passage sync (core 5, 10 and 11, commits 1978fcc, 85dc2a3 and 2164cd0)

- Test changes only. New tests check that, by default, a session started with `run` or `run_items` stops with `OfflineViolation` when its tracker opens a connection during recording, and that the connection goes through with `offline=False`. They replace a test whose assertion held whatever the guard did. Another test uses a tracker whose clock runs ahead of the session's, to check that gaze, word and region events carry the sample's own time, and a third counts the records written at each `fsync`, to check the sync after every passage. Each test was checked by removing the code it covers. Commit b247979 imports pytest once at the top of the session tests.
- The storage parts of core 11 are A2's.
- No documentation or CHANGELOG change.

## Optional presenter members (docs-vs-code 7, commit aa292f1, and later commits)

- The `Presenter` docstring lists every optional member that the session looks up: `now`, `ask`, `show_prompt`, `describe`, `dropped_frames` and `size`, and says that `tick`, `ask` and `show_prompt` may raise `SessionAborted`. The `run_items` and module docstrings now say that `ask` collects the responses and `show_prompt` shows the questions before the passage.
- False claims: ARCHITECTURE.md:26 lists only `now`, `ask` and `show_prompt` for a presenter and `drift_correct`, `begin_trial`, `end_trial` and `last_calibration_message` for a tracker. The session also looks up the presenter's `describe`, `dropped_frames` and `size` and the tracker's `last_drift_status`, `repeat_drift_check`, `describe` and `screen_size`. Without `size`, the session checks neither that each passage fits the window nor that the tracker's `screen_size` matches it, so ARCHITECTURE.md:38, which says a presenter "implements the same protocol: `start_passage`, `tick`, `end_passage` and `close`", should add `size`, and ARCHITECTURE.md:40 should say that another tracker reports its pixel frame as `screen_size`.
- For C: the `Tracker` docstring in `trackers.py` could list the tracker's optional members in the same way.

## The version (interface 9 and core 4, commit ce1a081)

- The version is defined once, in `src/readsync/_version.py`, as `0.2.0.dev0`, and the build reads it from there. Between releases, it ends in `.devN`, and `CITATION.cff` gives the last release. At a release, both give the released version. `tests/test_metadata.py` accepts a development version above the cited release and requires the two to agree otherwise, and it checks that the file the build reads defines the version that the package reports. The wheel builds as `readsync-0.2.0.dev0`.
- False claims: CONTRIBUTING.md:27 says to set the version in `src/readsync/__init__.py`, which the build reads, and that a test checks that it agrees with `CITATION.cff`. At a release, the `.devN` suffix is dropped in `_version.py` and the same version set in `CITATION.cff`. After publishing, `_version.py` moves to the next version with `.dev0`. CHANGELOG.md:13 says the version is defined in `src/readsync/__init__.py` and that a test checks that `CITATION.cff` gives the same version. README.md:94 asks users to cite the version they used, and should add that `readsync.__version__` and the `software` field of each `session_start` give it, and that a version ending in `.devN` is unreleased code, so the commit should be cited as well.
- For E: `tests/test_metadata.py` imports `packaging`, which pytest already requires. The `dev` extra could name it.
- CHANGELOG: The version is defined in `src/readsync/_version.py`. Between releases, it ends in `.devN`, and `CITATION.cff` gives the last release.

## Trials closed whatever happens (interface 2 and docs-vs-code 6, commits a43b86b, adfbf08 and f787d17)

- Once `begin_trial` has run, the session calls `end_trial(variables)` whatever happens, so every trial that was opened is closed. `variables` always holds `passage`, `condition` and `status`. The status is `completed`, or `aborted` for an item that stopped early, on an error or at the experimenter's request. If `end_trial` itself raises while an item is stopping on an error, its error is raised with the first one as its context, as with the session's other closing steps. C's backend closes an aborted trial with `TRIAL_RESULT -1`. Before, an item that stopped early left a `TRIALID` without its `TRIAL_RESULT` in the data file.
- False or incomplete claims: ARCHITECTURE.md:32 should add that an item that stops early still closes its trial, marked aborted. README.md:11 stays true.
- CHANGELOG (**alters recorded data**, in the trial paragraph): Every trial carries its `status`, `completed` or `aborted`, as a trial variable, and an item that stops early still closes its trial.

## Trial variables (text-stimuli 9, commit 49560fe)

- The variables that close a trial are `passage`, `condition`, `pair` (the item's `pair` property), `target_ia` (the target word's interest-area number, its index plus one, as Data Viewer numbers interest areas from 1) and `status`. A variable that an item does not define is `None`, which the backend leaves out. A Data Viewer interest-area report can then keep the rows whose interest area is `target_ia`, or `target_ia + 1` for the word after the target.
- Incomplete claims: README.md:13 and ARCHITECTURE.md:66 should name the trial variables.
- For B (optional): the stimulus loader could check that `pair` is a string or a number, the types that interface 2 allows.
- CHANGELOG (**alters recorded data**, data file only): Each trial carries its passage, condition, pair, the target's interest-area number and its status as Data Viewer trial variables.

## Stopping a session (interface 1, hardware 6 and usefulness 5, commits 029911a, 29e4ef8 and 6d3e072)

- `readsync.SessionAborted`, a `RuntimeError`, is raised by a presenter when the experimenter stops the session, which C's `PsychoPyPresenter` does on its quit keys (Escape by default). The session then closes as after any other error. Recording stops if it was running, and the trial is closed as aborted. `session_end` is logged with the status `aborted` and the exception `SessionAborted`. The tracker and the presenter are closed, and the EyeLink's data file is received as the tracker closes. The exception is then raised again for the script.
- `HeadlessPresenter(abort_after_s=...)` raises `SessionAborted` at the first frame, prompt or question that begins once its virtual clock reaches that time, so that a script's handling of a stopped session can be tested.
- Incomplete claims: ARCHITECTURE.md:60, the `session_end` row, should say that `exception` is `SessionAborted` when the experimenter stopped the session and `KeyboardInterrupt` after Ctrl+C in the console. README.md should say how to stop a session and that the script receives `SessionAborted`. ARCHITECTURE.md:15 could name `SessionAborted` in the `session` row.
- For C and D: the examples could catch `SessionAborted` around `run` and `run_items`, report it and still export the partial log.
- CHANGELOG (new features): `SessionAborted` lets the experimenter stop a session, which then closes as aborted with the tracker's data file received. `HeadlessPresenter` raises it at `abort_after_s` for tests.

## Repeated drift checks (interface 3 and hardware 9, commit 6c7d9dd)

- The session calls `drift_correct()` again for as long as the tracker's `repeat_drift_check` is true, which C's EyeLink backend sets when the operator pressed Escape, as SR Research's examples do. Each attempt is logged as its own `drift_check` event, with the calibration outcome after an attempt that was escaped or escalated. There is no limit on the attempts, as in SR Research's examples, because each one needs the operator at the Host PC. A tracker without `repeat_drift_check` gets one check, as before.
- False or incomplete claims: ARCHITECTURE.md:53, the `drift_check` row, should say there is one event per attempt and that a check the tracker asks to repeat runs again before recording. ARCHITECTURE.md:32 should say the same. ARCHITECTURE.md:26 lacks `repeat_drift_check`.
- CHANGELOG (**alters recorded data**): A drift check that the operator escaped is repeated before recording, as in SR Research's examples. Every attempt is logged, so a passage can have several `drift_check` events, each listed in the quality report.

## The headless presenter's settings (interface 6, commit 2447b0b)

- `HeadlessPresenter.describe()` returns `{"presenter": "headless", "rate_hz": ...}`, so a headless session's `session_start` records its presenter.
- Incomplete claim: CHANGELOG.md:7 says the EyeLink and PsychoPy backends report their settings. With C's `NullTracker.describe()`, D's `WebcamTracker.describe()` and this change, every bundled tracker and presenter does.
- CHANGELOG (**alters recorded data**): A headless session records its presenter's settings, including the rate of its virtual clock.

## Frames and dropped frames (interface 5, hardware 8 and usefulness 4, commits 89d63a1, f8fdf36 and 315895a)

- Each `passage_offset` gives the number of frames in the passage as `frames`. The session polls the tracker once per frame. Where the presenter has `dropped_frames()` and it returns a number, the event also gives `dropped_frames`, the frames dropped since `start_passage`, read at the passage's last frame. The session records the value as the presenter reports it. The `passage_offset` marker still carries the passage only.
- False claim: ARCHITECTURE.md:54 lists only `passage` for `passage_onset` and `passage_offset`.
- The refresh-rate measurement, `refresh_hz` and the example's rate (the rest of hardware 8) are C's.
- CHANGELOG (**alters recorded data**): Each `passage_offset` records the number of frames in the passage and, where the presenter reports them, the frames it dropped, which adds the columns `frames` and `dropped_frames` to the event CSV.

## Loss against the frames polled (interface 8 as revised and usefulness 4, commits fd64d42, 7029642, d6af319, 6304fdd and 587196e)

- Each passage's figures gain `n_frames` and `dropped_frames`, which are `None` where the log does not record them, as in older logs and for a passage whose offset never arrived. The existing fields keep their names and types. Their values change as the stale-sample section and the next bullet describe.
- Without `expected_rate_hz`, a passage whose offset records its frames expects one new sample per frame, but only when the `tracker` entry of `session_start` gives the backend `eyelink` or `null`. `EyeLinkTracker.describe()` and C's `NullTracker.describe()` record these, and both trackers deliver samples at least as fast as a display refreshes. For any other backend, such as D's `webcam`, and for a log without a tracker entry, `sample_loss` is `None` unless a rate is given. Measured against the frames, a 30 Hz webcam on a 60 Hz display would show about half its samples lost when none were. A given rate still decides the expected samples, whatever the tracker. The session's loss, without a rate, covers the passages whose own loss used their frames, so it leaves out a passage whose offset never arrived. A log without frame counts still gives a report, with no loss figure unless a rate is given.
- `NullTracker` has no `describe()` on this branch, so until C's is merged, `log_quality(log)` gives the README quick start no loss figure. The test trackers `_LosingTracker` and `_StallingTracker` in `tests/test_quality.py` return the record of C's `NullTracker.describe()` from their own `describe()`, which becomes redundant at the merge.
- What the README must say: README.md:13 gives the loss only "given the expected sampling rate". It should say that the loss of an EyeLink session is counted against the frames polled, and that a session with any other tracker needs the expected sampling rate for a loss figure. README.md:15, on the webcam, should say that a webcam session's quality report needs `expected_rate_hz`, the lowest of the display's refresh rate, `max_rate_hz` and the camera's frame rate. README.md:62 can call `log_quality(log)`, with a comment that the loss is counted against the frames polled and that a tracker other than the EyeLink needs `expected_rate_hz`.
- Other false or incomplete claims: ARCHITECTURE.md:68 says that the expected rate is the lower of the display's refresh rate and the tracker's output rate. It should say that each passage's figures include its frames and dropped frames, that without a rate an EyeLink session expects one new sample per frame and that any other tracker needs the rate.
- For D: a webcam example that reports quality must pass the webcam's rate. `WebcamTracker.describe()` records the backend `webcam`, so without a rate the report gives no loss figure.
- CHANGELOG (**alters reported figures**): The quality report gives each passage's frames and dropped frames. Without `expected_rate_hz`, it measures the loss of an EyeLink session against the frames polled. A session with any other tracker, and a log that records no frames, still need `expected_rate_hz` for a loss figure.

## Provenance (interface 7, core 4, text-stimuli 7 and usefulness 6, commits 3db9862, 2c3e6ad, 42c52a2, 7d0976e, 8d9f816, 335dae3, 01518db and 5eb6143)

- `session_start` records `software`, `started_utc`, `layout` and `passages_sha256`. `software` gives the package version as `readsync`, the Python version as `python` and the platform, from `platform.platform()`, as `platform`. The platform names the operating system and its release and, on Linux and macOS, the machine's architecture. On Linux it also names the C library and its version. It never names the computer or its user. `started_utc` is the time at which `session_start` was appended, as `%Y-%m-%dT%H:%M:%SZ` in UTC. `layout` is the fixed-width layout as a mapping, so `FixedWidthLayout(**event["layout"])` rebuilds it, and `passages_sha256` gives the SHA-256 digest of each passage's text in UTF-8, by passage id. All but `started_utc` are computed before the tracker connects, and a passage id given to two different texts raises `ValueError` there, before the participant is calibrated.
- `readsync.SetupRecord` is a frozen record of the physical set-up, passed as `ReadingSession(setup=...)` and recorded as `setup`. Its fields are optional: `viewing_distance_m`, `screen_size_m` (width and height), `head_support` (at most 60 characters) and `lighting` (`dark`, `moderate` or `light`, the wording of item A8 of Dunn et al., 2024). Each length must be greater than 0 and less than 5 metres, so that a value typed in centimetres is refused, and a value outside the limits raises `ValueError`. The session refuses, with `TypeError`, a `setup` that is neither `None` nor a `SetupRecord`, because a mapping could carry free-form notes about a participant into the unencrypted CSV. The message names only the value's type, so such notes are not repeated in it.
- A2 drops `started_utc` from the event CSV unless asked, and `interest_areas_to_csv(..., log=log)` checks the layout and the passage hashes against the log.
- False or incomplete claims: ARCHITECTURE.md:51, the `session_start` row, lists `participant`, `session`, `planned`, `tracker` and `presenter` only. ARCHITECTURE.md:46 says a session refuses a log that already holds records, and could add passages in which one id is given to two texts. SECURITY.md:7 lists what the log holds. The log now also holds the set-up and the date and time of the session, which is an indirect identifier. README.md:94 (see the version section). The README quick start could show a `SetupRecord`.
- CHANGELOG (new features, **alters recorded data**): `session_start` records the readsync version, the Python version, the platform, the start time in UTC, the layout and a SHA-256 digest of each passage's text. When a `SetupRecord` is given, it also records the physical set-up. These add the columns `software`, `layout`, `passages_sha256` and `setup` to the event CSV. The export leaves out the start time unless asked. (**breaks scripts**) A session refuses a passage id given to two different texts.

## Docstring wording and the tests' trackers (review, commits 8448d85, 1d65908 and 8c18174)

- The docstrings of the module, `SessionAborted`, `HeadlessPresenter`, `QualityReport` and the low-rate check state the same facts in shorter sentences. The `SessionAborted` docstring now says that recording stops if it was running, because the experimenter can also stop a session at a prompt or a question.
- The session and quality tests no longer pass `rate_hz` to `NullTracker`, which C deprecates. No test needs a tracker's sampling rate.
- No documentation or CHANGELOG change beyond the sections above.

## Findings rejected, deferred or left to others

- Interface 4 and hardware 10, session side: dropped by the revised interface 4. The session logs no `recording` event and looks up no `recording_mode`, because in pylink's dummy mode `getSampleRate` and `getModeData` return placeholders and the data file already records the rate and eyes of every block. C checks the eye in `start_recording`. No such code had been written.
- Core 4's verifier proposed the top-level fields `readsync_version` and `python_version`. Interface 7's `software` mapping supersedes them.
- Text-stimuli 7's verifier advised against a check that refuses a different layout at export. The revised interface 7 asks A2 for that check, and it supersedes the advice.
- Usefulness 6: only the provenance part of interface 7 is done here. The reporting module, trigger codes and BIDS metadata are outside this round's brief.
- Hardware 8: the refresh-rate measurement and the example's expected rate are C's.
- For D (optional, from core 4's verifier): `examples/webcam_live_demo.py:347` writes its own `session_start`, which holds none of the fields above.
- The review's proposal to mark the core 2 CHANGELOG line **alters recorded data**: not applied, as its verifier advised. No bundled marker sink or layout evaluates as false, so no recording made with them changes.
- Core 2 and core 11: the `export.py` default and the storage tests are A2's, and so is the note on the logged layout that text-stimuli 7's verifier proposed for the `interest_area_rows` docstring.
