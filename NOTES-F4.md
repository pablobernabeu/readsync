# Notes from F4: the analysis hand-off to pymovements

Branch `impl/F4`, created from `claude/writing-codebase-standards-d57l3n` at 4deaba8. New files: `examples/analyse_pymovements.py`, `tests/test_analysis_recipe.py`, `.github/workflows/analysis.yml` and this file. No existing file changes, and nothing under `src/readsync`.

Sections 1 to 3 give the facts that the shared documentation must state, as the branch now stands. Section 4 lists the changes from the judge's design. Section 5 copies the sentences that the judge required, with the changes that round one and the review make necessary, and lists the documented claims that have become false or incomplete (file and line on 4deaba8) and the CHANGELOG line. No change here breaks scripts, alters recorded data or alters reported figures.

## Commits and checks

- afcb783 Add a recipe that computes word-level reading measures with pymovements
- 24e35ad Test the pymovements recipe monthly against the latest release
- c99de02 Record the analysis hand-off for the documentation pass

The review's 19 findings, numbered [0] to [18], are fixed in these commits:

- 2e85ad6 Test the split boxes at a passage boundary and the middle of a space ([4], [5])
- 5de0f2b Measure only the fixations made while the passage is shown ([0], [3])
- 34633c5 Refuse fixations that the recording's samples cannot place ([1], [9])
- db862e4 Keep the complete trials of a recording cut off inside its last trial ([2])
- 2002b7a Refuse interest-area cells that readsync would not write ([11])
- 1a4fd14 State which fixation the landing position comes from ([10])
- 9feab9b Clarify the recipe's messages, docstring and comments ([13], [16], [17], [18])
- 6be8f14 Test the command line's --spaces option ([6])
- 6efe69d Test fixations of the two eyes at different times and a left-eye file ([7], [8])
- dfd4648 Give the right reason for the analysis workflow's import check ([12])
- The commit that updates this file ([10], [12], [13], [14], [15])

Every commit passes these checks, run from the worktree root:

- Shared venv: `ruff check .` and `mypy` pass. The full suite gives 542 passed and 1 skipped, the recipe's module, with the reason "could not import 'pymovements'". The one warning is pylink's own.
- My venv, under scratchpad/impl-F4/: Python 3.13.18, pymovements 0.28.0 and polars 2.2.0, with readsync installed from the worktree in editable mode with `[dev]`. The full suite gives 568 passed and 18 skipped, because pylsl, pylink and OpenCV are not installed there. The recipe's 44 tests pass, also with `-W error`.
- Both Python files parse as Python 3.10, the oldest version that CI runs.

Further checks on the last commit:

- Mutations: 39 deliberate mistakes in a copy of the recipe each make at least one test fail. They are:
  - in the eyes: the left eye's columns for the right eye, both eyes' fixations in one sequence, the right eye taken for every monocular file, no sort before the fixations are joined to the trials, no check of the eye against the eyes recorded and no check that each trial holds the chosen eye
  - in the boxes: `spaces` ignored, line ends ignored by "split", split boxes that reach across passages (two ways), the outer edges padded on the left or on the right, the split point moved to 30 % or 70 % of the space (three ways), a gap of 3 or 4 pixels at it (three ways) and the landing position taken from the widened box
  - in the command line: `--spaces` not passed on and "split" as its default
  - in the display period: no start, no end, the start tested on the fixation's offset, no cut at `passage_offset`, the duration not recomputed, a trial without `passage_onset` timed from its `TRIALID`, every trial ended at its `TRIAL_RESULT`, the display times kept from one trial to the next, the refusal widened to any trial without `passage_onset` and the refusal removed
  - in the other refusals and the warning: no check for fixations without samples, a recording cut off inside its last trial refused whole, the warning for it removed, the refusal of one cut off inside its only trial removed, the CSV's types inferred, its numbers cast strictly and its cell check removed
  - in the trials: trials keyed by passage
- New tests against the old recipe: with c99de02's recipe, 29 of the 44 tests fail. Of the tests that the review added, only those for [6] and [7] pass there, because c99de02 already had the behaviour they check. The mutations show that they fail without it.
- readsync's own messages: each of these changes, made in a copy of `src`, makes tests fail:
  - `TRIALID` renamed: 40 tests
  - `TRIAL_RESULT 0` written as `TRIAL_RESULT=0`: 39 tests
  - an aborted trial given the result 0: 1 test
  - "MARKER " put before every message that `EyeLinkMarkerSink` sends: 37 tests
- Real recordings: two real EyeLink files, used only as data, were given readsync's trial and passage messages in place of their own. A CSV of 128-pixel boxes on a 144-pixel grid stood in for the interest areas. The recipe's TFC and TFT then match values worked out from the EFIX lines alone:
  - pymovements' toy dataset, subject 1, session 1: an EyeLink Portable Duo recording the left eye at 1000 Hz, in 13 recordings, with CRLF line ends. In each trial, the first page shown and the last page cleared bound the display period. All 156 fixated words agree, from 363 fixations, and the 13 fixations in progress at `passage_onset`, one in each trial, are left out.
  - MNE-Python's binocular test file: one recording at 500 Hz, whose 17 trigger messages bound 16 trials. The right eye's 62 fixated words all agree. Of the left eye's 60, 58 agree. The other two differ by one fixation that `passage_offset` cuts. pymovements places it at the mean of its samples up to that message, 17 pixels lower than EFIX's average for the whole fixation, which puts it across the line edge at y = 512.
  - With its samples removed, the toy file is refused: "396 of the left eye's 396 fixations, the first at 2154764 ms, have no samples of that eye to place them". Neither file is refused otherwise.
- A trial merge of `impl/F4` into `claude/writing-codebase-standards-d57l3n` at 7a882bf, made in a scratch clone, has no conflicts. There, ruff and mypy pass and the recipe's 44 tests pass with `-W error`. The full suite gives 750 passed and 1 skipped in the shared venv and 768 passed and 26 skipped in mine. Since F2, `EyeLinkMarkerSink` follows each passage marker with a `TRIGGER` message, which the recipe does not read.
- The workflow: PyYAML parses it, both `uses:` pins match ci.yml's commit and release comment exactly, on 4deaba8 and at 7a882bf, every path in its filter exists and its check command prints `pymovements 0.28.0` in my venv. Its pytest command, run in the shared venv, which has no pymovements, skips the module and exits with status 5. actionlint was not run, because installing it was not permitted in this session.

## 1. The recipe

- `examples/analyse_pymovements.py` provides `reading_measures(asc, interest_areas, eye=None, spaces="none")` and a command line, `python examples/analyse_pymovements.py ASC CSV OUT [--eye left|right] [--spaces none|split]`. The command line reports a refusal as a usage error, with exit status 2.
- It needs pymovements 0.28 or later, the first release with `compute_reading_measures`. The wheel of 0.27.1, the release before, has none. The recipe was tested with pymovements 0.28.0 and polars 2.2.0 on Python 3.13. pymovements is not a dependency of readsync or of any of its extras.
- The result has one row per word of each trial, sorted by trial and word, with these columns:
  - `trial`, counted from 1 in the order recorded, as the interest-area sets are numbered. A passage read twice is two trials.
  - `passage`, from the trial's `TRIALID`.
  - `trial_result`: 0 for a completed trial and -1 for one that stopped early. The words that a stopped trial did not reach count as never fixated.
  - `word_index`, the CSV's `word`, counted from 0, and `word`, the CSV's `text`.
  - pymovements' 22 measures: FFD, SFD, FD, FPRT, FPFC, FRT, TFT, RRT, RPD_inc, RPD_exc, RBRT, Fix, skipped, FPF, RR, FPReg, TRC_out, TRC_in, SL_in, SL_out, LP and TFC.

### Trials and the display period

- The recipe reads `TRIALID`, `TRIAL_RESULT`, `passage_onset` and `passage_offset` with pymovements' `messages`. A trial runs from `TRIALID`, which names its passage, to `TRIAL_RESULT`. Trial messages that do not pair up are refused.
- A trial's fixations are those that start while its passage is shown, from its first `passage_onset` to its first `passage_offset`. Fixations that start at any other time are left out.
- readsync writes `passage_onset` and `passage_offset` into the data file only through `EyeLinkMarkerSink`, used alone or within `MultiMarkerSink`. A recording that holds no `passage_onset` is refused, with a message that names `EyeLinkMarkerSink`. On the main branch, 7a882bf also makes `ReadingSession` warn when an `EyeLinkTracker` runs without one.
- readsync starts recording straight after a drift check whose target is at the centre of the screen, about 200 ms before `passage_onset`. It stops recording about 100 ms after `passage_offset`. An EyeLink reports the gaze resting on the target as a fixation from a few milliseconds after `START`, and it closes the fixation in progress at `END`. In pymovements' toy dataset, recorded at 1000 Hz, the first fixation starts 7 ms after `START` in all 13 recordings, and in 12 of them, the last ends 2 ms before `END`.
- The fixation in progress when the passage appears began on the drift-check target, and the recipe leaves it out. Shortened to start at `passage_onset`, it would still be the trial's first fixation. Whenever the target lies on a word, it would then take the first pass from every word before the target. With the screen and layout of `examples/run_session.py`, the target lies on a word in each of the six passages of the bundled set `naturalistic_en.json`.
- The fixation in progress when the passage is cleared ends at `passage_offset`. Its duration runs from its onset to that message, and pymovements places it at the mean of its samples up to then.
- A trial that stopped early has no `passage_offset`, and the data file does not record when it stopped. Its fixations therefore count until its `TRIAL_RESULT`, which follows `END`, so the fixation in progress at the stop runs on until recording stops, about 100 ms later.
- A trial that stopped before its passage appeared has no `passage_onset` and contributes no fixations, so its words count as never fixated. pymovements then warns that the trial has no matching fixations.
- A recording cut off inside its last trial, by a crash or a lost link, has no `TRIAL_RESULT` for that trial. That trial is left out with a `UserWarning` that names its passage and the time it opened, and the trials before it are kept. A recording with no complete trial is refused. readsync closes every trial it opens, even when the session stops early, so only a crash or a lost link leaves one open.

### Fixations and the eye

- The fixations are the tracker's own, from its EFIX lines. pymovements places each at the mean of its samples. EFIX's own average position is not used, because pymovements 0.28 discards it.
- The ASC must therefore hold the samples, which edf2asc keeps by default. A recording is refused if any fixation has no samples of the chosen eye to place it, and the message gives the number of such fixations and the first one's onset. This covers a file converted with edf2asc's `-e` option, which keeps only the events and messages, and a session in which the eyes recorded changed partway through. pymovements would otherwise count such fixations as never made, and the command line would write all-zero measures with exit status 0.
- A binocular recording needs `eye`. For a monocular recording, `eye` may be left out. If given, it must name the recorded eye. The chosen eye's fixations are placed with that eye's samples, which for the right eye of a binocular file are components 2 and 3 of pymovements' `pixel` column.
- A trial that holds fixations of the other eye but none of the chosen eye is refused, because the chosen eye's measures would count all its words as never fixated.

### Boxes and measures

- `spaces="none"`, the default, uses readsync's boxes, with which the session assigned gaze online. A fixation on a space, beyond either end of a line or above or below the lines of text belongs to no word, and pymovements leaves it out of the reading sequence.
- `spaces="split"` widens consecutive boxes on a line to meet in the middle of the space between them, as Eyekit's `autopad` divides a space between two words. The middle itself belongs to the right-hand word. Unlike `autopad`, "split" leaves the outer edges of each line where they are. `autopad` also widens the first word of a line to the left and the last word to the right by half a space.
- The landing position `LP` is the letter, counted from 1, under the word's first fixation in any pass. It comes from the word's own box, whose letters are each (x2 − x1) / len(text) pixels wide. As pymovements gives it, `LP` is 0 for a word never fixated. Under `spaces="split"`, it is null, an empty cell in the CSV, when the word's first fixation fell on a space.
- Durations are offset minus onset, one sample shorter than EFIX's duration (1 ms at 1000 Hz), except for a fixation cut at `passage_offset`.
- FFD and FPRT are 0, not missing, for a word first fixated after a word to its right, but its `LP` is that of its first fixation. `skipped` marks a word never fixated, so first-pass skipping is `FPF == 0`, and means of first-pass durations and landing positions need `FPF == 1`.
- The CSV is read as text, so passage ids such as `01` keep their spelling. The repeated rows of a passage shown twice are merged. A CSV is refused if it lacks readsync's columns or a trial's passage, or if it gives a word two different boxes. So is a CSV with an empty cell in a column that the recipe reads, or with a cell that is not a whole number where readsync writes one.
- Speed: pymovements finds each fixation's position in a Python loop over the fixations, each filtering all the samples, so the time grows with the number of fixations times the number of samples. On synthetic files, 225,000 samples and 1,000 fixations took 0.8 s on top of 1.3 s of parsing, and 900,000 samples and 4,000 fixations took 9.2 s on top of 5.5 s. These times were measured before the review, whose changes add no work that grows with the samples.

## 2. The test

- `tests/test_analysis_recipe.py` skips its whole module unless pymovements 0.28 or later is installed. CI's test and package jobs do not install pymovements, so it skips in both, including the sdist's copy run against the wheel.
- It runs a whole `ReadingSession` three times, recording the right eye, the left eye and both eyes, with `EyeLinkTracker`, `EyeLinkMarkerSink` and `HeadlessPresenter`. A stand-in for pylink plays the Host PC: it writes the data file as edf2asc converts it and plays planned eye movements while recording. readsync's backend runs unchanged, so every message that readsync sends is in the file, in the merged order, and the stand-in adds the Host PC's own, such as `!CAL`, `DRIFTCORRECT`, `RECCFG` and `!MODE RECORD`.
- As a real EyeLink does, the stand-in reports the gaze resting on the drift-check target as a fixation from 7 ms after `START`, and it closes the fixation in progress when recording stops, with an EFIX that ends 2 ms before `END`. The target, at the centre of the screen, lies on "nurse" in the first passage's second line.
- The session has three trials. The first is completed and asks a question after the passage. The second shows its question before the passage. Both passage ids, 01 and 00, read as numbers. The second passage's id sorts first, so in the recipe's sorted table its single line ends just before the first passage's first line, which has the same line number. The third trial shows the first passage again and stops part of the way through, so it closes with `TRIAL_RESULT -1`. The CSV comes from `interest_areas_to_csv` given the session's log.
- The plan includes a refixation, fixations on the left and right halves of a space, one 1 pixel left of the middle of a space and one on the middle, fixations 4 pixels beyond the end and before the start of a line, a blink, return sweeps, regressions, words never fixated and a word first fixated after a word to its right.
- For every word of every trial, FFD, FPRT, FPFC, RPD_inc, TFT, TFC, skipped, FPF and LP are compared with values worked out from the plan in plain Python, without pymovements. Under `spaces="none"`, the worked values place each fixation with readsync's own `locate`. The comparison covers the right-eye recording with and without `eye="right"`, the left-eye recording and each eye of the binocular recording, under both `spaces` settings.
- Further tests check:
  - the trial labels, the stopped trial's words and the fixation in progress when it stopped
  - the duration and first-pass conventions
  - a fixation on a space under each setting, also through the command line's `--spaces`
  - under "split", the middle of a space and the ends of a line
  - the two eyes, also when they start and end each fixation a few milliseconds apart
  - the fixation on the drift-check target, a passage cleared during a fixation and a trial stopped before its passage appeared
  - a recording cut off inside its last trial
  - 17 refusals, the command line's output and its usage error

## 3. The workflow

- `.github/workflows/analysis.yml`, named "Analysis recipe", runs at 06:17 UTC on the third day of each month, on `workflow_dispatch` and on pull requests that change the recipe, its test, the workflow itself or `src/readsync/dataviewer.py`, `export.py`, `markers.py`, `session.py`, `text.py` or `trackers.py`.
- Its one job runs on ubuntu-latest with Python 3.13 and a 15-minute timeout. It installs `-e ".[dev]"` and the latest `pymovements>=0.28`, checks that `compute_reading_measures` imports, prints pymovements' version and runs `pytest -p no:cacheprovider -rs tests/test_analysis_recipe.py`. If pymovements cannot be imported, the test module skips and pytest exits with status 5 because it collected no tests, so the job fails. The import check fails first, with the import error itself, and puts the version tested in the log.
- It has top-level `permissions: contents: read`, checkout keeps no credentials and both actions are pinned to the commits that ci.yml pins.
- It must not be made a required check, because a new pymovements release can fail it without any change to readsync. Eyekit is not installed, because it needs the native cairo library.

## 4. Changes from the judge's design

Nothing in the brief was rejected. Its keying on `TRIALID` and `TRIAL_RESULT` still labels the trials, and since the review, the passage markers bound the fixations that are measured. These parts of the prototype were changed:

- Trials are keyed on pairs of `TRIALID` and `TRIAL_RESULT` messages, read with `messages`, and each fixation is joined to the trial in which it starts. The prototype labelled samples with `patterns` and grouped by passage, so a passage shown twice became one sequence, and it could not report the `TRIAL_RESULT` code that round one now sets to -1 for a trial that stopped early.
- Only the fixations that start while the passage is shown are measured, and the one in progress when it is cleared ends there (review findings [0] and [3]). The prototype measured every fixation between `TRIALID` and `TRIAL_RESULT`. The judge's synthetic files had no fixation at `START` or `END`, but a real EyeLink reports the gaze on the drift-check target as a fixation from just after `START` and closes the fixation in progress at `END`. In the prototype's measures, the first of these took the first pass from every word before the target whenever the target lay on a word. The second added up to 100 ms to the last word read.
- The result gains `trial`, `passage` and `trial_result`, so an analysis can keep or drop the trials that stopped early.
- The `spaces` option is new, as POSTMERGE.md asks. Following the brief, "split" moves only the edges between consecutive words of a line, which differs from Eyekit's `autopad` at the ends of each line (section 1).
- The landing position comes from the word's own box, and a fixation on no letter has none. The prototype computed a letter for every fixation on a word. Under "split", that would give a fixation on the space before a word the letter -1 and so an `LP` of 0, the value that pymovements gives a word never fixated. Such a fixation now leaves `LP` null.
- The CSV is read as text. The prototype let polars infer the types, which turns ids such as `01` and `02` into numbers that no longer match `TRIALID`.
- `eye` is checked against the eyes recorded, also in a monocular file, and the command line takes `--eye` and `--spaces` options. The prototype took the eye as a fourth positional argument.
- The prototype's only refusal was a binocular file without an eye. The recipe also refuses trial messages that do not pair up, a recording without `passage_onset`, fixations without samples, a trial without fixations of the chosen eye and a CSV that does not fit (section 1). It leaves out a last trial that a crash cut off, with a warning.
- The test runs a whole session through readsync's EyeLink backend. The prototype called the message functions in an order written into the test, so a change to the session's order would not have changed the file it tested. The test now also covers prompts before the drift check, answers after `END`, the round-one trial variables, an aborted trial and the fixations at the start and end of each recording.
- The workflow keeps the judge's schedule, runner and Python version. Its path filter adds `trackers.py`, which chooses the `TRIAL_RESULT` code, `text.py`, which lays out the boxes, and the workflow itself. It drops setup-python's pip cache, which ci.yml does not use.

## 5. Documentation to apply

### ARCHITECTURE.md, Analysis section, after line 66

The judge's two paragraphs, copied from judge-analysis/proposed/ARCHITECTURE-analysis-addition.md:

> In the data file, each trial opens with `TRIALID <passage>` and `!V IAREA FILE <set>`, sent before the drift check and so before `START`, together with any questions shown before the passage. The passage's markers fall inside the recording. The answer markers, then `!V TRIAL_VAR passage <passage>`, `!V TRIAL_VAR condition <condition>` (when the item has one) and `TRIAL_RESULT 0`, follow `END`. A tool that gives a message's value to the samples after it, such as pymovements' `from_asc` with `patterns`, must take the passage from `TRIALID` and end the trial at `TRIAL_RESULT`. A tool that reads variables after `END`, as Eyekit's `import_asc` does by default, must take it from `TRIAL_VAR passage`, or read `TRIALID` with `placement_of_variables="before_start"`. Taken the other way round, every trial gets a neighbouring passage's label: Eyekit's default gives each trial the next `TRIALID`, and a pymovements pattern on `TRIAL_VAR` gives each trial the previous passage. A binocular data file holds both eyes' fixations, so an analysis has to choose one eye, or convert only one eye to ASC.

> In the interest-area CSV, `word` is the word's index in the passage, counted from 0 (the Data Viewer id minus one), and `text` is the word as displayed. Boxes are in screen pixels and contain their left and top edges but not their right and bottom ones, as the session tests them, so consecutive lines meet without overlapping. A tool whose boxes contain all four edges, such as Eyekit, needs the right and bottom edges moved in by one pixel. No box covers the space between two words or extends above or below the text, so a fixation there belongs to no word unless the analysis widens the boxes, as Eyekit's `autopad` does by half a space on each side. Each letter is (x2 − x1) / len(text) pixels wide, so the letter under a fixation, and with it the landing position, follows from the word's box. [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures from the tracker's own fixations with pymovements (Krakowczyk et al., 2023) and states the conventions it inherits.

These changes are needed:

- The third sentence of the first paragraph is incomplete after round one. `end_trial` now sends `!V TRIAL_VAR` messages for the passage, the item's `condition`, `pair` and `target_ia` where it has them, and the trial's `status`. `TRIAL_RESULT` is -1 for a trial that stopped early (NOTES-C.md).
- The first paragraph should say when recording starts and stops, so that a reader knows where the fixations at the edges of the display period come from.
- The claim that "every trial gets a neighbouring passage's label" is false for one trial with each tool. Eyekit's default leaves the last trial without a label, and a pattern on `TRIAL_VAR` leaves the first without one (review finding [14] and the checks below).
- In the second paragraph, "extends above or below the text" can be read as above or below the letters, where every box does reach, since each box spans its line's full height. The sentence also credits `autopad` with covering the areas above and below the text, which it does not cover (review finding [15]).
- The second paragraph should name the CSV's repeated rows.
- A third paragraph should say that the recipe needs the passage markers and how it treats the fixations at the edges of the display period, and it should name the `spaces` option.

The paragraphs to apply:

> In the data file, each trial opens with `TRIALID <passage>` and `!V IAREA FILE <set>`, sent before the drift check and so before `START`, together with any questions shown before the passage. Recording starts straight after the drift check, about 200 ms before `passage_onset`, and stops about 100 ms after `passage_offset`, so the passage's markers fall inside the recording. The eyes are then still on the drift-check target, at the centre of the screen, so a recording usually opens with a fixation there. After `END` come the answer markers and then the trial variables, each as `!V TRIAL_VAR <name> <value>`: `passage`, then `condition`, `pair` and `target_ia` where the item has them, then `status`. `TRIAL_RESULT` closes the trial, with 0 when it was completed and -1 when it stopped early. A trial that stopped early lacks what had not yet happened, such as `passage_offset` and the answers, but its variables and `TRIAL_RESULT` are still sent, after `END` if recording had started. A tool that gives a message's value to the samples after it, such as pymovements' `from_asc` with `patterns`, must take the passage from `TRIALID` and end the trial at `TRIAL_RESULT`. A tool that reads variables after `END`, as Eyekit's `import_asc` does by default, must take it from `TRIAL_VAR passage`, or read `TRIALID` with `placement_of_variables="before_start"`. Taken the other way round, each trial gets a neighbouring trial's passage or none: Eyekit's default gives each trial but the last the next trial's `TRIALID`, and a pymovements pattern on `TRIAL_VAR` gives each trial but the first the previous trial's passage. A binocular data file holds both eyes' fixations, so an analysis has to choose one eye, or convert only one eye to ASC.

> In the interest-area CSV, `word` is the word's index in the passage, counted from 0 (the Data Viewer id minus one), and `text` is the word as displayed. A passage shown in two trials has its rows twice. Boxes are in screen pixels and contain their left and top edges but not their right and bottom ones, as the session tests them, so consecutive lines meet without overlapping. A tool whose boxes contain all four edges, such as Eyekit, needs the right and bottom edges moved in by one pixel. No box covers the space between two words, the area beyond either end of a line or the area above the first line or below the last, so a fixation in any of them belongs to no word. Eyekit's `autopad` widens each box by half a space on each side, so that a fixation on a space, or within half a space of either end of a line, counts for a word. Each letter is (x2 − x1) / len(text) pixels wide, so the letter under a fixation, and with it the landing position, follows from the word's box.

> [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures from the tracker's own fixations with pymovements (Krakowczyk et al., 2023) and states the conventions it inherits. It takes each trial from `TRIALID` to `TRIAL_RESULT` and measures the fixations that start while the passage is shown, from `passage_onset` to `passage_offset`. readsync writes these markers into the data file only through `EyeLinkMarkerSink`, and the recipe refuses a recording that has no `passage_onset`. The fixation in progress when the passage appears began on the drift-check target, and the recipe leaves it out. Whenever the target lies on a word, that fixation would otherwise take the first pass from every word before the target. The fixation in progress when the passage is cleared ends at `passage_offset`. A trial that stopped early has no `passage_offset`, and the data file does not record when it stopped, so the fixation in progress at the stop runs on until recording stops, about 100 ms later. With `spaces="split"`, the recipe widens the boxes so that consecutive words on a line meet in the middle of the space between them.

Checked for these paragraphs with Eyekit 0.7.1 (from the judge's environment) and pymovements 0.28.0. The first three checks use the test's data file, which follows the merged order:

- Eyekit's `import_asc(variables=["TRIALID"])` labels the trials of passages 01, 00 and 01 as 00, 01 and none. With `placement_of_variables="before_start"`, or with `variables=["!V TRIAL_VAR passage"]`, the labels are right.
- Eyekit raises `ValueError: A fixation that starts at t=46811 occurs after a fixation that ends at t=47012` on the binocular file.
- A pymovements pattern on `!V TRIAL_VAR passage` gives the fixations of the three trials the labels none, 01 and 00. A pattern on `TRIALID`, cleared at `TRIAL_RESULT`, labels them right.
- Eyekit 0.7.1's `autopad` pads each box vertically only to the line's height (eyekit/text.py, lines 582 to 584 and 939 to 958), which readsync's boxes already span. Sideways, it pads by half a space beside a space or the end of a line.
- With the screen and layout of `examples/run_session.py`, readsync's `locate` puts the centre of the screen on a word in each of the six passages of the bundled set `naturalistic_en.json`: walked, the, making, slowly, smoke and give.
- Not checked again here: that Eyekit's boxes contain all four edges, which the judge checked on Eyekit 0.5.3 to 0.7.1.

### ARCHITECTURE.md, References, between lines 82 and 84

> Krakowczyk, D. G., Reich, D. R., Chwastek, J., Jakobi, D. N., Prasse, P., Süss, A., Turuta, O., Kasprowski, P., & Jäger, L. A. (2023). pymovements: A Python package for eye movement data processing. In *2023 Symposium on Eye Tracking Research and Applications* (pp. 1–2). Association for Computing Machinery. https://doi.org/10.1145/3588015.3590134

The metadata as Crossref gives it. https://api.crossref.org/works/10.1145/3588015.3590134 answered 200 on 2026-12-03, and https://doi.org/10.1145/3588015.3590134 redirected to https://dl.acm.org/doi/10.1145/3588015.3590134.

- Authors, in order: Daniel G. Krakowczyk, David R. Reich, Jakob Chwastek, Deborah N. Jakobi, Paul Prasse, Assunta Süss, Oleksii Turuta, Paweł Kasprowski and Lena A. Jäger.
- Title: "pymovements: A Python Package for Eye Movement Data Processing".
- Type: proceedings article in "2023 Symposium on Eye Tracking Research and Applications" (ETRA '23, Tubingen, Germany).
- Publisher: ACM, New York, NY, USA. Published on 2023-05-30.
- Pages: 1-2. The record has no ISBN and no article number.
- DOI: 10.1145/3588015.3590134.

To settle before the reference goes in:

- pymovements' own README (0.28.0) cites the paper as "pymovements: A Python Package for Processing Eye Movement Data", in "Proceedings of the 2023 Symposium on Eye Tracking Research and Applications", with ISBN 9798400701504, `articleno = {53}` and 2 pages. Its title differs from Crossref's, and Crossref gives no article number. The ACM page answered 403, so neither could be confirmed there. The reference above follows Crossref.
- pymovements also asks to be cited as software, from Zenodo (concept DOI 10.5281/zenodo.17397139), in the version used. Whether readsync's documentation cites the software as well is for the documentation pass.

### README.md:13

Replace the last sentence, "Fixation-level analysis is left to tools that read the EyeLink data file, such as Data Viewer or, after conversion to ASC, [Eyekit](https://github.com/jwcarr/eyekit).", with the judge's text, which is still correct after round one and the review:

> Fixation-level analysis is left to tools that read the EyeLink data file, such as Data Viewer or, after conversion to ASC, [pymovements](https://github.com/pymovements/pymovements) and [Eyekit](https://github.com/jwcarr/eyekit). [ARCHITECTURE.md](ARCHITECTURE.md#analysis) sets out where the trial messages fall in the data file and how the word boxes are bounded, which each tool has to be told, and [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures with pymovements.

### CONTRIBUTING.md:15

After the sentences on pylink's dummy mode, add: "The tests of `examples/analyse_pymovements.py` run only when pymovements 0.28 or later is installed. A separate workflow, `analysis.yml`, installs its latest release and runs them once a month and on pull requests that touch the recipe or the modules that write its input."

### Claims that have become false or incomplete

- ARCHITECTURE.md:66, second sentence: "The EyeLink data file holds the full-rate gaze, the markers as messages and one trial per passage." It holds the markers only when an `EyeLinkMarkerSink` is among the session's marker sinks, and the recipe refuses a recording without them. POSTMERGE.md's Merged section already asks the documentation pass to say that the EyeLink set-up needs the sink (7a882bf).
- ARCHITECTURE.md:66, sixth sentence: "After conversion to ASC, the data file can be read by Python and R tools such as [Eyekit](https://github.com/jwcarr/eyekit)." Read with Eyekit's defaults, each trial but the last gets the next trial's passage, and the last gets none. Keep the sentence only with the new paragraphs after it.
- ARCHITECTURE.md:66, seventh sentence: "The interest-area CSV gives each word's box and annotated regions, so fixations detected by any tool can be assigned to the boxes the session used." This holds only for a tool told that the boxes are half-open and that spaces belong to no word, which the second new paragraph says.
- README.md:13, last sentence: it names neither pymovements nor the recipe (replacement above).
- No other document describes the hand-off. SECURITY.md, CITATION.cff and web-demo/README.md need no change.

### CHANGELOG line (new features)

"`examples/analyse_pymovements.py` computes word-level reading measures with pymovements from the interest-area CSV and an EyeLink data file converted to ASC, which must hold the passage markers that `EyeLinkMarkerSink` writes. A separate workflow tests the recipe against the latest pymovements release once a month."

It belongs in the paragraph that begins "New features include" (CHANGELOG.md:7). It breaks no scripts and alters no recorded data.

## 6. Known limits

- The recipe has not been run on a data file that readsync recorded and edf2asc converted. Two real EyeLink files were checked only after their own display messages were renamed to readsync's (see Commits and checks). The test's file follows edf2asc's layout: the header, calibration, `RECCFG`, `START`, `PRESCALER`, `PUPIL`, `EVENTS` and `SAMPLES` lines, `!MODE RECORD`, samples, events and `END`. A real conversion should be checked in the lab, together with the Data Viewer checks that the README already lists.
- A trial that stopped early keeps the fixations of about 100 ms after the stop, because the data file does not record when it stopped. The fixation in progress at the stop runs on until recording stops, and a fixation that starts in that time counts too.
- A fixation cut at `passage_offset` is placed at the mean of its samples up to that message, which can differ from EFIX's average over the whole fixation. In MNE-Python's test file, one such fixation lies 17 pixels below EFIX's average, on the other side of a line edge.
- pymovements warns "aois dict contains trial keys without any matching fixations" for a trial without fixations, such as one stopped before its passage appeared. That trial's words are kept, with `skipped` 1 and every other measure 0.
- These pymovements 0.28 behaviours could be reported upstream, which has not been done from here:
  - `location` reads components 0 and 1 of the position column, which in a binocular file are the left eye's.
  - `compute_event_properties` joins its results to the events on name, onset and offset without `eye`, so two eyes' fixations with the same times are each doubled.
  - The ASC parser reads EFIX's average positions and then discards them.
  - A fixation without a position, as in a file without samples, counts as never made, without a warning.
  - `map_to_aois` matches an event whose trial value is null against every trial's areas.
- The recipe relies on pymovements' sample layout, `[xl, yl, xr, yr]` in a binocular file, and on replacing `gaze.samples` and `gaze.events.frame`. A later release may change either, which the monthly workflow should catch.
- Eyekit is not tested in CI.
