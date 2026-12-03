# NOTES-A2: storage, security, markers and export

These notes cover branch `impl/A2`, which starts at 5d2923f. The branch changes src/readsync/storage.py, security.py, markers.py and export.py, with tests in tests/test_storage.py, test_security.py, test_markers.py and test_export.py. It adds no test file. Line numbers in the shared documents refer to 5d2923f, and the branch leaves those documents unchanged. Wording proposed for them is quoted as a block.

No change here breaks a script written for 0.1.0 or alters the data that 0.1.0 recorded. Each change to behaviour fixes a defect, makes an existing failure happen sooner or changes code that is new since 0.1.0. That code is `recover_events`, `MultiMarkerSink`, the interest-area export and the present design of `NetworkGuard`. The event CSV leaves out only the session's start time, which 0.1.0 did not record. Nothing therefore belongs in the CHANGELOG paragraph of changes that can break scripts or alter data (CHANGELOG.md:15). Each section below says where its line belongs.

## 1. The data key is checked when a log is opened

Commit 4b57a8d, for findings core 3 (storage and security parts) and engineering 8.

`EventLog(path, key=...)` and `recover_events(path, key=...)` now pass the key to Fernet before doing anything else, through the private helper `security._check_data_key`. A key that Fernet cannot use, such as 32 random bytes, raises `ValueError`. Its message names `new_data_key()` and says that a key read from a file may end in a newline. A key of the wrong type, such as `None`, raises Fernet's `TypeError`. `EventLog` raises before it creates the log's directory.

Before this change, such a key failed at the first append. A session makes that append after `tracker.connect()`, at session.py:433 and :443 in 5d2923f and in the same order in 0.1.0. `recover_events` returned no records and the reason "record 0 could not be read", so a wrong key looked like a damaged log.

The keys that Fernet accepts depend on the version of cryptography. Version 42.0.0 accepts a key followed by a newline or a space, and version 51.0.0 refuses it. The check is left to Fernet, so readsync accepts exactly the keys that the installed cryptography can use. The branch's tests of storage, security, markers and export pass with cryptography 42.0.0 on Python 3.12, and the full suite passes with 51.0.0 on Python 3.13.

For the documentation, SECURITY.md's paragraph on encryption (SECURITY.md:15) can state that `EventLog` refuses a key that Fernet cannot use when it is created, before a session connects the tracker. It can add that a key kept in a file must be read without its final newline. No documented claim has become false.

The CHANGELOG line belongs among the fixed defects (CHANGELOG.md:9). The change breaks no script, because a script with such a key already failed at its first append or read.

> A data key that Fernet cannot use, such as 32 random bytes, was reported only when a session wrote its first record, after the tracker had connected. `EventLog` now refuses such a key when it is created, and `recover_events` when it is called.

## 2. MultiMarkerSink refuses anything without a send method

Commit 3712a7d, for finding core 3 (markers part).

`MultiMarkerSink(*sinks)` raises `TypeError` for an argument without a callable `send`, such as a string, a list of sinks or a sink class that was never instantiated. An object that provides `send` through `__getattr__`, such as a wrapper that forwards to another sink, is accepted. The private helper `markers._check_sink` makes the check. It does not use `isinstance(sink, MarkerSink)`, which accepts a sink class and, from Python 3.12, refuses such a wrapper.

For the documentation, ARCHITECTURE.md:42 can say that `MultiMarkerSink` checks its sinks when it is created. No documented claim has become false.

`MultiMarkerSink` is new in this release (CHANGELOG.md:7), so nothing released breaks, and the sentence that introduces it there can end with these words.

> and it refuses, when it is created, anything without a `send` method

## 3. The interest-area export uses a layout that evaluates as false

Commit 67aea93, for finding core 2 (export part). A1's 72045cc makes the same change in the session.

`interest_area_rows` replaced a layout that evaluated as false, such as an instance of a `FixedWidthLayout` subclass whose `__bool__` returns `False`, with the default layout. It now tests `layout is not None`.

Nothing needs documenting, and no documented claim has become false. No CHANGELOG line is needed, because `interest_area_rows` is new since 0.1.0.

## 4. A record appended after one without its newline starts on a new line

Commit 7783e36, for finding core 7.

A crash between writing a record and writing its newline leaves a last record that still verifies. Before this change, the next append wrote its record on the same line. With cryptography 42.0.0 on Python 3.12, the log then read as if that line held only the earlier record, so the new record was lost without an error. With cryptography 51.0.0 on Python 3.13, reading the log raised `DecryptionError`, and `recover_events` returned neither record. 0.1.0 appended in the same way. `EventLog` now notes, when it is opened, whether the file ends without a newline, and its next append writes one first.

A write can also fail after part of a record has reached the file, for example because the disk is full. The exception still reaches the caller, and the next record again starts on a new line. The log then fails to verify at the partial line, and `recover_events` returns the records before it. The records written after it stay intact on lines of their own, and deleting the partial line leaves a log that verifies.

SECURITY.md:19 ends "A log whose last write was cut short by a crash no longer verifies, and `recover_events` returns every record before the damage." The claim is now incomplete, and ARCHITECTURE.md:28 stays true. SECURITY.md:19 can add the sentence with which the storage module's docstring now ends.

> A record that lost only its newline still verifies, and the next append starts a new line.

The CHANGELOG line belongs among the fixed defects (CHANGELOG.md:9). The change breaks no script.

> After a crash that cut off the newline ending the log's last record, the next record was written on the same line, so at least that record was lost. It now starts on a new line.

## 5. NetworkGuard checks each saved socket method on its own

Commit 835f31d, for finding core 6.

When the first guard is entered, it saves `socket.socket.connect` and `connect_ex`, to restore them when the last guard exits. If one of its own wrappers is still installed, because another patch replaced the wrapper and was undone after the last guard exited, the guard must keep the method that it saved before. It used to check only `connect`. In pytest, this goes wrong when a test requests `monkeypatch` before a fixture that enters a guard, because `monkeypatch` then undoes its patches after the guard has exited. The next guard saved its own `connect_ex` wrapper as the original, and every later call of `connect_ex` recursed until Python raised `RecursionError`. A leftover `connect` wrapper also made the guard drop another library's patch of `connect_ex`. Each method is now checked on its own.

Nothing needs documenting, and no documented claim has become false. No CHANGELOG line is needed. In 0.1.0, each guard saved the methods itself. The shared design that this fix corrects came with the fix that CHANGELOG.md:9 reports ("Overlapping offline guards could leave a session unguarded or a process permanently offline").

## 6. Tests of the chain's links and of nested values in the export

Commit f4de39c, for finding core 11 (storage and export parts).

The commit adds two tests and changes no code. The first copies a record from another log into a log, and checks that `events()`, a new `EventLog` and `recover_events` each report the broken chain. The second exports an event holding a dict that contains `None`, and checks the JSON in its cell. Each of six deliberate faults in storage.py and export.py made the suite fail, and five of them were caught only by the new tests.

Nothing needs documenting or a CHANGELOG line.

## 7. Docstrings

Commits 41228ad (findings core 12, docs-vs-code 9 and prose 8), 87a3db2 (core 13) and 8579341 (docs-vs-code 8, `MarkerSink` part).

In `pseudonymise`, the sentence about case read as having no verb. It now agrees with SECURITY.md:11.

> Case is kept, so identifiers that should match whatever their case, such as email addresses, must be lower-cased beforehand.

In `NetworkGuard`, "keep working for that reason, because" now reads "keep working under the guard, because", as SECURITY.md:25 has it.

In `decrypt`, the comment `# noqa: BLE001` is removed. BLE is not among the selected rules (pyproject.toml:72), and BLE001 would not flag this clause in any case.

`MarkerSink` now says when the session calls `send`, that the session waits for it to return and that an exception from it stops the session. A trace of a session with the headless presenter confirmed the order. A `prompt` marker follows the return of `show_prompt`, and a `response` marker follows the return of `ask`. The `passage_onset` marker follows the first frame of a passage and `passage_offset` its last. A sink that raised `OSError` ended the session with a `session_end` whose status was `aborted`.

ARCHITECTURE.md:26 calls `MarkerSink` a protocol that the session depends on. It can add the contract.

> The session calls a sink's `send` as soon as an event is known and waits for it to return. `send` should therefore return quickly, and an exception from it stops the session.

The list of optional tracker and presenter members in the same line belongs to A1 and C. No documented claim has become false, and no CHANGELOG line is needed.

## 8. The Lab Streaming Layer sink is tested with pylsl

Commit f07563e, for findings prose 23 and hardware 14.

`test_lsl_sink_delivers_markers_through_a_real_outlet` in tests/test_markers.py runs where pylsl is installed and is skipped where it is not, through `pytest.importorskip("pylsl")`. The tests that use a stand-in for pylsl remain. The new test creates an `LSLMarkerSink` under a unique stream name. Before any inlet exists, it checks that `wait_for_recorder` reports no recorder and that a marker sent then is not delivered. It then finds the stream from the same computer by its source id and checks that it is a string marker stream of one channel at an irregular rate. Once an inlet is open, `wait_for_recorder` must report it, and a marker with non-ASCII text, sent under `NetworkGuard(allow_loopback=False)`, must arrive as `Marker.message()` gives it.

The test passed 20 times in a row in this environment, taking about 0.2 s each time, and two runs at once also passed. It ran with pylsl 1.19.1 and the liblsl 1.18.0 that pylsl's Linux wheel bundles.

Discovery on one computer needs only the loopback interface. By default, liblsl sends its queries to 127.0.0.1, besides its multicast and broadcast addresses. The test passed in a network namespace where only the loopback interface was up and every multicast join failed, and it passed with `ResolveScope = machine`. The test therefore fails when the stream cannot be found, and is not skipped, because that would point to a fault in the sink or in liblsl.

Where pylsl is installed without a usable liblsl, importing pylsl raises `RuntimeError`, and the test fails. This happens with pylsl's platform-independent wheel, the one pip chooses where no binary wheel fits, such as Linux on ARM or with a glibc older than 2.35. `LSLMarkerSink` fails in the same way there, so the failure reports a real fault.

E owns the CI workflow. pylsl 1.19.1 publishes wheels that bundle liblsl for x86-64 Linux with glibc 2.35 or later (manylinux_2_35_x86_64), for 32-bit and 64-bit Windows and for macOS (universal2). They are tagged py3-none, so they cover Python 3.10 to 3.14. The test can therefore run on the existing matrix, ubuntu-latest and windows-latest with Python 3.10 to 3.14, if ci.yml:27 installs `".[dev,eyelink,lsl]"`. The comment at ci.yml:1-5 would then name the `lsl` extra. Linux on ARM, and Linux with an older glibc, would need liblsl installed separately, for example from conda-forge or through `PYLSL_LIB`. macOS is not in the matrix. The test has not run on GitHub's runners, and whether Windows lets liblsl's queries through on its loopback interface there is unverified.

Two documented claims have become false or incomplete. README.md:21 says "and the Lab Streaming Layer sink has not been tested with pylsl". It can say this instead.

> The Lab Streaming Layer sink has been tested with pylsl from an outlet to an inlet on one computer, but not with a recorder such as LabRecorder or across a network.

CONTRIBUTING.md:15 says that the tests use "stand-ins for PsychoPy, pylink and Lab Streaming Layer". After its sentences on the EyeLink test, it can add the following. If CI installs the extra, its install command there becomes `".[dev,eyelink,lsl]"`.

> Another test sends markers through a real Lab Streaming Layer outlet to an inlet on the same computer. It runs when the `lsl` extra is installed. The extra needs a pylsl wheel that bundles liblsl for your platform, or a separate installation of liblsl.

The CHANGELOG line can follow the sentence on pylink's dummy mode (CHANGELOG.md:5). The change breaks nothing. If E installs the extra in CI, the line can end "and CI installs the `lsl` extra so that the test runs on every change".

> A test sends markers through a real Lab Streaming Layer outlet to an inlet on the same computer, under the strictest offline guard.

## 9. The event CSV leaves out the session's start time unless asked

Commit 99cb737, for the coordinator's addition to interface 7.

`events_to_csv(events, path, *, include_start_time=False)` and `log_to_csv(log, path, *, include_start_time=False)` leave out the `started_utc` field that A1 adds to `session_start`, unless `include_start_time=True` is passed. The CSV is not encrypted, and the date and time of a visit can identify a participant to anyone who knows when they came. Every other field is exported as before. A1's quality report does not copy `started_utc` into its JSON.

SECURITY.md:7 lists the event export among the files that readsync does not encrypt. It can add this sentence.

> The event CSV leaves out the date and time at which the session started, unless `include_start_time=True` is passed, because they could identify a participant's session.

The documentation should not suggest that no file holds the date. The header of the EyeLink data file records the date and time of the recording, as the `** DATE:` line of its ASC conversion shows.

ARCHITECTURE.md:62 says "The event CSV has the same fields as columns, with the common keys first." This is now false for `started_utc`, and the sentence can read as follows.

> The event CSV has the same fields as columns, with the common keys first, except the session's start time, which it leaves out unless asked.

The CHANGELOG line can follow A1's sentence on the new fields of `session_start` (CHANGELOG.md:7). The change breaks no script, because 0.1.0 logs hold no start time.

> `events_to_csv` and `log_to_csv` leave the session's start time out of the CSV unless `include_start_time` is true, because the CSV is not encrypted.

## 10. The interest-area export checks the layout and passages against the log

Commit bafa3a7, for the coordinator's addition to interface 7.

`interest_area_rows(items, layout=None, *, log=None)` and `interest_areas_to_csv(items, path, layout=None, *, log=None)` can be given the session's `EventLog`. They then read its `session_start` event, and the log is verified as it is read. When `layout` is `None`, the layout the session logged is used. They raise `ValueError` in these cases.

- A given layout differs from the logged one. The message names each field that differs, for example "y0 100 given, 520 logged".
- The log records no layout, as in a log written before this change. The message says to pass the session's layout without the log.
- A passage's id is missing from the logged `passages_sha256`, or the SHA-256 of its text differs from the logged one.
- The log holds no `session_start` event, or more than one.
- The fields of the logged layout differ from those of `FixedWidthLayout`.

Without `log`, both functions behave as before, and `layout` defaults to `FixedWidthLayout()`. `interest_areas_to_csv` now computes every row before it opens the file. A refused export, or a word longer than a line, therefore leaves no file. Before, it left a file that held only the header.

README.md:61 still works as written. The quick start could pass the log instead, so that the boxes follow the layout the session recorded and the passages are checked against the log.

> `interest_areas_to_csv(passages, "export/interest_areas.csv", log=log)`

README.md:13 and ARCHITECTURE.md:18 can say that, given the session's log, the interest-area export takes the layout from it and refuses passages whose text differs from the text the session showed. No documented claim has become false.

The CHANGELOG line can follow "a CSV export of the word interest areas" (CHANGELOG.md:7). The change breaks nothing released, because the export is new since 0.1.0.

> Given the session's log, the interest-area export takes the layout from the log and refuses a layout or a passage text that differs from the logged one.

## Notes for other clusters

Each point names the cluster that owns the file it concerns.

- A1: session.py checks the marker sink (d824c43) with the same test and message as `markers._check_sink`. After the merge, session.py can call `_check_sink(self.marker_sink, "marker_sink")`, so that the two checks cannot diverge.
- A1: the export expects `session_start["layout"]` to equal `dataclasses.asdict(layout)` and `session_start["passages_sha256"][passage.id]` to equal `hashlib.sha256(passage.text.encode("utf-8")).hexdigest()`, with one `session_start` in each log. A run in a scratch copy of A1's working session.py with this branch's export behaved as expected. The export used the logged `y0` of 520, refused the default layout with "y0 100 given, 520 logged" and left `started_utc` out of the event CSV. This branch's tests build their own logs with these fields.
- B: B's branch makes `FixedWidthLayout` frozen and puts passage text in NFC form in the loaders, leaving `Passage` unchanged. The export builds the layout with `FixedWidthLayout(**logged)` and hashes `passage.text` as the session does, so both changes keep the check consistent.
- E: the CI change for the Lab Streaming Layer test is in section 8.
- E: adding `"RUF100"` to `select` at pyproject.toml:72 would report `noqa` comments that suppress nothing, such as the one removed in 87a3db2. With that removal, `ruff check --extend-select RUF100 .` passes on this branch. The E402 suppressions at stimuli/build_stimuli.py:39 and web-demo/test/make_parity_fixture.py:29 and :34 are used and must stay.
- E: `ruff format --check` reports two differences in export.py, the `INTEREST_AREA_COLUMNS` tuple and the `preferred` comprehension. Both are present unchanged at 5d2923f. CI runs only `ruff check`, so they were left alone.

## Rejected and deferred

Where a proposal was not applied as written, the reason is given here.

- Core 3 proposed a public `check_key` and an `isinstance(sink, MarkerSink)` check, and engineering 8 proposed the same `check_key`. The verifier's corrected fix for core 3 was applied instead. A public name would join `security.__all__` and `readsync.__all__` and need documenting. The `isinstance` check accepts a sink class that was never instantiated and, from Python 3.12, refuses wrappers and `Mock` objects that run a session correctly.
- Prose 8 proposed "convert identifiers that ignore case, such as email addresses, to lower case beforehand". It was not used, because an email address does not ignore case: RFC 5321 lets the part before the @ be case-sensitive. The docstring follows SECURITY.md:11, as docs-vs-code 9 proposed. Core 12's wording says the same as SECURITY.md in other words, and SECURITY.md's was kept for consistency.
- The verifier of prose 23 and hardware 14 proposed skipping the test when pylsl is installed but cannot load liblsl. This was rejected. The brief asked for `pytest.importorskip`, and such an installation is a fault that `LSLMarkerSink` meets as well, so the test should fail there.
- Skipping the test when discovery fails was rejected, because it would hide a broken sink. It was found instead that discovery needs only the loopback interface (section 8).
- Prose 23 proposed a new file, tests/test_lsl.py. The test went into tests/test_markers.py, beside the tests that use a stand-in.
- The session's parts of core 2, core 3 and core 11 belong to A1, who made them in 72045cc, d824c43 and 2164cd0.
- Docs-vs-code 8's part on the `Tracker` protocol belongs to C. Its point that ARCHITECTURE.md:26 omits optional members is left to the documentation pass.
- Integer trigger codes for EEG were not started, as the brief said. ARCHITECTURE.md:42 still says that readsync's string markers do not carry them.
