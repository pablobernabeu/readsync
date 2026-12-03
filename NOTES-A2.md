# NOTES-A2: storage, security, markers and export

These notes cover branch `impl/A2`, which starts at 5d2923f. The branch changes src/readsync/storage.py, security.py, markers.py and export.py, with tests in tests/test_storage.py, test_security.py, test_markers.py and test_export.py. It adds no test file. Line numbers in the shared documents refer to 5d2923f, and the branch leaves those documents unchanged. Wording proposed for them is quoted as a block. Findings of the audit are named as there, and those of the review of this branch are cited as review findings, by number.

No change here breaks a script written for 0.1.0 or alters the data that 0.1.0 recorded. Each change to behaviour fixes a defect, makes an existing failure happen sooner or changes code that is new since 0.1.0. That code is `recover_events`, `MultiMarkerSink`, the interest-area export and the present design of `NetworkGuard`. The event CSV leaves out only the session's start time, which 0.1.0 did not record. Nothing therefore belongs in the CHANGELOG paragraph of changes that can break scripts or alter data (CHANGELOG.md:15). Each section below says where its line belongs.

## 1. The data key is checked when a log is opened

Commit 4b57a8d, for findings core 3 (storage and security parts) and engineering 8.

`EventLog(path, key=...)` and `recover_events(path, key=...)` now pass the key to Fernet before doing anything else, through the private helper `security._check_data_key`. A key that Fernet cannot use, such as 32 random bytes, raises `ValueError`. Its message names `new_data_key()` and says that a key read from a file may end in a newline. A key of the wrong type, such as `None`, raises Fernet's `TypeError`. `EventLog` raises before it creates the log's directory.

Before this change, such a key failed at the first append. A session makes that append after `tracker.connect()` and `calibrate()`, at session.py:438 or :441 in 5d2923f, and in the same order in 0.1.0. `recover_events` returned no records and the reason `record 0 could not be read: Fernet key must be 32 url-safe base64-encoded bytes.`, and on a log without records it reported no problem at all. A key that Fernet accepts but that is not the log's key still gives `record 0 could not be read: ciphertext failed authentication`, as before. The documentation should therefore not say that `recover_events` reports a wrong key.

The keys that Fernet accepts depend on the version of cryptography. Version 42.0.0 accepts a key followed by a newline or a space, and version 51.0.0 refuses it. The check is left to Fernet, so readsync accepts exactly the keys that the installed cryptography can use. The branch's tests of storage, security, markers and export pass with cryptography 42.0.0 on Python 3.12, and the full suite passes with 51.0.0 on Python 3.13.

For the documentation, SECURITY.md's paragraph on encryption (SECURITY.md:15) can state that `EventLog` refuses a key that Fernet cannot use when it is created, before a session connects the tracker. It can add that a key kept in a file must be read without its final newline. No documented claim has become false.

The CHANGELOG line belongs among the fixed defects (CHANGELOG.md:9). The change breaks no script, because a script with such a key already failed at its first append or read.

> A data key that Fernet cannot use, such as 32 random bytes, was reported only when a session wrote its first record, after the tracker had connected. `EventLog` now refuses such a key when it is created, and `recover_events` when it is called.

## 2. MultiMarkerSink checks its sinks when it is created

Commits 3712a7d, for finding core 3 (markers part), and 007c6bb and 957b411, for review findings 2 and 12.

`MultiMarkerSink(*sinks)` raises `TypeError` for anything without a callable `send`, such as a string or a list of sinks. A sink class is accepted only when its `send` is a static or class method, since such a `send` receives markers without an instance. Any other class raises `TypeError`, because it was most likely passed without being instantiated, and an ordinary `send` method would then fail at the first marker. The message names the class and says to pass an instance or make its `send` a static or class method. The check finds the method with `inspect.getattr_static`, which returns the `staticmethod` or `classmethod` object itself. A class whose `send` is another kind of callable, such as a `functools.partial`, is refused as well. An object that provides `send` through `__getattr__`, such as a wrapper that forwards to another sink, is accepted. The private helper `markers._check_sink` makes the check. It does not use `isinstance(sink, MarkerSink)`, which accepts every class and, from Python 3.12, refuses such a wrapper.

The review found that 3712a7d refused every class, although a class with a static or class method `send` works as a sink and a 0.1.0 session ran with one. It offered two fixes, to accept such classes or to keep refusing them with an accurate message. Accepting them was chosen, because the check needs only one more condition for it. 957b411 rewords the message for the classes still refused, since some of them, such as one whose `send` is a `functools.partial`, need no instance.

For the documentation, ARCHITECTURE.md:42 can say that `MultiMarkerSink` checks its sinks when it is created. No documented claim has become false.

`MultiMarkerSink` is new in this release (CHANGELOG.md:7), so nothing released breaks. These sentences can follow the one there that says what it does.

> When it is created, `MultiMarkerSink` refuses anything without a `send` method. It also refuses a sink class, unless the class's `send` is a static or class method.

## 3. The interest-area export uses a layout that evaluates as false

Commit 67aea93, for finding core 2 (export part). A1's 72045cc makes the same change in the session.

`interest_area_rows` replaced a layout that evaluated as false, such as an instance of a `FixedWidthLayout` subclass whose `__bool__` returns `False`, with the default layout. It now tests `layout is not None`.

Nothing needs documenting, and no documented claim has become false. No CHANGELOG line is needed, because `interest_area_rows` is new since 0.1.0.

## 4. The log stays readable after a write is cut short or interrupted

Commits 7783e36, for finding core 7, and 0f795b5, for review finding 0. b2c6cd4 adds a test, for review finding 8.

A crash that cuts a write short just before the newline that ends its record leaves a last record that still verifies. Before 7783e36, the next append wrote its record on the same line. With cryptography 42.0.0 on Python 3.12, when the earlier record's token ended in base64 padding, the log read as if that line held only the earlier record, so the new record was lost. If the lost record was the last in the log, reading raised no error. Otherwise, the next record broke the chain. Reading then raised `IntegrityError`, and `recover_events` returned the records before the lost one. When the token had no padding, and with cryptography 51.0.0 on Python 3.13 in every case, reading the log raised `DecryptionError`, and `recover_events` returned neither record. 0.1.0 appended in the same way. `EventLog` now notes, when it is opened, whether the file ends without a newline, and its next append writes one first. A test opens an empty log file, which a crash during the first append can leave, and appends to it.

A write can also fail after part of a record has reached the file, for example because the disk is full. The exception still reaches the caller, and the next record again starts on a new line. The log then fails to verify at the partial line, and `recover_events` returns the records before it. The records written after it stay intact on lines of their own, and deleting the partial line leaves a log that verifies.

An interrupt can also arrive once the whole line has reached the file. Python handles a signal that arrives during the write, such as the `SIGINT` of Ctrl-C, as soon as the write returns. The signal's exception, `KeyboardInterrupt` for Ctrl-C, is raised there, and closing the file then flushes the line. Before 0f795b5, `EventLog` did not advance its sequence number and chain hash in that case. The `session_end` that the session appended after the interrupt was then given the same sequence number as the interrupted record. The log failed to verify with `IntegrityError`, as if records had been removed or reordered, and `recover_events` returned every record but the `session_end`. No line was partial, so deleting one could not repair the log. 5d2923f and 0.1.0 behaved in the same way. `append` now compares the size of the file with its size before the write, and when the whole line is there, it advances the chain before the exception reaches the caller. A probe sent real signals to a process while it appended records, and the process then appended a `session_end`, as the session does. At 5d2923f, 225 of 400 logs failed to verify after `SIGINT`, and 123 of 200 after `SIGTERM` with a handler that raises `SystemExit`. On the branch, every log verified.

SECURITY.md:19 ends "A log whose last write was cut short by a crash no longer verifies, and `recover_events` returns every record before the damage." The claim is now incomplete, and ARCHITECTURE.md:28 stays true. SECURITY.md:19 can add the sentence with which the storage module's docstring now ends.

> A record that lost only its newline still verifies, and the next append starts a new line.

The fix for an interrupt makes the log behave as documented, so it needs no new text.

Both CHANGELOG lines belong among the fixed defects (CHANGELOG.md:9), and neither change breaks a script.

> After a crash that cut off the newline ending the log's last record, the next record was written on the same line, so at least that record was lost. It now starts on a new line.

> When an interrupt such as Ctrl-C arrived just after a record was written, the next record, usually the session's `session_end`, was given that record's sequence number. The log then failed to verify, as if records had been removed or reordered.

## 5. NetworkGuard's wrappers call the methods they replaced

Commits 835f31d, for finding core 6, and 2b1525d, for review finding 1. a75b61a changes two tests, for review finding 11. 30f42b9 adds one, for review finding 7.

When the first guard is entered, it replaces `socket.socket.connect` and `connect_ex` with wrappers that raise `OfflineViolation` for a connection that an active guard refuses. The wrappers are made at that moment, and each calls the method that it replaced. When the last guard exits, it puts back the method that each wrapper calls, unless something else has replaced the wrapper since, so another library's patch is never overwritten. A guard's wrapper can still be installed when the next guard is entered, because a patch that replaced it was undone after the last guard exited. The new wrapper then calls the method that the old one called, so that wrappers do not pile up. A dictionary with weak keys records the method that each wrapper calls, so it keeps no wrapper that nothing else refers to.

At 5d2923f, the first guard saved the two methods in one shared pair, and two fixed wrappers called the methods in that pair. A guard had to keep the pair when it found its own wrapper installed, and it checked only `connect` for one. In pytest, a test can request `monkeypatch` before a fixture that enters a guard and then patch `connect_ex`. `monkeypatch` undoes its patch after the guard has exited, which leaves the guard's `connect_ex` wrapper installed. The next guard saved its own `connect_ex` wrapper as the original. Inside that guard, every `connect_ex` call it allowed recursed until Python raised `RecursionError`, while blocked calls still raised `OfflineViolation`, and once it had exited, every `connect_ex` call in the process recursed. A leftover `connect` wrapper also made the guard drop another library's patch of `connect_ex`. 835f31d checked each method on its own.

A patch can also wrap a guard's wrapper, as `mocker.spy` does. When such a patch was still installed as the next guard was entered, that guard saved it as the original, so the wrapper called the patch and the patch called the wrapper. A call that the guard allowed then raised `RecursionError`, and after the patch was removed, so did every call of that method in the process, guarded or not. 5d2923f had this defect. After 835f31d, the same recursion also came from a stale `connect` wrapper together with a patch of the `connect_ex` wrapper that was undone out of order. 5d2923f had dropped that patch, which avoided the recursion. Since 2b1525d, a wrapper calls only a method that existed before it, so it cannot reach itself through patches that call the methods they replaced.

The review's probe of a spy that outlives its guard is now a test, as is its probe of a patch undone out of order. Both raised `RecursionError` before 2b1525d. A model of guards and other patches, each patch undone in the reverse order of being applied, ran 3,000 random sequences of patches that replace the method, 3,000 of patches that wrap it and sequences that mix the two. No call recursed, and every method was the original again at the end. With patches undone out of order, 5,000 sequences of each of three kinds gave no recursion. The only methods left in place of the originals were patches that `mock` had put back itself when they were stopped out of order. After 10,000 guards, the dictionary of wrappers was empty. After 2,000 rounds of the pytest fixture order above, it held only the wrapper left installed, and the next guard emptied it.

The tests of a stale wrapper now connect to a loopback port that they hold bound without listening, so the connection is refused whatever else runs on the machine. They used port 9, and a service listening there made them fail. Another test leaves both wrappers stale and checks that both methods work inside the next guard and are the originals after it.

Nothing needs documenting, and no documented claim has become false. No CHANGELOG line is needed. In 0.1.0, each guard's wrappers called the methods that the guard saved when it was created, so neither recursion could happen. The shared design that these fixes correct came with the fix that CHANGELOG.md:9 reports ("Overlapping offline guards could leave a session unguarded or a process permanently offline").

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

Commit 99cb737, for the coordinator's addition to interface 7. 5f0c012 corrects the docstring, for review finding 18. 1517263 makes a test check the whole `session_start` row, for review finding 6.

`events_to_csv(events, path, *, include_start_time=False)` and `log_to_csv(log, path, *, include_start_time=False)` leave out every `started_utc` field unless `include_start_time=True` is passed. A1 adds the field to `session_start`, and an event of a study's own that carries one loses it as well. The CSV is not encrypted, and the date and time of a visit can identify a participant to anyone who knows when they came. Every other field is exported as before. A1's quality report does not copy `started_utc` into its JSON.

SECURITY.md:7 lists the event export among the files that readsync does not encrypt. It can add this sentence.

> The event CSV leaves out the date and time at which the session started, unless `include_start_time=True` is passed, because they could identify a participant's session.

The documentation should not suggest that no file holds the date. The header of the EyeLink data file records the date and time of the recording, as the `** DATE:` line of its ASC conversion shows.

ARCHITECTURE.md:62 says "The event CSV has the same fields as columns, with the common keys first." This is now false for `started_utc`, and the text can read as follows.

> The event CSV has the same fields as columns, with the common keys first. It leaves out the session's start time unless asked.

The CHANGELOG line can follow A1's sentence on the new fields of `session_start` (CHANGELOG.md:7). The change breaks no script, because 0.1.0 logs hold no start time.

> `events_to_csv` and `log_to_csv` leave the session's start time out of the CSV unless `include_start_time` is true, because the CSV is not encrypted.

## 10. The interest-area export checks the layout and passages against the log

Commit bafa3a7, for the coordinator's addition to interface 7. 5f0c012 corrects two messages and the docstring, for review findings 15 and 19. 9b45781 adds tests, for review findings 3, 4, 5, 9, 10 and 21.

`interest_area_rows(items, layout=None, *, log=None)` and `interest_areas_to_csv(items, path, layout=None, *, log=None)` can be given the session's `EventLog`. They then read its `session_start` event, and the log is verified as it is read. When `layout` is `None`, the layout the session logged is used. They raise `ValueError` in these cases.

- A given layout differs from the logged one. The message names each field that differs, for example "y0 100 given, 520 logged".
- The log records no layout, as in a log written before this change. The message says to leave out the log and pass the session's layout.
- A passage's id is missing from the logged `passages_sha256`, or the SHA-256 digest of its text differs from the logged digest.
- The log holds no `session_start` event, or more than one.
- The fields of the logged layout differ from those of `FixedWidthLayout`.

Without `log`, both functions behave as before, and `layout` defaults to `FixedWidthLayout()`. `interest_areas_to_csv` now computes every row before it opens the file. A refused export, or a word longer than a line, therefore leaves no file. Before, it left a file that held only the header.

9b45781 adds tests for checks that the review found untested. The passage check now runs in tests with a layout given, with `StimulusItem` objects and with a log that holds no `passages_sha256`. The export is also given a logged layout with an extra field, a log that fails verification and a log that evaluates as false because it holds no records. Nine deliberate faults based on the review each passed the old tests and failed the new ones.

README.md:61 still works as written. The quick start could pass the log instead, so that the boxes follow the layout the session recorded and the passages are checked against the log.

> `interest_areas_to_csv(passages, "export/interest_areas.csv", log=log)`

README.md:13 and ARCHITECTURE.md:18 can say that, given the session's log, the interest-area export takes the layout from it and refuses passages whose text differs from the text the session was given. No documented claim has become false.

The CHANGELOG line can follow the sentences on `MultiMarkerSink` (CHANGELOG.md:7), since the first of them introduces the export. The change breaks nothing released, because the export is new since 0.1.0.

> Given the session's log, the interest-area export takes the layout from the log. It refuses a layout that differs from the logged one, as well as a passage whose text does not match the SHA-256 digest that the session logged for it.

## 11. The CSV exports read their input once

Commit 149ef03, for the coordinator's addition after the review.

`events_to_csv`, `interest_area_rows` and `interest_areas_to_csv` now read their events or items once, so each takes any iterable, a generator included. Their annotations say `Iterable` where they said `Sequence`. `log_to_csv` takes a log and is unchanged. A test checks that a generator gives the same rows as a list, for `events_to_csv` with both values of `include_start_time` and for both interest-area functions with a log.

Before this change, `events_to_csv` read its events twice, once for the columns and once for the rows. A generator therefore gave a CSV that held only the header, without an error. 0.1.0 and 5d2923f behaved in the same way. Both annotated the argument as a `Sequence` and documented a list, but nothing refused a generator. On the branch before 149ef03, this happened only with `include_start_time=True`, because the filter for the start time copied the events. Given a log, `interest_area_rows` used up a generator while it checked the passages against the log, so it returned no rows, and `interest_areas_to_csv` wrote only the header. Without a log, a generator already worked.

Nothing needs documenting, and no documented claim has become false. The CHANGELOG line belongs among the fixed defects (CHANGELOG.md:9). The change breaks nothing, because a list gives the same CSV as before.

> `events_to_csv` wrote only the header of the CSV when its events came from a generator. It now reads them once, so it takes any iterable of events.

## Notes for other clusters

Each point names the cluster that owns the file it concerns.

- A1: `markers._check_sink` accepts a class whose `send` is a static or class method (007c6bb, section 2), and a 0.1.0 session ran with such a class as its marker sink. session.py's check in d824c43 refuses every class. After the merge, session.py can call `_check_sink(self.marker_sink, "marker_sink")`. The session then accepts the classes that 0.1.0 ran with, and the two checks cannot diverge. For an object without `send`, the two give the same message. For a class, the message of `_check_sink` names the class and says to pass an instance or make its `send` a static or class method. If session.py keeps its own check, d824c43's CHANGELOG line (NOTES-A1.md:18) belongs among the changes that can break scripts, and NOTES-A1.md:15 overstates when it says that such a sink failed at the first marker. In either case, 0.1.0 replaced any `marker_sink` value that evaluates as false, such as an empty string or list, with the in-memory sink. With 72045cc and d824c43, such a value without `send` raises `TypeError`, so a script that passed one breaks as well.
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
- Review finding 1 proposed a history of the saved pairs and a per-thread call depth, and its verifier confirmed the fix once the history was kept from growing. It was not applied. Wrappers made for each first guard, which call the methods they replaced, pass the same probes and model with no history and no per-thread state (section 5).
- Review finding 12 proposed to keep refusing every class and to make the message accurate. The coordinator left the choice to this branch. The branch accepts a class whose `send` is a static or class method (section 2), and the finding's corrections to the docstrings, the test name and these notes were made to match.
- Integer trigger codes for EEG were not started, as the brief said. ARCHITECTURE.md:42 still says that readsync's string markers do not carry them.
