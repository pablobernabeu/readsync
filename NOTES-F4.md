# Notes from F4: the analysis hand-off to pymovements

Branch `impl/F4`, created from `claude/writing-codebase-standards-d57l3n` at 4deaba8. New files: `examples/analyse_pymovements.py`, `tests/test_analysis_recipe.py`, `.github/workflows/analysis.yml` and this file. No existing file changes, and nothing under `src/readsync`.

Sections 1 to 3 give the facts that the shared documentation must now state for each commit. Section 5 copies the sentences that the judge required, with the changes that round one makes necessary, and lists the documented claims that have become false or incomplete (file and line on 4deaba8) and the CHANGELOG line. No change here breaks scripts, alters recorded data or alters reported figures.

## Commits and checks

- afcb783 Add a recipe that computes word-level reading measures with pymovements
- 24e35ad Test the pymovements recipe monthly against the latest release
- The commit that adds this file.

Checks, run from the worktree root:

- Shared venv: `ruff check .` and `mypy` pass. The full suite gives 542 passed and 1 skipped, the recipe's module, with the reason "could not import 'pymovements'". The one warning is pylink's own.
- My venv, under scratchpad/impl-F4/: Python 3.13.18, pymovements 0.28.0 and polars 2.2.0, with readsync installed from the worktree in editable mode with `[dev]`. The full suite gives 554 passed and 18 skipped, because pylsl, pylink and OpenCV are not installed there. The recipe's 30 tests pass, also with `-W error`.
- Mutation checks: eleven deliberate mistakes in a copy of the recipe each failed at least one test. They were the left eye's columns for the right eye, both eyes' fixations in one sequence, types inferred from the CSV, the landing position taken from the widened box, the outer edges padded on the left, the outer edges padded on the right, the end of each trial ignored, line ends ignored by `spaces="split"`, `spaces` ignored altogether, trials keyed by passage and the eye check removed. Changing readsync's `TRIALID` or `TRIAL_RESULT` message, or the result code of an aborted trial, also makes the tests fail.
- The workflow: PyYAML parses it, both `uses:` pins match ci.yml's commit and release comment exactly, every path in its filter exists and its check command prints `pymovements 0.28.0` in my venv. actionlint was not run, because installing it was not permitted in this session.

## 1. The recipe (afcb783)

- `examples/analyse_pymovements.py` provides `reading_measures(asc, interest_areas, eye=None, spaces="none")` and a command line, `python examples/analyse_pymovements.py ASC CSV OUT [--eye left|right] [--spaces none|split]`. The command line reports a refusal as a usage error, with exit status 2.
- It needs pymovements 0.28 or later, the first release with `compute_reading_measures`. The wheel of 0.27.1, the release before, has none. The recipe was tested with pymovements 0.28.0 and polars 2.2.0 on Python 3.13. pymovements is not a dependency of readsync or of any of its extras.
- The result has one row per word of each trial, sorted by trial and word, with these columns:
  - `trial`, counted from 1 in the order recorded, as the interest-area sets are numbered. A passage read twice is two trials.
  - `passage`, from the trial's `TRIALID`.
  - `trial_result`: 0 for a completed trial and -1 for one that stopped early. The words that a stopped trial did not reach count as never fixated.
  - `word_index`, the CSV's `word`, counted from 0, and `word`, the CSV's `text`.
  - pymovements' 22 measures: FFD, SFD, FD, FPRT, FPFC, FRT, TFT, RRT, RPD_inc, RPD_exc, RBRT, Fix, skipped, FPF, RR, FPReg, TRC_out, TRC_in, SL_in, SL_out, LP and TFC.
- A trial runs from `TRIALID` to `TRIAL_RESULT`, which the recipe reads with pymovements' `messages`. A fixation belongs to the trial in which it starts, and a fixation outside every trial is left out. `ValueError` is raised when the trial messages do not pair up or when there are none.
- The fixations are the tracker's own, from its EFIX lines. pymovements places each at the mean of its samples. EFIX's own average position is not used, because pymovements 0.28 discards it.
- A binocular recording needs `eye`. For a monocular recording, `eye` may be left out, and if given it must name the recorded eye. The chosen eye's fixations are placed with that eye's samples, which for the right eye of a binocular file are components 2 and 3 of pymovements' `pixel` column.
- `spaces="none"`, the default, uses readsync's boxes, with which the session assigned gaze online. A fixation on a space, beyond either end of a line or above or below the lines of text belongs to no word, and pymovements leaves it out of the reading sequence.
- `spaces="split"` widens consecutive boxes on a line to meet in the middle of the space between them, as Eyekit's `autopad` divides a space between two words. Unlike `autopad`, it leaves the outer edges of each line where they are. `autopad` also widens the first word of a line to the left and the last word to the right by half a space.
- The landing position `LP` counts letters from 1 and comes from the word's own box, whose letters are each (x2 − x1) / len(text) pixels wide. As pymovements gives it, `LP` is 0 for a word never fixated. Under `spaces="split"`, it is empty when the word's first fixation fell on a space.
- Durations are offset minus onset, one sample shorter than EFIX's duration (1 ms at 1000 Hz).
- FFD and FPRT are 0, not missing, for a word first fixated after a word to its right. `skipped` marks a word never fixated, so first-pass skipping is `FPF == 0`, and means of first-pass durations need `FPF == 1`.
- The CSV is read as text, so passage ids such as `01` keep their spelling. The repeated rows of a passage shown twice are merged. A CSV that gives a word two different boxes, lacks readsync's columns or lacks a trial's passage is refused.
- Speed: pymovements finds each fixation's position in a Python loop over the fixations, each filtering all the samples, so the time grows with the number of fixations times the number of samples. On synthetic files, 225,000 samples and 1,000 fixations took 0.8 s on top of 1.3 s of parsing, and 900,000 samples and 4,000 fixations took 9.2 s on top of 5.5 s.

## 2. The test (afcb783)

- `tests/test_analysis_recipe.py` skips its whole module unless pymovements 0.28 or later is installed. CI's test and package jobs do not install pymovements, so it skips in both, including the sdist's copy run against the wheel.
- It runs a whole `ReadingSession` twice, once recording the right eye and once both eyes, with `EyeLinkTracker`, `EyeLinkMarkerSink` and `HeadlessPresenter`. A stand-in for pylink plays the Host PC: it writes the data file as edf2asc converts it and plays planned eye movements while recording. readsync's backend runs unchanged, so every message in the file comes from readsync's code, in the merged order.
- The session has three trials. The first is completed and asks a question after the passage. The second shows its question before the passage and has a passage id that reads as a number. The third shows the first passage again and stops part of the way through, so it closes with `TRIAL_RESULT -1`. The CSV comes from `interest_areas_to_csv` given the session's log.
- The plan includes a refixation, fixations on the left and right halves of a space, fixations 4 pixels beyond the end and before the start of a line, a blink, return sweeps, regressions, words never fixated and a word first fixated after a word to its right.
- For every word of every trial, FFD, FPRT, FPFC, RPD_inc, TFT, TFC, skipped, FPF and LP are compared with values worked out from the plan in plain Python. Under `spaces="none"`, the worked values place each fixation with readsync's own `locate`. The comparison covers the monocular recording with and without `eye="right"` and each eye of the binocular recording, under both `spaces` settings.
- Further tests pin the trial labels, the stopped trial, the duration and first-pass conventions, a fixation on a space under each setting, the two eyes, fixations outside every trial, twelve refusals and the command line.

## 3. The workflow (24e35ad)

- `.github/workflows/analysis.yml`, named "Analysis recipe", runs at 06:17 UTC on the third day of each month, on `workflow_dispatch` and on pull requests that change the recipe, its test, the workflow itself or `src/readsync/dataviewer.py`, `export.py`, `markers.py`, `session.py`, `text.py` or `trackers.py`.
- Its one job runs on ubuntu-latest with Python 3.13 and a 15-minute timeout. It installs `-e ".[dev]"` and the latest `pymovements>=0.28`, checks that `compute_reading_measures` imports, prints pymovements' version and runs `pytest -rs tests/test_analysis_recipe.py`. Without the import check, a failed installation would pass, because the test would skip.
- It has top-level `permissions: contents: read`, checkout keeps no credentials and both actions are pinned to the commits that ci.yml pins.
- It must not be made a required check, because a new pymovements release can fail it without any change to readsync. Eyekit is not installed, because it needs the native cairo library.

## 4. Changes from the judge's design

Nothing in the brief was rejected. These parts of the prototype were changed:

- Trials are keyed on pairs of `TRIALID` and `TRIAL_RESULT` messages, read with `messages`, and each fixation is joined to the trial in which it starts. The prototype labelled samples with `patterns` and grouped by passage, so a passage shown twice became one sequence, and it could not report the `TRIAL_RESULT` code that round one now sets to -1 for a trial that stopped early.
- The result gains `trial`, `passage` and `trial_result`, so an analysis can keep or drop the trials that stopped early.
- The `spaces` option is new, as POSTMERGE.md asks. Following the brief, "split" moves only the edges between consecutive words of a line, which differs from Eyekit's `autopad` at the ends of each line (section 1).
- The landing position comes from the word's own box, and a fixation on no letter has none. The prototype computed a letter for every fixation on a word. Under "split", that would give a fixation on the space before a word the letter -1 and so an `LP` of 0, the value that pymovements gives a word never fixated. Such a fixation now leaves `LP` empty.
- The CSV is read as text. The prototype let polars infer the types, which turns ids such as `01` and `02` into numbers that no longer match `TRIALID`.
- `eye` is checked against the eyes recorded, also in a monocular file, and the command line takes `--eye` and `--spaces` options. The prototype took the eye as a fourth positional argument.
- The test runs a whole session through readsync's EyeLink backend. The prototype called the message functions in an order written into the test, so a change to the session's order would not have changed the file it tested. The test now also covers prompts before the drift check, answers after `END`, the round-one trial variables and an aborted trial.
- The workflow keeps the judge's schedule, runner and Python version. Its path filter adds `trackers.py`, which chooses the `TRIAL_RESULT` code, `text.py`, which lays out the boxes, and the workflow itself. It drops setup-python's pip cache, which ci.yml does not use.

## 5. Documentation to apply

### ARCHITECTURE.md, Analysis section, after line 66

The judge's two paragraphs, copied from judge-analysis/proposed/ARCHITECTURE-analysis-addition.md:

> In the data file, each trial opens with `TRIALID <passage>` and `!V IAREA FILE <set>`, sent before the drift check and so before `START`, together with any questions shown before the passage. The passage's markers fall inside the recording. The answer markers, then `!V TRIAL_VAR passage <passage>`, `!V TRIAL_VAR condition <condition>` (when the item has one) and `TRIAL_RESULT 0`, follow `END`. A tool that gives a message's value to the samples after it, such as pymovements' `from_asc` with `patterns`, must take the passage from `TRIALID` and end the trial at `TRIAL_RESULT`. A tool that reads variables after `END`, as Eyekit's `import_asc` does by default, must take it from `TRIAL_VAR passage`, or read `TRIALID` with `placement_of_variables="before_start"`. Taken the other way round, every trial gets a neighbouring passage's label: Eyekit's default gives each trial the next `TRIALID`, and a pymovements pattern on `TRIAL_VAR` gives each trial the previous passage. A binocular data file holds both eyes' fixations, so an analysis has to choose one eye, or convert only one eye to ASC.

> In the interest-area CSV, `word` is the word's index in the passage, counted from 0 (the Data Viewer id minus one), and `text` is the word as displayed. Boxes are in screen pixels and contain their left and top edges but not their right and bottom ones, as the session tests them, so consecutive lines meet without overlapping. A tool whose boxes contain all four edges, such as Eyekit, needs the right and bottom edges moved in by one pixel. No box covers the space between two words or extends above or below the text, so a fixation there belongs to no word unless the analysis widens the boxes, as Eyekit's `autopad` does by half a space on each side. Each letter is (x2 − x1) / len(text) pixels wide, so the letter under a fixation, and with it the landing position, follows from the word's box. [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures from the tracker's own fixations with pymovements (Krakowczyk et al., 2023) and states the conventions it inherits.

Three changes are needed:

- The third sentence of the first paragraph is incomplete after round one. `end_trial` now sends `!V TRIAL_VAR` messages for the passage, the item's `condition`, `pair` and `target_ia` where it has them, and the trial's `status`. `TRIAL_RESULT` is -1 for a trial that stopped early (NOTES-C.md).
- In the second paragraph, "extends above or below the text" can be read as above or below the letters, where every box does reach, since each box spans its line's full height. The boxes stop at the first and last lines and at the ends of each line.
- The second paragraph should name the CSV's repeated rows and the recipe's `spaces` option.

The paragraphs to apply:

> In the data file, each trial opens with `TRIALID <passage>` and `!V IAREA FILE <set>`, sent before the drift check and so before `START`, together with any questions shown before the passage. The passage's markers fall inside the recording. After `END` come the answer markers and then the trial variables, each as `!V TRIAL_VAR <name> <value>`: `passage`, then `condition`, `pair` and `target_ia` where the item has them, then `status`. `TRIAL_RESULT` closes the trial, with 0 when it was completed and -1 when it stopped early. A trial that stopped early lacks what had not yet happened, such as `passage_offset` and the answers, but its variables and `TRIAL_RESULT` are still sent, after `END` if recording had started. A tool that gives a message's value to the samples after it, such as pymovements' `from_asc` with `patterns`, must take the passage from `TRIALID` and end the trial at `TRIAL_RESULT`. A tool that reads variables after `END`, as Eyekit's `import_asc` does by default, must take it from `TRIAL_VAR passage`, or read `TRIALID` with `placement_of_variables="before_start"`. Taken the other way round, every trial gets a neighbouring passage's label: Eyekit's default gives each trial the next `TRIALID`, and a pymovements pattern on `TRIAL_VAR` gives each trial the previous passage. A binocular data file holds both eyes' fixations, so an analysis has to choose one eye, or convert only one eye to ASC.

> In the interest-area CSV, `word` is the word's index in the passage, counted from 0 (the Data Viewer id minus one), and `text` is the word as displayed. A passage shown in two trials has its rows twice. Boxes are in screen pixels and contain their left and top edges but not their right and bottom ones, as the session tests them, so consecutive lines meet without overlapping. A tool whose boxes contain all four edges, such as Eyekit, needs the right and bottom edges moved in by one pixel. No box covers the space between two words or reaches past the first or last line or the ends of a line, so a fixation there belongs to no word unless the analysis widens the boxes, as Eyekit's `autopad` does by half a space on each side. Each letter is (x2 − x1) / len(text) pixels wide, so the letter under a fixation, and with it the landing position, follows from the word's box. [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures from the tracker's own fixations with pymovements (Krakowczyk et al., 2023) and states the conventions it inherits. With `spaces="split"`, it widens the boxes so that consecutive words on a line meet in the middle of the space between them.

Checked on the test's data file, which follows the merged order, with Eyekit 0.7.1 (from the judge's environment) and pymovements 0.28.0:

- Eyekit's `import_asc(variables=["TRIALID"])` labels the trials of passages 01, 02 and 01 as 02, 01 and none. With `placement_of_variables="before_start"`, or with `variables=["!V TRIAL_VAR passage"]`, the labels are right.
- Eyekit raises `ValueError: A fixation that starts at t=47026 occurs after a fixation that ends at t=47227` on the binocular file.
- A pymovements pattern on `!V TRIAL_VAR passage` gives the fixations of the three trials the labels none, 01 and 02. A pattern on `TRIALID`, cleared at `TRIAL_RESULT`, labels them right.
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

Replace the last sentence, "Fixation-level analysis is left to tools that read the EyeLink data file, such as Data Viewer or, after conversion to ASC, [Eyekit](https://github.com/jwcarr/eyekit).", with the judge's text, which is still correct after round one:

> Fixation-level analysis is left to tools that read the EyeLink data file, such as Data Viewer or, after conversion to ASC, [pymovements](https://github.com/pymovements/pymovements) and [Eyekit](https://github.com/jwcarr/eyekit). [ARCHITECTURE.md](ARCHITECTURE.md#analysis) sets out where the trial messages fall in the data file and how the word boxes are bounded, which each tool has to be told, and [`examples/analyse_pymovements.py`](examples/analyse_pymovements.py) computes word-level reading measures with pymovements.

### CONTRIBUTING.md:15

After the sentences on pylink's dummy mode, add: "The tests of `examples/analyse_pymovements.py` run only when pymovements 0.28 or later is installed. A separate workflow, `analysis.yml`, installs its latest release and runs them once a month and on pull requests that touch the recipe or the modules that write its input."

### Claims that have become false or incomplete

- ARCHITECTURE.md:66, sixth sentence: "After conversion to ASC, the data file can be read by Python and R tools such as [Eyekit](https://github.com/jwcarr/eyekit)." Read with Eyekit's defaults, every trial gets the next trial's passage. Keep the sentence only with the new paragraphs after it.
- ARCHITECTURE.md:66, seventh sentence: "The interest-area CSV gives each word's box and annotated regions, so fixations detected by any tool can be assigned to the boxes the session used." This holds only for a tool told that the boxes are half-open and that spaces belong to no word, which the second new paragraph says.
- README.md:13, last sentence: it names neither pymovements nor the recipe (replacement above).
- No other document describes the hand-off. SECURITY.md, CITATION.cff and web-demo/README.md need no change.

### CHANGELOG line (new features)

"`examples/analyse_pymovements.py` computes word-level reading measures with pymovements from an EyeLink data file converted to ASC and the interest-area CSV, and a separate workflow tests it against the latest pymovements release once a month."

It belongs in the paragraph that begins "New features include" (CHANGELOG.md:7). It breaks no scripts and alters no recorded data.

## 6. Known limits

- The recipe has been run on synthetic files only, never on a real EDF file converted with edf2asc. The test's file follows edf2asc's layout: the header, calibration, `RECCFG`, `START`, `PRESCALER`, `PUPIL`, `EVENTS` and `SAMPLES` lines, `!MODE RECORD`, samples, events and `END`. A real conversion should be checked in the lab, together with the Data Viewer checks that the README already lists.
- These pymovements 0.28 behaviours could be reported upstream, which has not been done from here:
  - `location` reads components 0 and 1 of the position column, which in a binocular file are the left eye's.
  - `compute_event_properties` joins its results to the events on name, onset and offset without `eye`, so two eyes' fixations with the same times are each doubled.
  - The ASC parser reads EFIX's average positions and then discards them.
  - `map_to_aois` matches an event whose trial value is null against every trial's areas.
- The recipe relies on pymovements' sample layout, `[xl, yl, xr, yr]` in a binocular file, and on replacing `gaze.samples` and `gaze.events.frame`. A later release may change either, which the monthly workflow should catch.
- Eyekit is not tested in CI.
