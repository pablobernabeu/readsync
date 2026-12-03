# NOTES-F3: the stimulus sets inside the package

Branch `impl/F3`, from `4deaba8`. Brief: the F3 section of POSTMERGE.md and the follow-ups that name F3, which switch the webcam examples to `presentation_list` and change `tests/test_webcam_demo.py` in the same commit. Design: reports/judge-release.md, "Stimulus sets: ship them, by moving them into the package".

## Commits

- `2cc6341` Move the bundled stimulus sets into the package. The three JSON files move with their bytes unchanged, so git follows each file's history. `stimuli/build_stimuli.py` writes into `src/readsync/stimulus_sets/`, the tests read the sets through `files("readsync") / "stimulus_sets"`, and the examples open the sets at their new paths, so the suite passes at this commit. The comment above the sdist table of `pyproject.toml` now says that a test compares the demo's copy with the package's copy, as NOTES-E.md:155 asked. The include list and the wheel table needed no change.
- `25f9efd` Load the bundled stimulus sets by name with load_bundled_set. `BUNDLED_SETS` and `load_bundled_set` in `src/readsync/stimuli.py`, exported from `readsync`.
- `cf542fd` Show one presentation list of a bundled set in each example. The three examples and `tests/test_webcam_demo.py` change together.
- `42ddd4f` Say where the stimulus sets live and how to load them by name. `stimuli/README.md`.
- The commit that adds this file.

## Checks

- `ruff check .` and `mypy` (19 source files) pass.
- pytest: 554 passed, up from 542 at `4deaba8`. `tests/test_stimuli.py` went from 137 tests to 147 and `tests/test_webcam_demo.py` from 16 to 18. The suite also passes under `-W error::DeprecationWarning`, with pylink's own `PyImport_ImportModuleNoBlock` warning ignored.
- `node --test` in `web-demo/`: 38 passed.
- Each new test failed when run against the code before its change. The build test fails against the old script, which has no `OUT`. The zip test fails against a loader without `as_file`. The two live-demo tests fail against the old demo. The example tests fail against the old examples even with their paths updated, because the old examples show every passage in file order.
- `python stimuli/build_stimuli.py` with wordfreq 3.1.1 rewrote the three files at the new location byte for byte.
- Packaging, with hatchling 1.33.0 and outputs in my scratch directory: `python -m build` gave an sdist that holds `src/readsync/stimulus_sets/*.json`, `stimuli/README.md`, `stimuli/build_stimuli.py` and the demo's copy of the frequency set. It also gave a wheel that holds `readsync/stimulus_sets/*.json` (44,671, 45,722 and 16,459 bytes, identical to the source) and `readsync/py.typed`. A wheel built straight from the working tree holds the same files, and no ignore rule covers them. `twine check --strict` passed for both distributions.
- The wheel, installed into venvs of my own under Python 3.11 and 3.13, loaded every bundled set from a directory outside the source tree, with 30, 34 and 6 items, and refused an unknown name. `readsync` was imported from each venv's site-packages. Imported from the wheel file itself, put on `sys.path` as a zip archive, readsync also loaded every set.
- The tests in the extracted sdist, run against that wheel with the `dev` and `webcam` extras as CI's package job runs them, gave 552 passed and 2 skipped. The skipped tests need pylsl and pylink, whose extras were not installed. With `readsync/stimulus_sets/` removed from the installed wheel, 31 of these tests fail, so the package job catches a wheel without the sets. The sdist's `node --test` passed its 38 tests.
- An editable install (`pip install -e`) into another venv of my own loads every set from the worktree's `src/readsync/stimulus_sets/` and leaves `git status` clean.

## What the shared documents must say

### Facts

- The three sets are package data in `src/readsync/stimulus_sets/`: `controlled_freq_en.json`, `controlled_length_en.json` and `naturalistic_en.json`. The wheel installs them in `readsync/stimulus_sets/`. The `stimuli/` folder keeps `build_stimuli.py` and `README.md`.
- `readsync.BUNDLED_SETS` is `("controlled_freq_en", "controlled_length_en", "naturalistic_en")`.
- `readsync.load_bundled_set(name)` returns the named set as a `StimulusSet`. It reads the file from the installed package with `load_stimulus_set`, so the annotation is checked as in any other file. It works from any working directory, without a copy of the repository, and also when readsync is imported from a zip archive. A name not in `BUNDLED_SETS`, such as a set's name with the `.json` suffix, raises `ValueError`, whose message names the bundled sets.
- `python stimuli/build_stimuli.py` writes the three files into `src/readsync/stimulus_sets/`. Under an editable install, `load_bundled_set` then returns the rebuilt files. With any other install, it returns the files installed with the package, so a study loads its rebuilt files by their paths with `load_stimulus_set`.
- The browser demo's copy stays at `web-demo/public/stimuli/controlled_freq_en.json`, and `tests/test_stimuli.py` compares it byte for byte with the package's copy.
- `examples/run_session.py` presents the naturalistic set, and `examples/webcam_session.py` the frequency set, each as `load_bundled_set(...).presentation_list(list_number, seed=seed)`. Both take `--list`, which defaults to 0, and `--seed`. Without `--seed`, the order differs on each run, and `session_start` records it in `planned`. The naturalistic set has no pairs, so each of its lists holds all six passages, and only the order changes. A list of the frequency set holds 15 of its 30 items, one member of each pair.
- `examples/webcam_session.py` runs its items with `run_items`, so gaze on a target word produces region events. The frequency set has no questions, so the session asks none.
- `examples/webcam_live_demo.py` takes `--stimuli`, the name of a bundled set or the path of a stimulus file, which `load_stimulus_set` reads. The default is `controlled_freq_en`. It also takes `--list` and `--seed`, and its `session_start` gains `planned`, the passage ids in the order the demo shows them, as `ReadingSession` records it.
- By default, the live demo shows list 0 of the frequency set. Its members are the 15 that the browser demo shows (p01h, p02l, p03h and so on). The live demo shuffles them, and the browser demo shows them in file order.
- The judge required no exact sentences for the shared documents. The judge asked that the loader's docstring say that the sets are for development and piloting and that predictability must be normed before analysis. `load_bundled_set`'s docstring says both.

### New paths

Every document must use these:

- `src/readsync/stimulus_sets/controlled_freq_en.json`, `src/readsync/stimulus_sets/controlled_length_en.json` and `src/readsync/stimulus_sets/naturalistic_en.json` replace the same names under `stimuli/`. In code, a call such as `readsync.load_bundled_set("controlled_freq_en")` replaces the path.
- `stimuli/README.md`, `stimuli/build_stimuli.py` and `web-demo/public/stimuli/controlled_freq_en.json` stay where they were.

### README.md

- README.md:9 stays true. It could add: "Three stimulus sets ship with readsync. `load_bundled_set` loads one by name, such as `load_bundled_set("controlled_freq_en")`, and `BUNDLED_SETS` lists the names."
- README.md:66 is false for the controlled sets, as section 5 of NOTES-B.md explains: a paired set's `items` show each frame twice. Suggested, adapting B's sentence: "For annotated materials, load a stimulus file with `load_stimulus_set`, or a bundled set with `load_bundled_set`, and pass the items to `run_items` of a new session with its own log. For a set of matched pairs, such as the bundled controlled sets, pass the list that `presentation_list(n, seed=...)` returns, which holds one member of each pair. For other sets, pass their `items`."
- README.md:86 stays true. It could add: "Its `--seed` option fixes the order of the passages, and `--list` chooses the presentation list of a set of matched pairs."
- README.md:90 and :94 stay true.

### ARCHITECTURE.md

- ARCHITECTURE.md:12, the `stimuli` row, stays true. Suggested, extending B's sentence: "Loads annotated reading materials from JSON and checks the annotation. It loads the sets that ship with the package by name and builds presentation lists that show one member of each matched pair."
- ARCHITECTURE.md:78 stays true but does not say which passages the live demo shows. Suggested, in place of its second sentence: "It calibrates against a grid of targets at two head positions by default. It then shows one presentation list of the frequency set, or of the set or file that `--stimuli` names, with a live gaze dot and the word under it. The session is recorded in an encrypted log, whose `session_start` event lists the passages in the order shown."

### web-demo/README.md

- web-demo/README.md:9 is false: "The stimuli are a committed copy of `stimuli/controlled_freq_en.json`, which a test keeps identical to the source." Suggested: "The stimuli are a committed copy of `src/readsync/stimulus_sets/controlled_freq_en.json`, the frequency set that ships with the Python package, and a test keeps the two identical."
- web-demo/README.md:66 stays true.

### CONTRIBUTING.md

No line names the old paths. Suggested paragraph after CONTRIBUTING.md:15: "The bundled stimulus sets are package data in `src/readsync/stimulus_sets/`. `python stimuli/build_stimuli.py` rebuilds them there and needs the `stimuli` extra. Copy the rebuilt `controlled_freq_en.json` into `web-demo/public/stimuli/` as well, because a test compares the two copies."

### Other files

CITATION.cff:10 stays true, and SECURITY.md names no stimulus file. The licence comment at pyproject.toml:11 stays true, and the wheel now holds the files it describes.

### CHANGELOG.md (Unreleased)

New features, CHANGELOG.md:7: "The bundled stimulus sets now ship inside the package. `load_bundled_set` loads one by name, such as `load_bundled_set("controlled_freq_en")`, from any working directory, and `BUNDLED_SETS` lists the names. The examples take `--list` and `--seed`, which choose the presentation list and fix the order of its passages."

Changes that can break scripts or alter data, CHANGELOG.md:15:

- (**breaks scripts**) "The bundled stimulus sets have moved from `stimuli/` to `src/readsync/stimulus_sets/`, and `stimuli/build_stimuli.py` writes them there. A script that opens `stimuli/controlled_freq_en.json`, `stimuli/controlled_length_en.json` or `stimuli/naturalistic_en.json` by its path fails, and should load the set with `load_bundled_set`."
- (**breaks scripts**) "The live demo reads the file that `--stimuli` names with `load_stimulus_set`, which checks its annotation, so a file with faulty annotation is refused. In 0.1.0, the demo read only the ids and texts."
- (**alters recorded data**) "The examples show one presentation list of a bundled set, in an order that changes on each run unless `--seed` fixes it. `examples/webcam_session.py` and `examples/webcam_live_demo.py` show 15 of the frequency set's 30 items, one member of each pair, where 0.1.0 showed every item of the set in file order. `examples/run_session.py` shows the six naturalistic passages in a shuffled order. `examples/webcam_session.py` runs the items with `run_items`, so its log gains region events for the target words, and the live demo's `session_start` records `planned`."

Section 5 of NOTES-B.md proposes a sentence saying that the documentation and examples now use `presentation_list`. Merge it with the lines above, so that the change is described once.

## Design decisions

- The judge's prototype joins the clauses of its error message with a semicolon. The message now reads "unknown stimulus set 'x': the bundled sets are controlled_freq_en, controlled_length_en and naturalistic_en", which follows the prose rules.
- `BUNDLED_SETS` is a literal tuple, as in the prototype, so the public names do not depend on what an installation holds. A test checks that the package's folder holds exactly these files.
- `as_file` stays, and a test serves the package from a zip archive, where no file on disk holds a set.
- No force-include and no change to the wheel table: `packages = ["src/readsync"]` already takes every file in the package, and the sdist's `/src` entry takes the sets.
- The tests read every set through `files("readsync")`, apart from the build test, which checks the source tree. CI's package job runs the sdist's tests against the installed wheel, so it checks what the wheel ships, and CI needed no change.
- The live demo's `--stimuli` takes a bundled set's name or a path. The judge asked for the bundled set as the default, and the path lets a study show its own file. A path that happens to equal a set's name loads the bundled set.
- The live demo's `session_start` records `planned`, as `ReadingSession` does. NOTES-D.md:111 suggested recording the list number and the seed as well. `ReadingSession` records neither, and `planned` already gives the list and its order, so the demo records the same field as the session. Recording both in every session would change `session.py`, which is outside this brief.
- `examples/run_session.py` also takes `--list`. The naturalistic set has no pairs, so the option changes nothing there. It keeps the three examples alike, and a copy of the script that presents a paired set needs no new option.
- In `run_session.py` and `webcam_session.py`, `main` takes `list_number=0` and `seed=None`, and the options are parsed under `if __name__ == "__main__"`, because `tests/test_presenters.py` calls `main()` without arguments.
- The tests of `run_session.py` and `webcam_session.py` are in `tests/test_stimuli.py`, because the files this brief owns include no new test file. They run each example with stand-ins for the presenter, the tracker and the log, as `tests/test_presenters.py` does.
- NOTES-C.md:203 suggests that `webcam_session.py` catch `SessionAborted`, as `run_session.py` does. That is outside this brief and was not done.

## Left for others

- The documentation pass: the sections above.
