# Notes from C: EyeLink and PsychoPy backends, Data Viewer messages and the example

Branch `impl/C`. Files changed: `src/readsync/trackers.py`, `presenters.py`, `dataviewer.py`, `tests/_fake_psychopy.py`, `tests/test_trackers.py`, `tests/test_presenters.py`, `tests/test_dataviewer.py` and `examples/run_session.py`. There is no new test file.

Each section below gives the commits, the facts that the shared documentation must now state, the documented claims that have become false (file and line on the base commit 5d2923f, which this branch leaves unchanged) and a CHANGELOG line. As in NOTES-A1.md, CHANGELOG lines are marked **breaks scripts**, **alters recorded data** or **alters reported figures** where that applies.

## Dependency on impl/A1 and the checks

The last commit on the branch, "Stop the session when the experimenter presses Escape", imports `SessionAborted` from `readsync.session`, which impl/A1 defines (interface 1). From that commit on, `import readsync` fails on impl/C alone, so impl/A1 must be merged before impl/C or together with it. impl/A1 has not been merged into impl/C.

- Every earlier commit passes ruff, mypy and the full suite on impl/C alone. At the commit before the last, 246 tests pass, up from 184. The suite's warnings are DeprecationWarnings from the existing session and quality tests, which pass `rate_hz` to `NullTracker` (section 11). One more comes from pylink's compiled module.
- On a scratch merge of impl/C with impl/A1, ruff and mypy pass and all 307 tests pass, including those of the last commit.
- The commits made after the review of impl/C (see "Review of impl/C") were checked on a scratch merge of impl/C into `claude/writing-codebase-standards-d57l3n`, which already holds impl/A1, A2, B, D and E. There, ruff and mypy pass, all 542 tests pass and the web demo's 38 node tests pass.
- `examples/run_session.py` is written for the merged quality report (interface 8). It calls `log_quality(log)` without a rate, which measures each passage's sample loss against the frames it polled. On impl/C alone, the same call reports no loss, because the report there needs a rate.

## 1. Data-file names that an earlier session used (hardware 0, engineering 0, docs-vs-code 0 and text-stimuli 0, commit d133989)

- `EyeLinkTracker.connect()` raises `FileExistsError` when the local data file already exists or, with `interest_area_files`, when an interest-area set named after it (`<stem>_001.ias` and so on) exists beside it. The local data file is `receive_to`, or `edf_name` in the working directory. The check runs after pylink is imported and before the Host PC is reached, so no participant has been calibrated. It applies in dummy mode too, which writes the sets. Names are compared ignoring case, as on Windows and macOS, and another session's sets, such as `P1_PRAC_001.ias` beside `P1.edf`, do not count.
- The reason: the sets are named after the local data file, so a second session under the same name replaced the first session's sets while the first data file still named them. pylink, for its part, saves a fetched data file under another, unused name when the target exists.
- `dataviewer.write_ias` raises `FileExistsError` and never replaces a file.
- Each session therefore needs its own `receive_to`, or its own `edf_name` when `receive_to` is not set. The default name works once per working directory.
- False claims: README.md:52 suggests `EyeLinkTracker()` "in the laboratory", whose default name is refused from the second session in the same directory. README.md:73 gives `receive_to="data/s01.edf"`, which is refused for the second participant. A name per session, such as `receive_to=f"data/{participant}-s2.edf"`, matches the log's name on README.md:80 (see also section 12). ARCHITECTURE.md:40 and ARCHITECTURE.md:66 should say that each session needs its own local data file and that `connect` refuses one that exists or whose sets do.
- CHANGELOG (behaviour changes, **breaks scripts**): `EyeLinkTracker.connect` refuses a local data file, or interest-area sets named after it, left by an earlier session, so give each session its own `receive_to`, or its own `edf_name` when `receive_to` is not set. `write_ias` no longer replaces a file. This belongs after the sentence on cleanup and outside the sentence "These checks run before the tracker connects", because this check runs while the tracker connects.

## 2. Local data-file names that the trial message cannot carry (hardware 2 and text-stimuli 1, commit ce83637)

- `dataviewer.ias_file_name(data_file, trial)` gives a trial's set name, `<stem>_<trial>.ias` with the trial in three digits or more. It raises `ValueError` when the name contains whitespace or when `!V IAREA FILE <name>` would exceed the 128-character message limit.
- `trial_start_messages` sends the name unchanged and raises `ValueError` for such a name. Before, it turned whitespace into underscores and cut the message, so the message named a file that does not exist.
- With `interest_area_files`, `EyeLinkTracker(receive_to=...)` raises `ValueError` when the file's name contains whitespace or has more than 105 characters before its extension. Spaces in the directory are accepted.
- False claims: none. CHANGELOG.md:5 can add, after "named after it and the trial's position in the session": "The local file's name must therefore contain no whitespace and have at most 105 characters before its extension."
- CHANGELOG (behaviour changes, **breaks scripts**): `EyeLinkTracker` refuses a `receive_to` whose file name contains whitespace or has more than 105 characters before its extension, because each trial's `!V IAREA FILE` message names the trial's interest-area set after that file. Before, such a name made every trial's message name a set that does not exist.

## 3. A whole session in pylink's dummy mode (hardware 1 and docs-vs-code 1, commit a059f59)

- In dummy mode, `calibrate()` opens no setup screen and sets the calibration message to `not calibrated: pylink dummy mode`, and `drift_correct()` runs no check and returns `None` with no status. SR Research's examples skip both in dummy mode: without a tracker, pylink's drift check raises "Invalid tracker mode", and its setup screen can wait indefinitely.
- In the merged log, each skipped check is a `drift_check` event whose `error` is null and which has no `drift_status`. The session counts such a check as aborted, so a `calibration` event with the dummy-mode message follows it. No gaze arrives, so the quality report gives each passage a sample loss of 1. `describe()` records `dummy`.
- A test, skipped without pylink, runs a whole `ReadingSession` with `EyeLinkTracker(dummy=True)` and `HeadlessPresenter`. It replaces the test that ran the backend's calls one by one.
- False claims: README.md:21, ARCHITECTURE.md:40, CHANGELOG.md:5 and CONTRIBUTING.md:15 say that the backend's connection, trial, recording and closing calls run in pylink's dummy mode. A whole session now runs there, with calibration and the drift check skipped as in SR Research's examples. Their statements that calibration, the drift check and recording still have to be validated with a tracker remain true. ARCHITECTURE.md:53, the `drift_check` row, should add that `error` is null when the check is skipped in dummy mode. ARCHITECTURE.md:50, the `calibration` row, should add that the dummy-mode message is then logged after every check.
- CHANGELOG (defects): `EyeLinkTracker(dummy=True)` could not run a session, because without a tracker pylink's drift check raises and its setup screen can wait indefinitely. In dummy mode, the backend now skips calibration and the drift check, as SR Research's examples do, and logs `not calibrated: pylink dummy mode` as the calibration outcome.

## 4. Repeated drift checks and a lost link (hardware 9 and interface 3, commit da85c72)

- `drift_correct()` sets `repeat_drift_check` when the check returned pylink's `ESC_KEY`, which it does after the operator pressed Escape to open the Setup menu. The merged session then runs the check again and logs every attempt (see NOTES-A1.md).
- As in SR Research's examples, `drift_correct()` first checks that the link is connected and that pylink has reported no break, such as Ctrl-C. Otherwise, it raises `RuntimeError`, and the session ends as aborted.
- False claims: ARCHITECTURE.md:26 lacks `repeat_drift_check` and `last_drift_status` among a tracker's optional members (NOTES-A1.md says the same). For ARCHITECTURE.md:32 and ARCHITECTURE.md:53, see NOTES-A1.md.
- CHANGELOG (new features, **alters recorded data**): After the operator presses Escape during a drift check, the EyeLink backend asks for another check, as SR Research's examples do, so recording starts only after a check that was not escaped. A lost link, or a break that pylink reports, stops the session before the check.

## 5. Settings the tracker refuses (hardware 10, first part, commit 39565be, and review findings 1 and 24)

- `connect()` raises `RuntimeError` when `openDataFile` returns an error, naming the file, and when a configuration command returns a result other than 0, naming the command and the result. The message says that the setting may not have taken effect, because a result such as `NO_REPLY` need not mean a refusal. The commands set the sample rate, the calibration type, the screen coordinates, the parse type, the event filter, the data file's sample fields when given and the link's sample fields. One more adds the preamble line of section 10.
- What pylink documents: 0 as success for `openDataFile`, and 0 as `OK_RESULT` for the result that `commandResult()` reads, which can also be `NO_REPLY`. `sendCommand`'s docstring says only that it returns the command result and raises when the command cannot be sent.
- What is known of the results beyond that: pylink's dummy mode returns 0 for any command, even a nonsense one. A reviewer called pylink 2.2.596's `sendCommand` over a stand-in for its C library. For the results 1, -1 to -5 and -100, pylink raised `RuntimeError` itself, with a message such as "Bad value" that does not name the command. Other results, such as `NO_REPLY` (1000) and 27, were returned, and `connect()` raises for those. Which result a tracker gives for a setting it refuses, such as a sample rate it does not offer, has not been checked with a tracker (see "Checks for the lab").
- `close()` fetches no data file that holds only its configuration (section 8), so after a refused setting the error reported is the one that stopped the session, and the session can be run again under the same names.
- With the default `sample_rate=1000`, a tracker that does not report success for 1000 Hz stops the session at `connect()`.
- False claims: none. ARCHITECTURE.md:40 could say that `connect` stops on a refused setting.
- CHANGELOG (behaviour changes, **breaks scripts**): `EyeLinkTracker.connect` raises `RuntimeError` when the tracker cannot open the data file or does not report success for a setting, such as the sample rate. Before, the session went on without a data file, or with the tracker's own setting while the log recorded the requested one, unless pylink raised the error itself.

## 6. The eye the session uses (hardware 10 and interface 4, commit d5d0afb)

- `start_recording()` reads `eyeAvailable()` after `pumpDelay(100)`, as SR Research's examples do. When no eye is recorded, or `eye` names an eye that is not recorded, it stops recording and real-time mode and raises `RuntimeError`, and the session ends as aborted. Before, every sample was invalid and the session ran to its end without word or region events.
- There is no `recording_mode` attribute and no `recording` event (revised interface 4).
- False claims: none. ARCHITECTURE.md:40 says that `eye` chooses which eye drives the online events and that the data file keeps every recorded eye, which stays true. It should add that the session stops when the tracker does not record that eye.
- CHANGELOG (behaviour changes, **breaks scripts**): `EyeLinkTracker.start_recording` raises `RuntimeError` when the tracker records no eye, or not the eye that `eye` names, where the session ran to its end with every sample invalid.

## 7. Trial results and variables (interface 2, with the backend side of hardware 6 and text-stimuli 9, commit c7991ec)

- `EyeLinkTracker.end_trial(variables)` sends each variable whose value is not `None` as `!V TRIAL_VAR <name> <value>`, whatever its name, so the merged session's `pair`, `target_ia` and `status` reach the data file. It closes the trial with `TRIAL_RESULT 0` for the status `completed` and `TRIAL_RESULT -1` for `aborted`, pylink's `TRIAL_OK` and `TRIAL_ERROR`. A trial without a status is closed with 0, and any other status raises `ValueError` before anything is sent.
- `dataviewer.trial_end_messages` takes a keyword argument `result`, 0 by default.
- False claims: none. README.md:13 and ARCHITECTURE.md:66 can add that a trial that stopped early is closed with `TRIAL_RESULT -1`, so that an analysis can tell it from a passage read to its end.
- CHANGELOG (trial paragraph, **alters recorded data** in the data file): The EyeLink backend closes a trial that stopped early with `TRIAL_RESULT -1`, pylink's `TRIAL_ERROR`, and sends the trial's `status` as a trial variable.

## 8. Closing after a failed transfer or a failed start (hardware 11, commit 61eedb2, and review finding 1, commit 3f54225)

- `close()` closes the link and releases the calibration graphics even when `receiveDataFile` raises. The error still propagates, and the data file stays on the Host PC under `edf_name`, so fetch it from there before running another session under the same `edf_name`. A second `close()` does nothing.
- `close()` fetches the data file once calibration, a trial or recording has begun. A session that stopped before then, after a refused setting or calibration graphics that failed to open, leaves its data file on the Host PC, where it holds only its configuration. Fetched, that file would have made `connect()` refuse to run the session again under the same names (section 1). A script that records without trials still receives its recording.
- False claims: none.
- CHANGELOG (defects): When the data-file transfer failed, `EyeLinkTracker.close` left the link and the calibration graphics open. Both are now released, and the error still propagates, with the data file left on the Host PC.
- CHANGELOG (behaviour changes): `EyeLinkTracker.close` fetches the data file only once calibration, a trial or recording has begun, so a session that stopped before calibration leaves no local data file and can be run again under the same names.

## 9. Sample fields in the data file (hardware 15 and usefulness 1, commit 5248e29)

- `EyeLinkTracker` takes `file_sample_data`. With `None`, the default, it sends no `file_sample_data` command, so the fields that pylink selects on connecting stay in place. pylink 2.2.596 selects `LEFT,RIGHT,GAZE,AREA,GAZERES,STATUS,HREF,PUPIL,BUTTON,INPUT` and adds `HTARGET` when the Host software is version 4 or later. `AREA` is pupil area, as pylink documents it, and cannot be added after the session.
- A string names the fields, separated by commas or spaces and compared ignoring case. The accepted names are `AREA`, `BUTTON`, `GAZE`, `GAZERES`, `HREF`, `HTARGET`, `INPUT`, `LEFT`, `PUPIL`, `RAW`, `RIGHT` and `STATUS`, and the list must include `LEFT`, `RIGHT` and `GAZE`. Anything else raises `ValueError` when the tracker is created.
- `readsync.trackers.MINIMAL_SAMPLE_DATA` is `LEFT,RIGHT,GAZE,STATUS`, the set readsync used to impose, for studies whose approval asks for the minimum.
- `describe()` records `file_sample_data`, which is `None` when pylink's fields were kept. The link still carries `LEFT,RIGHT,GAZE,STATUS`, recorded as `link_sample_data`.
- False claims: SECURITY.md:7 says the EDF "holds the full-rate gaze record". By default, it now also holds pupil size and the other fields above, which need the same care, and `file_sample_data=MINIMAL_SAMPLE_DATA` leaves them out. ARCHITECTURE.md:66 says the data file "holds the full-rate gaze, the markers as messages and one trial per passage" and should name pupil size and the setting.
- CHANGELOG (behaviour changes, **alters recorded data**): The EyeLink data file keeps the sample fields that pylink selects, pupil size among them, where readsync narrowed them to gaze and status, so the files are larger. `EyeLinkTracker(file_sample_data=...)` sets the fields, and `MINIMAL_SAMPLE_DATA` gives the former set.

## 10. Software and settings on record (engineering 11 and interface 6, commit 178cfde)

- After opening the data file, `EyeLinkTracker` sends `add_file_preamble_text 'RECORDED BY readsync <version>'`. SR Research's demos send such a line, because Data Viewer's Inspector shows a preamble line that starts with `RECORDED BY`. This has not been checked in Data Viewer.
- While configuring, it reads the Host PC's version string once into `host_version`, which stays `None` in dummy mode. No model is inferred from it.
- `describe()`, which `session_start` records, gives `backend`, `manufacturer` (`SR Research`), `dummy`, `host_version`, `pylink` (pylink's version, or `None` when pylink gives none as a string), `screen_size`, `sample_rate`, `calibration`, `eye`, `edf`, `local_edf`, `file_sample_data`, `link_sample_data`, `file_event_filter` and `parse_type`. The last four come from the settings sent to the tracker. With a tracker, `connect` stops on a setting for which the tracker does not report success (section 5). In dummy mode, pylink accepts any setting.
- `local_edf` is the data file's name without its folder, for example `s01.edf` (revised interface 6, review findings 3, 16 and 20, commit bb6f8c7). An absolute `receive_to` therefore puts no folder or user name in the log or the event CSV. The name itself is recorded as given, so a name that holds the date of the session, as PsychoPy's data-file names do, puts that date in the CSV, although `log_to_csv` otherwise leaves the session's start time out (see "For other clusters").
- False claims: CHANGELOG.md:7 says that the EyeLink and PsychoPy backends report their settings. With `NullTracker.describe()` (section 11) and A1's headless presenter, every bundled tracker and presenter does. ARCHITECTURE.md:51, the `session_start` row, could list the EyeLink's fields or point to `describe()`.
- CHANGELOG (new features, **alters recorded data**): The EyeLink data file names the software that wrote it in a `RECORDED BY readsync <version>` preamble line. The tracker settings in `session_start` add the manufacturer, dummy mode, the Host PC's version string, pylink's version, the name of the local data file and the sample, event and parse settings sent to the tracker.

## 11. NullTracker (hardware 13 and interface 6, commit e2d51b5)

- `NullTracker(rate_hz=...)` issues a `DeprecationWarning`, and so does reading or setting the `rate_hz` attribute, which keeps the value given, 60 by default (review finding 22, commit ed7235f). The tracker returns a sample at every poll while recording, so its rate is the presenter's frame rate.
- `NullTracker.describe()` returns `{"backend": "null", "synthetic": True}`, so `session_start` marks the gaze as synthetic.
- False claims: none. The README's quick start does not pass `rate_hz`.
- CHANGELOG (behaviour changes, **alters recorded data**): `session_start` marks `NullTracker`'s gaze as synthetic. `NullTracker`'s `rate_hz` parameter and attribute, which had no effect, are deprecated.

## 12. Tracker protocol, calibration graphics and docstrings (docs-vs-code 8 for the Tracker protocol, hardware 3 for the docstrings, engineering 10 and prose 19, commit 8da19c7)

- The `Tracker` docstring states when the session calls each method. It also lists the optional members that the session looks up: `screen_size`, `describe`, `begin_trial`, `end_trial`, `drift_correct`, `last_drift_status`, `repeat_drift_check` and `last_calibration_message`. `close` may follow a `connect` that raised or was never reached. A `start_recording` that raises must stop any recording it began, because the session then calls no `stop_recording`. `poll` may return the same sample again.
- The `graphics` and `graphics_factory` docstrings say that pylink's built-in SDL graphics need SDL2 libraries, which pylink's wheels do not include and the EyeLink Developers Kit installs, and that they draw in a full-screen window of their own until `close()`. To calibrate in the experiment's window, install `psychopy-eyelink-coregraphics`, which SR Research publishes on PyPI, and pass `graphics_factory=lambda link: EyeLinkCoreGraphicsPsychoPy(link, presenter.window)`. On a Retina Mac, SR Research's examples also call the graphics object's `fixMacRetinaDisplay()`.
- The coverage pragmas on the EyeLink methods are gone, and the test module's docstring says what runs against stand-ins and what only the lab can check. The suite covers 98% of `trackers.py`.
- No CHANGELOG line for the docstrings.
- False claims: ARCHITECTURE.md:26 lists only `drift_correct`, `begin_trial`, `end_trial` and `last_calibration_message` as a tracker's optional members. ARCHITECTURE.md:40 says that the graphics class comes "from SR Research's PsychoPy examples, which are licensed to SR Research's customers and so are not included here". Hardware 3's verifier suggests: "…with the class from SR Research's psychopy-eyelink-coregraphics package on PyPI. Its files restrict use to SR Research's licensees, although PyPI lists it under GPLv3, so readsync neither bundles it nor declares it as a dependency." ARCHITECTURE.md:40 should then add that pylink's built-in graphics need SDL2 libraries that the EyeLink Developers Kit installs and draw in a full-screen window of their own.
- README.md:69-83 (hardware 3): the EyeLink example passes no graphics, so it calibrates with pylink's built-in graphics, which fail without the SDL2 libraries and otherwise open a second full-screen window. With section 1's per-session name, the example becomes:

  ```python
  from EyeLinkCoreGraphicsPsychoPy import EyeLinkCoreGraphicsPsychoPy   # pip install psychopy-eyelink-coregraphics
  from readsync import (
      EyeLinkMarkerSink, EyeLinkTracker, LSLMarkerSink, MultiMarkerSink, PsychoPyPresenter,
  )

  presenter = PsychoPyPresenter()
  tracker = EyeLinkTracker(
      edf_name="s2",
      receive_to=f"data/{participant}-s2.edf",   # one local data file per session
      # Calibrate in the experiment's window, as SR Research's PsychoPy examples do.
      graphics_factory=lambda link: EyeLinkCoreGraphicsPsychoPy(link, presenter.window),
  )
  ```

  The session then takes `presenter=presenter`. The README's Install section should add that calibrating in the PsychoPy window needs `pip install psychopy-eyelink-coregraphics` and that pylink's built-in graphics need the SDL2 libraries that the EyeLink Developers Kit installs. Do not add the package to the `eyelink` extra, which CI installs.
- CHANGELOG (for the README change): The README's EyeLink example calibrates in the PsychoPy window with SR Research's `psychopy-eyelink-coregraphics` package.

## 13. Keyboard stand-in and passage screens (hardware 12, commit 5bff49a)

- Tests only. The PsychoPy stand-in's `getKeys` returns only the keys in `keyList`, as PsychoPy's does, and fails a test that polls after its scripted presses have run out. Since the review, it also keeps the presses received and reports releases, as PsychoPy 2024.1 and later do (section 18). New tests drive a passage, a prompt and a question through the stand-in and check what is drawn before each flip and which keys end each screen.
- False claims: README.md:21 says that the drawing of passages is not tested against the stand-in. It now is, along with the prompt, the refresh-rate measurement and the dropped frames. Drawing on a real display, where font metrics and positions matter, is not tested. CONTRIBUTING.md:15 could add that the keyboard stand-in filters keys and reports releases as PsychoPy does.
- No CHANGELOG line.

## 14. Retina displays (hardware 5 and docs-vs-code 5, commit 7d404b4)

- The presenter no longer passes `useRetina=False`. PsychoPy ignores that argument outside macOS, overrides it on macOS from release 2025.1 and refuses it there with `ValueError` in its 2024 releases.
- On a Retina display, `win.size` counts the display's pixels, two to a point, while PsychoPy draws a `pix` unit one point wide. The presenter therefore measures its window in points, so `size`, the interest areas and an eye-tracker's `screen_size` are all in points. For full screen, `size` must be the resolution that the display looks like in System Settings. A full-screen window at the native resolution is refused, and a windowed presenter now opens.
- This follows PsychoPy's source and has not been run on a Mac.
- False claims: CHANGELOG.md:15 says that the presenter "opens its window with `useRetina` off". Replace its sentence with: "`PsychoPyPresenter` raises an error when the window opens at a size other than `size`, so set `size` to the display's resolution, which on a Retina display is the resolution it looks like, in points." ARCHITECTURE.md:38 and README.md:66 say to run full screen "at the display's resolution" and should add the same qualification for Retina displays.
- CHANGELOG (behaviour changes, **breaks scripts** run full screen at a Retina display's native resolution): On a Retina display, `PsychoPyPresenter` measures its window in points, the unit PsychoPy draws in, so `size` is the resolution the display looks like. A full-screen window at the native resolution is refused, because words would be drawn at twice their distance from the centre. A window that is not full screen now opens.

## 15. Refresh rate and dropped frames (hardware 8 and interfaces 5 and 6, commit 77737d6)

- The presenter opens its window with PsychoPy's `checkTiming` off. Once the window's size has been checked, it measures the refresh rate once with `win.getActualFrameRate()`. `refresh_hz` is that rate rounded to two decimals, or `None` when PsychoPy finds no stable rate. With `checkTiming` off, PsychoPy opens the window with a frame period of 1/60 s and a dropped-frame threshold of 1.2 periods. The presenter sets both from the rate it measured, keeping 60 Hz when the rate is unknown. The PsychoPy stand-in now opens such a window with PsychoPy's values, and a test checks the frame period (review findings 14 and 26, commit ab5659b).
- Frame intervals are recorded during passages only. `dropped_frames()` returns the frames that PsychoPy counted as dropped since `start_passage`, or `None` before the first passage or without a measured rate. The merged session records it on `passage_offset` (see NOTES-A1.md).
- `describe()` gains PsychoPy's version as `psychopy` and the measured rate as `refresh_hz`. Both are `None` until the window opens. The merged session opens the window before it logs `session_start`, so the record holds both. The monitor profile is not recorded.
- False claims: ARCHITECTURE.md:38 should say that the presenter measures the refresh rate when its window opens, records it with PsychoPy's version and counts the frames dropped in each passage. ARCHITECTURE.md:68 names the display's refresh rate in the expected rate and can add that `session_start` records the measured one (NOTES-A1.md covers the rest of that sentence).
- CHANGELOG (new features, **alters recorded data**): `PsychoPyPresenter` measures the display's refresh rate when its window opens and records it as `refresh_hz`, with PsychoPy's version, in the presenter settings of `session_start`. It counts the frames dropped in each passage, which the session records on `passage_offset`.

## 16. The example (hardware 8, hardware 13 and the example's part of hardware 3 and hardware 4, commit 8c11649)

- `examples/run_session.py` calls `log_quality(log)` without a rate. With the merged quality report, each passage's loss is then measured against the frames it polled, which suits `NullTracker` and an EyeLink alike. Before, it passed `expected_rate_hz=60` whatever the display, which hid loss on a faster display and, with the merged report, raises `ValueError` there. It no longer passes `NullTracker` the ignored `rate_hz`.
- Its docstring says that PsychoPy 2026.2 needs Python 3.10 to 3.12 and how to calibrate an EyeLink in the presenter's window.
- A test runs the example through the PsychoPy stand-in on a 120 Hz display, with warnings raised as errors.
- False claims: README.md:62 passes `expected_rate_hz=60` with the comment that the session polls once per display frame. That holds for `HeadlessPresenter`, whose clock runs at 60 frames a second, but on a screen the call should leave the rate out (NOTES-A1.md says the same).
- CHANGELOG (defects, **alters reported figures**): `examples/run_session.py` measures sample loss against the frames polled, where it assumed a 60 Hz display.

## 17. Stopping a session with Escape (interface 1 and hardware 6, the last commit)

- `PsychoPyPresenter` takes `quit_keys`, `("escape",)` by default. A quit key pressed during a passage, a prompt or a question raises `readsync.SessionAborted`, even when it is pressed and released between two frames (section 18). The merged session then closes as after any other error: it closes the trial as aborted, logs `session_end` with the status `aborted` and the exception `SessionAborted`, closes the tracker, which receives the EyeLink data file, and raises the exception again for the script (see NOTES-A1.md).
- Keys pressed during calibration and the drift checks go to the tracker, and the presenter clears the keyboard before each screen, so they do not stop the session. A key still held when a screen begins does not count when it is released either.
- A quit key that also advances a passage or answers a question (`y` or `n`) raises `ValueError` when the presenter is created.
- A string for `advance_keys` or `quit_keys` raises `TypeError`, which shows the tuple to pass (review findings 2 and 23, commit e732d82). `quit_keys=("escape")`, without its comma, is the string `"escape"`, whose letters the presenter took for keys: Escape no longer stopped the session, and a reader's `e` or `s` did.
- `describe()` records `quit_keys`.
- `examples/run_session.py` catches `SessionAborted`, says that the session was stopped and still exports the log, the interest areas and the quality report. A test stops it with Escape.
- False claims: the README does not say how to stop a session. It should say that Escape stops a session on the PsychoPy presenter and that the script then receives `SessionAborted`. ARCHITECTURE.md:38 should name the quit keys. For ARCHITECTURE.md:60, the `session_end` row, see NOTES-A1.md.
- CHANGELOG (new features, **alters recorded data**): The experimenter can stop a session with Escape on the PsychoPy presenter's passage, prompt and question screens, and `examples/run_session.py` still exports what was recorded. `PsychoPyPresenter(quit_keys=...)` sets the keys, and `session_start` records them. (**breaks scripts**) A presenter whose `advance_keys` include Escape needs other `quit_keys`, and a single key given as a string, such as `advance_keys="x"`, which worked by accident, raises `TypeError`.

## 18. Keys pressed and released between two polls (review findings 0, 4, 5 and 19, commits 07882d1 and d0d19c6)

- Since PsychoPy 2024.1, `KeyboardDevice.getKeys(waitRelease=False)` leaves out a press whose release arrived before the poll, although its docstring says that every press is returned. Every release from 2024.1 to 2026.2.5 has this filter, and the `present` extra allows all of them. The presenter polled once per frame with `waitRelease=False`, so a tap shorter than a frame, or any tap during a slow frame, could be missed. A question then recorded the response time of a later press, a passage ran on, and an Escape tap did not stop the session.
- The presenter now also fetches released presses. PsychoPy reports a release later on the same press object, so the presenter notes each press it returns and each press held when a screen begins, such as the space bar that accepted a drift check. The release of a noted press does not count again. The presses of one poll are taken in the order their keys went down, so the earlier of two answers counts.
- The PsychoPy stand-in keeps the presses received and not yet returned, as PsychoPy's `responses` list does, and reports a release on the same press object. The tests cover a tap between two polls on each screen and for the quit key. They also cover a press whose release comes on the next screen, keys held when a passage or a question begins, an Escape pressed before a screen and the order of two presses in one poll.
- This follows PsychoPy 2026.2.5's keyboard code, which the review's verifiers ran on a simulated Psychtoolbox queue. It has not been run on a real keyboard (see "Checks for the lab").
- False claims: none.
- CHANGELOG (defects, **alters recorded data**): With PsychoPy 2024.1 or later, `PsychoPyPresenter` could miss a key pressed and released between two frames, such as a brief tap during a slow frame. A question then recorded the response time of a later press, and an Escape tap did not stop the session. Such taps now count.

## Hardware 4: the `present` extra on Python 3.13 and 3.14

PsychoPy's latest release, 2026.2.5, declares `Requires-Python <3.13,>=3.10` on PyPI, so `pip install -e ".[present,eyelink,lsl]"` (README.md:27) fails on Python 3.13 and 3.14 and installs none of the three extras. CHANGELOG.md:13 says that Python 3.13 and 3.14 are supported and tested, which holds for everything but the `present` extra. My part is the sentence "PsychoPy 2026.2 needs Python 3.10 to 3.12." in the docstring of `examples/run_session.py`. Hardware 4's verifier proposes the rest:

- README.md, Install block: put PsychoPy on a line of its own, so that on Python 3.13 or later the failure no longer takes pylink and pylsl with it:

  ```bash
  pip install -e ".[dev]"            # core, tests and linters
  pip install -e ".[present]"        # PsychoPy, for presenting passages on a screen
  pip install -e ".[eyelink,lsl]"    # SR Research's pylink and Lab Streaming Layer
  pip install -e ".[webcam]"         # MediaPipe, for webcam gaze
  ```

- README.md:31, after "The core depends only on `cryptography`.": "PsychoPy's latest release, 2026.2, installs only on Python 3.10 to 3.12, so the `present` extra, and with it `PsychoPyPresenter`, `examples/run_session.py` and `examples/webcam_session.py`, needs one of those versions. The core and the other extras also install on Python 3.13 and 3.14."
- CHANGELOG.md:13: "Python 3.13 and 3.14 are supported and tested, except for the `present` extra: PsychoPy's latest release, 2026.2, installs only on Python 3.10 to 3.12."
- Name the release (2026.2) in each of these sentences, because the verifier found that PsychoPy's development branch already declares Python 3.11 to 3.14. Do not add a `python_version` marker to the extra: on Python 3.13 it would install without PsychoPy, and the presenter would fail only when a passage starts.

## For other clusters

- A1: `tests/test_session.py:31`, `139` and `292` and `tests/test_quality.py:22` on impl/A1 pass `rate_hz=30` to `NullTracker` or a subclass of it, which now issues a `DeprecationWarning`. Dropping the argument removes the warnings from the merged suite.
- A1 (optional): `readsync/__init__.py` could export `MINIMAL_SAMPLE_DATA` beside `EyeLinkTracker`.
- D: `examples/webcam_session.py` could catch `SessionAborted` as `examples/run_session.py` does. Its docstring could say that PsychoPy 2026.2 needs Python 3.10 to 3.12. Its windowed presenter now opens on a Retina Mac.
- A2 (optional): `log_to_csv` could leave `tracker.local_edf` out unless `include_start_time` is set, because a data-file name that holds the session's date, as PsychoPy's do, puts that date in the CSV (section 10). Otherwise, the README should say to keep the date out of `receive_to`'s file name.
- E: the comment on the `present` extra in `pyproject.toml` (lines 34-35) could add "PsychoPy 2026.2 declares Python 3.10 to 3.12, so pip refuses this extra on later versions." Hardware 4's verifier also suggests an optional CI job on Python 3.12, under xvfb-run, with a new test that opens a real PsychoPy window. The existing presenter tests would pass there without touching PsychoPy, because they install the stand-in.

## For my files after the merge

- `trackers.py` imports `__version__` inside `_configure`, because on this branch `readsync/__init__.py` imports `.trackers` before it defines the version. Once impl/A1's `_version.py` is merged, `from ._version import __version__` can move to the top of the module.
- `examples/run_session.py` can pass `log=log` to A2's `interest_areas_to_csv` (interface 7), so that the exported boxes are checked against the session's layout and passages.

## Checks for the lab

- Calibration, the drift check and its repeat after Escape, recording and the eye check have run only against stand-ins and in pylink's dummy mode.
- Whether Data Viewer shows the `RECORDED BY` line in its Inspector and reads `TRIAL_RESULT -1` and the trial variables as intended.
- pylink's `receiveDataFile` docstring gives its signature as `opt = 2` but calls option 6 the default, under which `dest` names the local copy of the data file. readsync passes no `opt`, so a lab check should confirm that the data file arrives at `receive_to`, beside its interest-area sets.
- The Retina handling, on a Mac.
- Whether the Host PC returns an error for a setting it refuses, such as a sample rate that the tracker does not offer, and whether pylink then raises its own error or returns the result to `connect()` (section 5). pylink's dummy mode returns 0 for any command, so `connect()`'s refusal has run only against stand-ins.
- Key presses on a real keyboard (section 18): a tap shorter than a frame should advance a passage, answer a question and stop the session, and the release of the space bar that accepted the drift check should not end the next passage. The presenter's handling of releases has run only against models of PsychoPy's keyboard.

## Review of impl/C

The review's 30 confirmed findings are fixed in the commits after the one that stops a session with Escape. Wherever a verifier corrected the reviewer's fix, the verifier's version was applied.

- 0, 4 and 19 (keys released between two polls): 07882d1, section 18. The verifier's version, with a stand-in that keeps PsychoPy's list of presses.
- 5 (a key pressed before a screen): d0d19c6.
- 7, 13 and 18 (the example's quality report, Escape with another key in one poll, dropped frames before the first passage): d3b576c.
- 14 and 26 (the frame period with `checkTiming` off): ab5659b, section 15.
- 2 and 23 (a string of keys): e732d82, section 17. Refused with `TypeError`.
- 1 (a data file that holds only its configuration): 3f54225, sections 5 and 8. The verifier's version, which also fetches a recording made without a trial.
- 3, 16 and 20 (the local data file's name): bb6f8c7, section 10.
- 22 (`NullTracker.rate_hz`): ed7235f, section 11.
- 6, 8, 9, 10, 11, 12, 15 and 17 (tracker tests): a3cb9bd.
- 21 (the reason for refusing an earlier session's names): 925f010.
- 24 (what pylink documents about command results): c74978a, section 5. In 1bd2ca9, the error message gives the result without calling it a refusal.
- 25, 27, 28 and 29 (wording): e6df4f1.

The three refuted findings needed no change. The verifier of the one on refused settings showed that pylink raises some refusals itself, which section 5 now states.

## Findings rejected, deferred or left to others

- Docs-vs-code 1: its verifier's status 0 for a skipped drift check is not applied, because it would record a passed check that never ran. The skipped check reports no status, as hardware 1's verifier advises, and the log shows the calibration message after it. Its wording for `dummy` ("Calibration opens the setup screen, which Esc closes") and its test's setup display are superseded too: calibration is skipped, because pylink's setup screen can wait indefinitely in dummy mode.
- Docs-vs-code 5: its advice to refuse a window that is not full screen on a Retina Mac, with `size` in the display's pixels, is superseded by hardware 5's corrected fix, which measures the window in points, so that such a window opens.
- Text-stimuli 0: its verifier checks the names before pylink is imported. Hardware 0's verifier checks them after the import, so that a missing pylink is reported first and the existing test does not depend on the working directory. I followed hardware 0.
- Hardware 15: its verifier keeps `LEFT,RIGHT,GAZE,STATUS` as the default. The brief's usefulness 1 supersedes this: the default keeps pylink's fields, and the former set is `MINIMAL_SAMPLE_DATA`.
- Hardware 13: its verifier removes `rate_hz`. The parameter and the attribute are deprecated instead, because impl/A1's tests passed it and the attribute shipped in 0.1.0 (review finding 22). Both can be removed in a later release.
- Engineering 11: its evidence that the data file records neither the tracker model nor the Host software version is wrong for the data file. The Host PC writes both into the header of every EDF, in the `** VERSION:` and `** EYELINK ...` lines that ASC conversions show. The session log lacked them, and `host_version` now records the version string. The finding's `tracker_version` field is named `host_version`, as interface 6 asks, and its `_version.py` is A1's (interface 9).
- Hardware 10: the `recording_mode` attribute, the `recording` event, `getSampleRate` and `waitForBlockStart` are dropped under the revised interface 4. Its optional `sample_rate=None`, which would leave the Host PC's rate in place, is deferred, because no finding requires it and a refused rate now stops `connect()` with a clear error.
- Hardware 6: its optional `abort_trial()` is superseded by interface 2, under which `end_trial` receives the trial's status.
- Hardware 3: its optional note on `setCalibrationColors` is left out, because I did not check how the graphics class handles colours. The README, ARCHITECTURE.md and CHANGELOG parts are above, for the documentation pass.
- Hardware 4: the README, CHANGELOG and `pyproject.toml` parts are above, for the documentation pass and E.
- Engineering 10: the untested `recover_events` branch (storage.py:165) and the guard's `connect_ex` path (security.py:145-146) are A2's.
- Docs-vs-code 8: the `MarkerSink` docstring is A2's.
