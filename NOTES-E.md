# Notes from E: packaging, CI and releases

Branch `impl/E`. Files changed: `.gitignore`, `pyproject.toml` apart from the `[tool.hatch.version]` table, `.github/workflows/ci.yml` and three new files, `.github/workflows/release.yml`, `src/readsync/py.typed` and `LICENSES/CC-BY-SA-4.0.txt`. The last lies outside E's files and starts a new top-level folder, `LICENSES/`, as the coordinator asked. `CITATION.cff` is unchanged. No module or test changed, so the suite still has 184 tests, and ruff, mypy and the suite pass.

Each section below gives the commits, the facts that the shared documentation must now state, the documented claims that have become false (file and line on the base commit, 5d2923f) and a CHANGELOG line. None of these changes breaks a script or alters recorded data.

Commits, oldest first:

- 9e694de Keep EyeLink data files out of git and build the sdist from an allow-list
- dce01f7 Mark the package as typed and declare both licences in PEP 639 metadata
- f448503 Harden CI and test on Python 3.15 with pylsl and a maintained Node
- 79a88c4 Build the distributions in CI and test the sdist against the wheel
- 6e20d72 Publish releases to PyPI through trusted publishing
- 42b6a71 Pin the development tools to the versions the checks pass with
- 4aa37df Explain why the present extra carries no Python version marker
- 36b2742 Take the browser demo's asset manifest into the sdist
- b7ef59f Name packaging in the development extra
- 32305d2 Check in CI that git ignores a session's files and that the wheel is typed

## Participant data in git and in the sdist (engineering 1, commits 9e694de, 36b2742 and 32305d2)

- `.gitignore` now also excludes EyeLink data files (`*.edf`), their ASC conversions (`*.asc`) and the interest-area sets written beside them (`*.ias`), whatever the letter case of the extension. `EyeLinkTracker` receives the data file into `receive_to`, which defaults to the EDF name in the working directory, and writes each trial's interest-area set beside it (trackers.py:179-181, 211-212, 374-376 and 410). `git check-ignore --no-index` reports `readsync.edf`, `S01.EDF`, `Mixed.Edf`, `sub/dir/s01.asc` and `READSYNC_001.IAS` as ignored, and `notes.edfx` as not ignored.
- The source distribution is built from a list of paths, `[tool.hatch.build.targets.sdist] include` in `pyproject.toml`. Hatchling used to take every file that the top-level `.gitignore` did not exclude, and it does not read `web-demo/.gitignore`. A release built after a session run from the repository would therefore have carried the participant's data file to PyPI, and the MediaPipe runtime and model that `web-demo/scripts/fetch-assets.mjs` writes into `web-demo/public/` would have gone with it.
- The list holds `src`, `tests`, `examples`, `stimuli`, `models/README.md`, `ARCHITECTURE.md`, `CHANGELOG.md`, `CITATION.cff`, `CONTRIBUTING.md` and `SECURITY.md`. From the browser demo, it holds `package.json`, `public/js`, `public/stimuli`, `scripts/assets-manifest.mjs` and `test`. Hatchling adds `pyproject.toml`, `README.md` and the licence files. Compared with an sdist built from a clean checkout of the base commit, the new one leaves out `.github/workflows/ci.yml`, the demo's deployment files (`.firebaserc`, `.gitignore`, `firebase.json`, `README.md`, `public/index.html`, `public/styles.css` and `public/favicon.svg`) and its asset scripts `fetch-assets.mjs` and `check-assets.mjs`. It gains the new `LICENSES/CC-BY-SA-4.0.txt` and `src/readsync/py.typed`.
- The sdist holds every file that the tests read, so the suite runs from it against the installed wheel. The asset manifest joined the list after a trial merge of the six branches, because D's test of the model's digest reads it. A file that a future test reads must be added to the list, and the CI package job fails until it is.
- Before building, the CI package job puts `readsync.edf`, `S01.EDF`, `readsync_001.ias`, `readsync.asc` and the two fetched assets in the checkout. It fails if git would offer any of them for a commit or if the sdist holds any of them. On copies of the tree, it failed with the base `.gitignore`, with the three new rules in lower case only and without the list of paths.
- False claim: CONTRIBUTING.md:19 says "The `.gitignore` excludes `data/`, `export/` and `*.log`." It should add EyeLink data files, their ASC conversions and interest-area sets (`*.edf`, `*.asc` and `*.ias`, in any letter case). It could also say that the source distribution holds only the paths listed in `pyproject.toml`, so a file that a new test reads must be added there.
- CHANGELOG (packaging): The `.gitignore` also excludes EyeLink data files, their ASC conversions and interest-area sets, and the source distribution is built from a list of the repository's paths, so files that a session or the browser demo's asset script writes into the working tree can no longer enter it.

## Licence and type information (engineering 16, commits dce01f7 and 32305d2)

- The package ships a `py.typed` marker (PEP 561), so a type checker in a project that uses readsync reads its annotations. Without it, mypy skipped readsync as untyped and treated every name from it as `Any`. The CI package job fails if the wheel holds no `py.typed`.
- The licence is the SPDX expression `MIT AND CC-BY-SA-4.0` (PEP 639), because the code is released under the MIT Licence and the bundled stimulus sets under CC BY-SA 4.0. The licence files are `LICENSE` and the new `LICENSES/CC-BY-SA-4.0.txt`, which holds the CC BY-SA 4.0 legal code as published at https://creativecommons.org/licenses/by-sa/4.0/legalcode.txt (SHA-256 28a9529c7d0bb4dc51f4bf5c116a3d16ef247a052f7591466768ddf563fd1cf5). The folder and file name follow the REUSE convention.
- The classifier "License :: OSI Approved :: MIT License" is removed, because PEP 639 deprecates licence classifiers and lets build tools refuse them beside an expression. The build requires hatchling 1.27 or later, the first release that writes the new fields, according to the PyPA guide "Writing your pyproject.toml". The classifiers gain "Typing :: Typed", and the project links gain `Changelog`.
- The wheel built on the trial merge gives `Metadata-Version: 2.5`, `License-Expression: MIT AND CC-BY-SA-4.0`, `License-File: LICENSE`, `License-File: LICENSES/CC-BY-SA-4.0.txt`, `Classifier: Typing :: Typed` and `Project-URL: Changelog, https://github.com/pablobernabeu/readsync/blob/main/CHANGELOG.md`. Both licence files are in its `.dist-info/licenses/` folder and in the sdist.
- The core metadata specification says that `License-Expression` applies to the archive that holds it. The sdist holds the CC BY-SA sets, so the expression is exact for it. The wheel holds none of them until the sets move into the package after the merge (engineering 6), so until then its metadata names a licence that covers none of its files. The move makes the expression exact for both archives.
- `CITATION.cff` keeps `license: MIT`, because Zenodo takes a single licence from it (CONTRIBUTING.md:29). cffconvert 2.0.0 reports "Citation metadata are valid according to schema version 1.2.0." Its version was left alone.
- No documented claim is false. README.md:94 could add that the package metadata declares both licences and that the CC BY-SA 4.0 legal code is in `LICENSES/CC-BY-SA-4.0.txt`. The README could also say that readsync ships type information.
- CHANGELOG (packaging): The package metadata gives the licence as `MIT AND CC-BY-SA-4.0` and includes the CC BY-SA 4.0 legal code, and the package is marked as typed, so type checkers use its annotations.

## CI (engineering 14, hardware 14 and engineering 9, commits f448503 and 32305d2)

- Both workflows limit the token to reading the repository's contents. The release workflow's publish job instead gets only the permission to request an identity token.
- Each action is pinned to the commit of its newest release, which the comment beside it names: actions/checkout v7.0.1, actions/setup-python v7.1.0, actions/setup-node v7.2.0, actions/upload-artifact v7.0.2, actions/download-artifact v8.0.2 and pypa/gh-action-pypi-publish v1.14.3. On 3 December 2026, `git ls-remote --tags` gave these commits for these tags, and no newer release tag. The releases used before, checkout v4, setup-python v5 and setup-node v4, ran on Node 20, which reached its end of life on 30 April 2026. Checkout no longer leaves the token in the git configuration, and every job has a time limit.
- The test job runs on ubuntu-latest and windows-latest. Python 3.10 to 3.14 install `.[dev,eyelink,lsl]`, and Python 3.15 installs `.[dev,lsl]`, because sr-research-pylink 2.2.596.0 has wheels only up to CPython 3.14. The dummy-mode EyeLink test therefore skips on 3.15. The classifiers now list Python 3.15 too. setup-python's version list offers 3.15.2 for both systems. For Windows, its newest builds of 3.10 to 3.13 are 3.10.11, 3.11.9, 3.12.10 and 3.13.17.
- Python 3.10 reached its end of life in October 2026 (PEP 619). It stays in the matrix because `requires-python` is `>=3.10` and PsychoPy 2026.2, which lab machines may need, supports it.
- The browser demo's tests run on Node 24, an LTS release maintained until 30 April 2028.
- hardware 14: the test job installs the `lsl` extra, so A2's test, which sends markers from the sink's outlet to a pylsl inlet on the same computer, runs in CI. The test has never run on GitHub's runners. Here it passed on Linux with pylsl 1.19.1 and liblsl 1.18 on Python 3.10.20, 3.13.18 and 3.15.0b4. The first CI run is therefore its first check on the runners, and on Windows its first check anywhere. If discovery over loopback fails on the Windows runner, the test fails, as A2 intends.
- engineering 9: D's parity check, `test_the_browser_parity_fixture_matches_the_python_code` in tests/test_webcam.py, runs in pytest, so every test job and the package job run it. The web-demo job runs `node --test`. Nothing else was needed.
- False claims: CONTRIBUTING.md:15 names one test with a real library, the pylink one, and says that CI installs its extra. A2's test with pylsl is a second one. CI installs the `lsl` extra on every Python and the `eyelink` extra on Python 3.10 to 3.14 only. CHANGELOG.md:5 says that CI installs pylink "so that the test runs on every change", which holds on Python 3.10 to 3.14 only. CHANGELOG.md:13 says "Python 3.13 and 3.14 are supported and tested", which should add Python 3.15, tested on Linux and Windows without the `eyelink` extra, and the limit of the `present` extra (see the PsychoPy section). A2's notes give the wording for README.md:21, whose statement that the Lab Streaming Layer sink "has not been tested with pylsl" becomes false. CONTRIBUTING.md:12 could say that CI runs the demo's tests on Node 24.
- CHANGELOG (CI): CI also tests on Python 3.15 (see the PsychoPy section for the line on Python versions). It installs the `lsl` extra, so that a test sends markers through a real Lab Streaming Layer outlet, and tests the browser demo on Node 24.

## Building and testing the distributions (engineering 13 in part, commit 79a88c4)

- A CI job named `package` builds the sdist and the wheel with build 1.6.1 on Python 3.13 and checks them with `twine check --strict` (twine 7.0.0). It installs the wheel with its `dev` extra into a new environment outside the checkout. It then unpacks the sdist with `tar --strip-components=1`, which needs no distribution name, and runs the sdist's tests there against the installed wheel. A module or data file missing from either archive fails this job.
- The job follows the review's prototype with three differences. It installs the wheel's `dev` extra, so that the tests run under the pinned pytest. It adds the checks for a session's files and for `py.typed` described above. It has no step that runs a command-line tool, which the coordinator asked to leave out.
- No documented claim is false. CONTRIBUTING.md could say that CI builds both distributions and runs the tests against the installed wheel.
- CHANGELOG: none needed, as the change concerns CI only.

## Releases to PyPI (commit 6e20d72)

- Publishing a GitHub release runs `.github/workflows/release.yml`. Its build job has a read-only token and cannot request an identity token. It builds the sdist and the wheel, checks them with `twine check --strict`, installs the wheel outside the checkout, checks that the tag is `v` followed by `readsync.__version__`, runs the sdist's tests against the wheel and stores both files as the workflow artifact `dist`.
- The publish job runs in the GitHub environment `pypi`, may request an identity token and nothing else, and uploads exactly those files with pypa/gh-action-pypi-publish, which also uploads attestations by default. No PyPI token is stored anywhere.
- The workflow does not name the distribution. It has no `environment.url`, which would name the project page.
- On the trial merge, which holds A1's `_version.py` at `0.2.0.dev0`, the build job passed with the tag `v0.2.0.dev0` and stopped at the tag check with `v0.2.0`. With `_version.py` at `0.2.0` and `CITATION.cff` still at `0.1.0`, it stopped at A1's metadata test in the sdist. With both at `0.2.0` and the tag `v0.2.0`, it passed. Nothing is uploaded, then, unless the tag, the package version and `CITATION.cff` agree.
- The upload, the environment and the artifact steps have not run, because they need GitHub and PyPI.
- False claim: CONTRIBUTING.md:25-29 describe a release as a GitHub release that Zenodo archives. Publishing the GitHub release now also builds, tests and uploads the distributions to PyPI, once the steps below have been taken, and it stops before uploading if the tag is not `v` followed by the package version.
- CHANGELOG: Releases are published to PyPI from GitHub through trusted publishing, after the distributions have been built and tested.

## The distribution name (engineering 4, for the maintainer)

The evidence comes from the review and was checked again here.

- PyPI holds a project named `read_sync`, with one release, 1.0.0, that has no files. Its summary is "make usbSerial to do sync transfer".
- Warehouse, the software that runs PyPI, refuses a new project whose name is too similar to an existing one. `check_project_name` in warehouse/packaging/services.py compares the names after `ultranormalize_name`, which deletes `.`, `_` and `-`, turns `l`, `L`, `i` and `I` into `1` and `o` and `O` into `0`, and lower-cases the rest (migration d18d443f89f0). `readsync` and `read_sync` both become `readsync`, so the first upload of `readsync` would fail with HTTP 400, "The name 'readsync' is too similar to an existing project." The form for a pending publisher runs the same check and answers "This project name is too similar to an existing project", so the refusal shows when the publisher is registered, before any release.
- The review's copy of PyPI's index, read on 3 December 2026, lists 955,842 projects. Against it, the two Warehouse checks that can be run from outside find `readsync` too similar to `read_sync`. They find `read-sync` and `read_sync` taken, and `readsync-toolkit`, `readsync-lab`, `readsync-eeg`, `pyreadsync` and `readingsync` free. PyPI's list of prohibited names cannot be read from outside.
- TestPyPI is a separate index with projects of its own, so a name that it accepts can still be refused by PyPI.
- A pending publisher does not reserve a name. If someone else registers the name first, the pending publisher becomes invalid (PyPI's documentation, "Creating a PyPI project with a Trusted Publisher").
- PEP 541 counts an empty project, or one with no functionality, as name squatting, which makes it invalid and liable to removal. `read_sync` has no files, so a request on PyPI's support tracker could free the name. In the review's sample of 100 closed PEP 541 requests, opened between April and December 2026, the median time to closing was about 137 days, and 16 were closed as not planned.

The options are these.

1. Publish under another name, such as `readsync-toolkit`, and keep `readsync` as the import name.
2. File a PEP 541 request for `read_sync` and publish as `readsync` once it is removed, which would probably take months.

A later change of name starts a new project on PyPI and leaves the first one behind, so the name is best chosen once. Besides `name` in `pyproject.toml`, four messages name the distribution in an install command: presenters.py:8 and :95 (C's files) and webcam/tracker.py:99 and :491 (D's files) give `pip install "readsync[present]"` and `pip install "readsync[webcam]"`. Under another name, these messages would name a project that PyPI refuses to create while `read_sync` exists. If `read_sync` were removed and someone else then registered `readsync`, they would send users to that person's package. They must therefore give the chosen name. The README and CONTRIBUTING install from the checkout, which does not depend on the name.

## Steps for the first release

1. Choose the name. Set it as `name` in `pyproject.toml` and in the four install messages above, and give the install command from PyPI in the README.
2. On GitHub, under Settings and Environments, create the environment `pypi`. Make the maintainer a required reviewer, and allow deployments only from tags that match `v*`. PyPI's documentation calls the environment optional but strongly recommended.
3. On PyPI, on the account's Publishing page, add a pending publisher for GitHub with the chosen project name, the owner `pablobernabeu`, the repository `readsync`, the workflow `release.yml` and the environment `pypi`.
4. Optionally, give the environment in `release.yml` the line `url: https://pypi.org/project/<name>/`.
5. In a release commit, set `_version.py` to the version without `.devN`, set `version` and `date-released` in `CITATION.cff`, check the file with `cffconvert --validate` and turn the changelog's Unreleased heading into the version and date. Let CI pass on that commit, the package job included.
6. Publish a GitHub release of that commit, tagged `v` followed by the version, for example `v0.2.0`. The build job builds and tests the distributions, and the publish job waits for the reviewer's approval before it uploads.
7. If the build job fails, nothing has been uploaded: delete the release and its tag, fix the fault and publish again. PyPI never accepts a file name twice, even after the file has been deleted, so a fault found after the upload needs a new version.
8. After the upload, check the project page and install the package from PyPI into a new environment. Zenodo, once enabled, archives the release and gives it a DOI. Then move `_version.py` to the next version with `.dev0`, as A1's notes describe.

## README links on PyPI (engineering 17, notes only)

- README.md is the long description on PyPI, and its 13 relative links would be broken there: one at line 9, three at line 15, one at line 86, five at line 90 and three at line 94. PyPI resolves them under the project's page, where those files do not exist, so the licence, citation, security and architecture documents could not be reached from it. `twine check --strict` passes, because it does not check links.
- Two fixes would work. The simpler one writes the links in README.md as absolute links to `https://github.com/pablobernabeu/readsync/blob/main/`, which read the same on GitHub. The other rewrites them when the package is built, with the hatch-fancy-pypi-readme plugin. That adds a build dependency and makes the `readme` field dynamic. The review tested it: the 13 links were rewritten and `twine check --strict` passed. Both point at `main`, so the PyPI page of a release links to the current documents. I suggest the absolute links, which need no build dependency.

## Development tools (engineering 15, commits 42b6a71 and b7ef59f)

- The `dev` extra pins pytest 9.2.0, ruff 0.17.6 and mypy 2.4.1, and names packaging, which A1's `tests/test_metadata.py` imports, with the lower bound 24 that pytest 9.2.0 also sets. Before, it declared `pytest>=8`, `ruff>=0.5` and `mypy>=1.10`, so CI took the newest of each. The declared ruff minimum also failed the project's own lint: ruff 0.5.0 to 0.12.12 report UP038 at src/readsync/export.py:47, a rule that ruff removed in 0.13.0.
- With these versions, ruff, mypy and the suite pass, and `.[dev,lsl]` resolves on Python 3.10 and 3.15. A1's metadata test passes with packaging 24.0.
- An update of a tool is a change of its own: raise the pin, fix what the new version reports and let CI check the result.
- False claims: none. README.md:26 and CONTRIBUTING.md:8 install `.[dev]`, which still holds, and they could say that the extra pins the versions of pytest, ruff and mypy that CI uses.
- CHANGELOG (development): The `dev` extra installs pytest 9.2.0, ruff 0.17.6 and mypy 2.4.1, the versions that CI uses.

## PsychoPy's Python limit (engineering 5 and hardware 4, commit 4aa37df)

The `present` extra keeps its unconditional requirement, and the documentation gives the limit.

- Every PsychoPy release that the extra accepts declares an upper bound on Python: below 3.11 from 2024.1.0 to 2025.1.1, below 3.12 from 2025.2.1 to 2026.1.3, and `>=3.10,<3.13` from 2026.2.0 to 2026.2.5, the latest (PyPI, 3 December 2026).
- pip refuses the extra on Python 3.13 and later. With pip 26.2.2 on Python 3.13, `pip install ".[present]"` stops with "No matching distribution found for psychopy>=2024.1". A combined command such as the one at README.md:27 fails as a whole, so pylink and pylsl are not installed either.
- uv 0.11.32 does not refuse it. In dry runs on Python 3.13, `uv pip install ".[present]"` and `uv sync --extra present` would both install PsychoPy 2026.2.5, whose metadata excludes that version. The documentation must therefore give the limit whichever installer is used.
- A marker such as `python_version < "3.13"` would let the extra install on Python 3.13 without PsychoPy, and the presenter would then fail only when it opens its window. It would also need editing at each PsychoPy release, and until then it would keep PsychoPy off Python versions that PsychoPy has come to support. PsychoPy's development branch, 2027.1.0, already declares `>=3.11,<3.15`, according to the hardware 4 verifier. The comment above the extra in `pyproject.toml` gives these reasons.
- Facts for the documentation: PsychoPy 2026.2 installs only on Python 3.10 to 3.12, so the `present` extra, and with it `PsychoPyPresenter`, `examples/run_session.py` and `examples/webcam_session.py`, needs one of those versions. The text should name the release, because 2027.1 will change the range. The headless presenter and `examples/webcam_live_demo.py` need no PsychoPy.
- False claims: README.md:27 installs `.[present,eyelink,lsl]` in one command, which fails on Python 3.13 and later. It should give `.[present]` and `.[eyelink,lsl]` on separate lines, as in the corrected fix of hardware 4. CHANGELOG.md:13 should add the exception for the `present` extra. examples/run_session.py:11 (C's) and examples/webcam_session.py:9 (D's) install the `present` extra and should name the limit.
- CHANGELOG (documentation): Python 3.13, 3.14 and 3.15 are supported and tested, apart from two extras. PsychoPy's latest release, 2026.2, installs only on Python 3.10 to 3.12, which limits the `present` extra, and SR Research publishes no pylink wheel for Python 3.15, which the `eyelink` extra needs.

## Left undone or rejected

- Dependabot: not added, as the coordinator asked. The pinned commits must then be updated by hand. For each action, `git ls-remote --tags https://github.com/<owner>/<repository>` lists the release tags with their commits, and for an annotated tag the line ending in `^{}` gives the commit.
- Branch filter and concurrency group (engineering 14): not applied. A filter on `push` would stop CI on branches pushed without a pull request, and cancelling runs in progress would leave a commit on `main` without a result when another commit follows it quickly. Running a pull request's commits twice costs only runner time.
- pip cache (engineering 14): not applied. Each job installs a few wheels, so a cache would save little. The release workflow restores no cache, so that nothing written by an earlier run can enter what it publishes.
- Constraints file and monthly job (engineering 15): not applied. Pinning the three tools gives CI and contributors the same verdict without a second file. A constraints file would also fix the runtime dependencies, so CI would stop testing the newest `cryptography` that users install, and a job that regenerates it would need write access to the repository.
- RUF100 (engineering 15): deferred to after the merge. On this branch, it reports the unused `# noqa: BLE001` at security.py:93, which A2 removes in 87a3db2. On the latest trial merge, it reports only `# noqa: N802` at line 223 of D's new tests/test_webcam_demo.py, since N802 is not enabled. Once that comment is gone, `"RUF100"` can join `select` in `[tool.ruff.lint]`.
- `ruff format`: not adopted. On the trial merge, it would reformat 20 of 52 files, across every cluster's files, so it belongs in a commit of its own after the merge, if wanted.
- Node 26, the active LTS release until October 2027 and maintained until 30 April 2029: not chosen. Running downloaded Node 24 and Node 26 binaries was refused in this session, so the demo's tests ran here only on Node 22.23.5. Moving CI to Node 26 is a one-line change once a CI run has shown the tests passing on it.
- A CI job with real PsychoPy (hardware 4): not added. The hardware 4 verifier found that tests/test_presenters.py never imports the real PsychoPy, so such a job first needs a test in C's area that opens a small window. An ubuntu-latest job on Python 3.12 could then install `.[dev,present]` and run that test under `xvfb-run`.
- The `webcam` and `stimuli` extras: no CI job installs them, as before. D's four tests in tests/test_webcam_demo.py that need OpenCV therefore skip in every job, and one of them fails on the trial merge (see below), which CI would not show. Adding `webcam` to the extras of the Python 3.10 to 3.14 jobs would run them. The verifier of hardware 4 found that the extra resolves on Python 3.13 and 3.14, and its full installation on Windows and on Python 3.15 is unchecked.
- Python 3.15 was tested here only on 3.15.0b4. There, cryptography 51.0.0's wheel for CPython 3.15 does not load, because 3.15.0b4 does not accept its extension module's `.abi3t-x86_64-linux-gnu.so` suffix, so the scratch environment used the `abi3` wheel. CPython 3.15.2, which the runners install, accepts that suffix (Python/dynload_shlib.c).
- engineering 6 (stimulus files in the wheel): untouched, as the brief asked.

## For other clusters

- For D (lines on the latest trial merge): `test_the_session_start_records_the_software_and_materials` (tests/test_webcam_demo.py:290) fails with `KeyError: 'started_utc'`. The live demo exports its log with `log_to_csv` (examples/webcam_live_demo.py:446), which, under interface 7, leaves out `started_utc` unless `include_start_time=True`. The test passes on D's branch alone, and it runs only where OpenCV is installed, which no CI job provides.
- For D: `# noqa: N802` at tests/test_webcam_demo.py:223, on the trial merge, suppresses a rule that the project does not enable (see RUF100 above).
- For C and D: the install messages at presenters.py:8 and :95 and webcam/tracker.py:99 and :491 name the distribution (see the name section).

## How this was checked

- In this worktree: `ruff check .`, `mypy` and the suite (184 passed) with the shared environment, and `node --test` in `web-demo` on Node 22.23.5 (17 passed).
- Workflows: each parses as YAML (ruamel.yaml), and actionlint 1.7.12, built from source here and run with shellcheck 0.11.0, reports no errors. A probe workflow confirmed that actionlint ran shellcheck. The `run:` steps of the package job and of the release build job ran verbatim with `bash -e`, as the Linux runner runs them, on copies of the tree, made into git repositories for the package job, with a Python 3.13 environment standing in for setup-python. Steps that use an action were skipped.
- Trial merge: `impl/A1`, A2, B, C, D and E merged into the base commit without conflict, with the heads 0c925f0, 540eab1, 969e003, d5d0afb, 183e616 and 32305d2. `pyproject.toml` merged cleanly with A1's `[tool.hatch.version]` table. On the merge, ruff and mypy pass, and `node --test` gives 27 passed. With OpenCV installed, the suite gives 381 passed and 1 failed, the D test above. Without it, the suite gives 378 passed and 4 skipped on Python 3.10.20, and 377 passed and 5 skipped on Python 3.15.0b4. The package job passes there (376 passed, 6 skipped for missing extras), and the release build job behaves as described in the release section.
- PyPI, Warehouse and PEP 541 evidence: the review's files, with the name checks run again on its copy of PyPI's index.
