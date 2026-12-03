# NOTES-F2: trigger codes for EEG co-registration

These notes cover branch `impl/F2`, which starts at 4deaba8. The branch changes src/readsync/markers.py, the trigger-code parts of src/readsync/session.py and the exports in src/readsync/__init__.py. Its tests are in a new file, tests/test_triggers.py, and in tests/test_markers.py and tests/test_session.py. Line numbers in the shared documents refer to 4deaba8, and the branch leaves those documents unchanged. Wording proposed for them is quoted as a block. Findings of the review of this branch are cited as review findings, by number. Section 6 copies the sentences that the judge required, with notes where the code or the house style calls for other wording.

The default codes alter recorded data (section 5). With them, an EyeLink data file written through `EyeLinkMarkerSink` receives a `TRIGGER` message after each passage onset and offset, prompt and response, and those events gain the field `code` in the log and its CSV. Every session's `session_start` also gains `trigger_codes`, so the log and its CSV change even when `trigger_codes=None` or an empty mapping turns the codes off. `session_start` then records `{}`, and the CSV still gains a `trigger_codes` column. The change can also break a script that reads every message in the data file as a readsync marker, or one that compares a session's markers with markers built without a code. The other changes add names and break nothing released.

## 1. Markers can carry a trigger code

Commit b7b7582. 74f973b accepts NumPy integers as codes, for review finding 13, and 108bb32 corrects the comment on `CODED_LABELS` and the module's docstring, for review finding 16.

`Marker` has a fourth field, `code`, which is `None` by default or an integer from 1 to 255. Any other value raises `ValueError`, `True` and `10.0` included. A NumPy integer is stored as a plain `int`, because PsychoPy's parallel port on Windows passes the code to C without declaring its type, and ctypes refuses a NumPy integer there. The range suits a trigger line, which rests at 0 between pulses, and a parallel port, which has eight data lines. pylsl 1.19.1 sends `True` as 1 and accepts integers outside the range on an `int32` stream, so the check cannot be left to it. `Marker.message()` leaves the code out, so the text that `EyeLinkMarkerSink` and `LSLMarkerSink` send for a marker is unchanged.

`CODED_LABELS` names the labels to which a table of codes can give a code: `passage_onset`, `passage_offset`, `prompt` and `response`. Word and region markers get none. They mark the first polled sample on a word, which may fall during a saccade (ARCHITECTURE.md:34), so analyses locked to fixations take their events from the tracker's data file. A pulse at every word would also hold up the display loop. `DEFAULT_TRIGGER_CODES` is a read-only mapping that gives the four labels 10, 11, 20 and 30.

`check_trigger_codes(codes)` returns a checked copy of a table of codes by label, as a `dict` of plain integers in the order given. It raises `ValueError` for a label outside `CODED_LABELS`, for a code that is not an integer from 1 to 255 and for two labels that share a code, and its message names the labels at fault. Anything other than a mapping raises `TypeError`. An empty table is valid and gives no codes. A member of an `IntEnum` or a NumPy integer is accepted as a code and stored as a plain `int`.

The package exports `CODED_LABELS`, `DEFAULT_TRIGGER_CODES` and `check_trigger_codes`, with the names of sections 2 to 4.

For the documentation, the `markers` row of the module table (ARCHITECTURE.md:14) can read as follows.

> | `markers` | The `MarkerSink` protocol, the trigger codes and sinks for memory, Lab Streaming Layer, the EyeLink data file, a parallel port and several sinks at once. |

No documented claim has become false through this change on its own. Sections 1 to 4 each give a line for the new features (CHANGELOG.md:7), and the four can follow one another in that order.

> Passage onsets and offsets, prompts and responses carry integer trigger codes from 1 to 255, on which co-registration toolboxes such as EYE-EEG align the eye-tracking and EEG records. `DEFAULT_TRIGGER_CODES` gives them 10, 11, 20 and 30, and `check_trigger_codes` checks a table of codes.

## 2. The EyeLink data file receives a TRIGGER message after each coded marker

Commit 5da9f03.

`EyeLinkMarkerSink` sends a marker's message as before. When the marker has a code, a second message follows. It holds the word in `TRIGGER_KEYWORD`, which is `TRIGGER`, then a space and the code, such as `TRIGGER 10`. EYE-EEG 1.01's `parseeyelink(asc, mat, 'TRIGGER')` reads a code from each line of the ASC file that matches `MSG\s(\d+)\s+TRIGGER\s?(\d+)`, so the keyword must follow the message's time directly. It also leaves every message that contains the keyword out of the other messages that it returns, so a code inside the marker's own message would hide the marker from them. The code is therefore sent as a message of its own. The 128-character cap applies to the marker's message alone, so a long marker is cut and its code still arrives. Data Viewer reads a number at the start of a message as a time offset. A `TRIGGER` message starts with a word, so Data Viewer reads no offset from it.

A test turns each message into an ASC line as edf2asc writes it (`MSG`, a tab, the time and the text) and checks that parseeyelink's expression finds exactly the codes. No ASC file from an EyeLink has been read.

ARCHITECTURE.md:62 can add this sentence after its first.

> A marker with a trigger code is followed by a second message, such as `TRIGGER 10`, so the cap never cuts a code.

ARCHITECTURE.md:66 says "The EyeLink data file holds the full-rate gaze, the markers as messages and one trial per passage." It can read as follows.

> The EyeLink data file holds the full-rate gaze, the markers as messages, a `TRIGGER` message after each marker that has a trigger code and one trial per passage.

ARCHITECTURE.md:42 ends with a claim that is now false: "Co-registration toolboxes such as [EYE-EEG](https://github.com/olafdimigen/eye-eeg) align the eye-tracking and EEG records on shared integer trigger codes, which readsync's string markers do not carry yet." Section 7 proposes the text that replaces it.

The CHANGELOG line belongs among the new features (CHANGELOG.md:7).

> `EyeLinkMarkerSink` follows each marker that has a code with a `TRIGGER n` message, which EYE-EEG's `parseeyelink` reads when it is given the keyword `TRIGGER`.

## 3. LSLCodeSink sends the codes on a stream of integers

Commit 0f5742e.

`LSLCodeSink(*, stream_name="readsync-codes")` is a subclass of `LSLMarkerSink`. When it is created, it opens a Lab Streaming Layer stream of type `Markers` with one `int32` channel at an irregular rate, whose source id is its name. It sends `[code]` for each marker that has a code and nothing for the others. `wait_for_recorder` works as it does for `LSLMarkerSink`, and codes sent before a recorder connects are not delivered. `LSLMarkerSink` behaves as before, and its stream still carries the text of every marker, without the code. Both streams keep working under `NetworkGuard`, because liblsl opens its own sockets.

A session that records EEG through Lab Streaming Layer uses both sinks and waits for a recorder on each. EEGLAB's XDF importer turns every marker stream into events, and EYE-EEG reads every run of digits in a text event as a code, so an import into EEGLAB should leave out the text stream (section 6).

`test_the_code_stream_delivers_codes_through_a_real_outlet` in tests/test_triggers.py sends codes through a real pylsl outlet to an inlet on the same computer, under `NetworkGuard(allow_loopback=False)`. It checks the stream's name, type, channel count, rate and format, that the inlet receives `[10]` and `[11]` and that a marker without a code sends nothing. The test worked in this container. It passed in all of 30 runs, taking about 0.3 s each, and two runs at once also passed. It ran with pylsl 1.19.1 and the liblsl 1.18.0 that pylsl's Linux wheel bundles. Like A2's test of `LSLMarkerSink` (NOTES-A2.md, section 8), it is skipped where pylsl is missing and fails when the stream cannot be found. CI installs the `lsl` extra in every test job (ci.yml:30, :38 and :41), so the test should run on ubuntu-latest and windows-latest, but it has not run on GitHub's runners.

SECURITY.md:25 says "the marker stream remains visible on the local network". With `LSLCodeSink`, there can be two streams, so the end of that sentence can read as follows.

> ... so the EyeLink link and Lab Streaming Layer keep working under the guard, and the marker streams remain visible on the local network.

A2 proposed a sentence for CONTRIBUTING.md:15 on its test with a real outlet (NOTES-A2.md, section 8). With this branch's test, it can read as follows.

> Two tests send markers and trigger codes through real Lab Streaming Layer outlets to inlets on the same computer. They run when the `lsl` extra is installed.

The comment at ci.yml:6-8 stays true. It can say that "markers and trigger codes pass through real Lab Streaming Layer outlets to inlets on the runner".

The CHANGELOG line belongs among the new features (CHANGELOG.md:7).

> `LSLCodeSink` sends the codes on an `int32` Lab Streaming Layer stream named `readsync-codes`, beside the stream of marker text that `LSLMarkerSink` sends.

## 4. TTLMarkerSink sends the codes as pulses on a parallel port

Commit 71eb0eb. 26546d7 sets the lines back to 0 when the write of a code fails, for review finding 0. aa80209 tests the last-sink rule further, for review finding 2. f56e204 tests the timing on a simulated clock, for review findings 3 and 6. 237305b tests a dead port and `pulse_s`, for review findings 4 and 5. 74f973b accepts NumPy floats as `pulse_s`, for review finding 13, and 108bb32 corrects the docstring, for review finding 9.

`TTLMarkerSink(port, *, pulse_s=0.01)` takes anything with a `setData(int)` method that sets eight data lines, such as `psychopy.parallel.ParallelPort(address=0x0378)` on Windows or `ParallelPort(address='/dev/parport0')` on Linux, where PsychoPy's `ParallelPort` takes the name of the port's device. readsync does not import PsychoPy for the sink, so it needs no extra. A port without `setData` raises `TypeError`. `pulse_s` must be a number greater than 0 and less than 1, NumPy's floats included, and any other value raises `ValueError`. A value of 1 or more is most likely a number of milliseconds, and it would stop the display for as long at every coded marker.

The sink sets the lines to 0 when it is created, so they start at rest and a port that cannot be written fails before the session starts. For each marker with a code, it waits until the lines have rested at 0 for at least `pulse_s`, sets them to the code, holds them for at least `pulse_s` and sets them back to 0. The write of the code and the hold are inside a `try` whose `finally` clause sets the lines to 0, so they rest again when that write fails or Ctrl-C interrupts the pulse. Only a Ctrl-C that lands inside the write of 0, before that write reaches the lines, leaves them raised. A marker without a code sends nothing. The waits are busy loops on `time.perf_counter`, because `time.sleep` can return later than asked, by an amount that Python's documentation leaves open.

The sink waits in the session's thread, so each coded marker holds up the display loop for at least `pulse_s`, and for up to twice as long when it comes less than `pulse_s` after the previous pulse ended. On a display that refreshes at 100 Hz or faster, a frame lasts 10 ms or less, so the default pulse at a passage onset lasts at least a frame. The next frame then comes late, and a presenter that counts dropped frames may count it in the passage's `dropped_frames`. A slower display can lose a frame as well when a passage starts less than `pulse_s` after the previous pulse ended. That can happen with `NullTracker` or `WebcamTracker` and items without questions, but not with `EyeLinkTracker` and the default pulse, because it pauses for 100 ms as recording starts and as it stops. The text does not change while the frame is late. This follows from the code and has not been observed with PsychoPy.

`MultiMarkerSink` raises `ValueError` for a `TTLMarkerSink` that is not its last sink, whether it is given directly or inside a nested `MultiMarkerSink`. A sink after it would receive each coded marker at least a pulse later, a constant delay that EYE-EEG's regression cannot correct. With the TTL sink last, the rising edge follows the EyeLink's `TRIGGER` message by the time that sending that message takes, plus the time of any sink placed between the two and any wait for the lines to rest after the previous pulse. None of these has been measured.

The tests use a stand-in port, which refuses any value that is not one unsigned byte, as PsychoPy documents for `setData`. They check that the lines are set to 0 at creation, that a port that cannot be written fails there, that a marker without a code sends nothing and that two codes give 0, 10, 0, 11, 0. They check that the lines return to 0 when the write of a code fails or a pulse is interrupted, and that the next code still waits for a whole rest. They also check that the messages reach the EyeLink before the lines rise, that `pulse_s` cannot be changed and that `MultiMarkerSink` refuses the sink anywhere but last, among two or three sinks and up to two levels down.

A simulated clock, which advances 0.1 ms at each reading, lets the tests bound the waits from above without failing on a slow machine. On it, they check that the waits read `time.perf_counter` alone and that each code and each rest lasts at least `pulse_s` and no more than 0.5 ms beyond it. One test checks on the real clock that every code and every rest is held for at least `pulse_s`. None of these tests shows how long a pulse lasts on hardware (section 9).

README.md:21, the status paragraph, needs a sentence on the codes (section 6). CONTRIBUTING.md:15 says that "The tests exercise it with stand-ins for PsychoPy, pylink and Lab Streaming Layer". It can name a parallel port among them.

> The tests exercise it with stand-ins for PsychoPy, pylink, Lab Streaming Layer and a parallel port, which check the calls readsync makes but not how the devices respond.

The CHANGELOG line belongs among the new features (CHANGELOG.md:7).

> `TTLMarkerSink` sends the codes as pulses on a parallel port, such as PsychoPy's `ParallelPort`, and holds each code and each rest for at least `pulse_s`, 10 ms by default. `MultiMarkerSink` refuses a `TTLMarkerSink` that is not its last sink, because the sink's wait would delay every sink after it.

## 5. The session sends the codes and records them

Commit 3e65582. 0adedba tests which codes fall inside recording blocks, for review finding 7, and 108bb32 corrects the docstring of `trigger_codes`, for review finding 12.

`ReadingSession` takes `trigger_codes`, a keyword argument like the others, which defaults to `DEFAULT_TRIGGER_CODES`. The session checks the table with `check_trigger_codes` when it is created, so a bad table fails before the tracker connects and the participant is calibrated. `None` and an empty mapping send no codes. Anything else that is not a mapping, `False` included, raises `TypeError`. The session keeps a read-only copy as `trigger_codes`, so a dict changed after the session was created changes nothing that it sends or records.

Each `passage_onset`, `passage_offset`, `prompt` and `response` event carries the code of its label as `code`, where the table gives one, and its marker carries the same code. Word and region events never carry one. `session_start` records the checked table as `trigger_codes`, which is `{}` when the codes are off. The event CSV gains a `code` column when any event has a code, and a `trigger_codes` column, whose cell in the `session_start` row holds the table as JSON.

Prompts are shown before the drift check and the start of recording, passage onsets and offsets fall inside the recording, and responses are taken after recording stops (`ReadingSession._run_item`). The EyeLink data file holds the messages of all four, but only those of passage onsets and offsets fall inside recording blocks. A test runs an item with a question before the passage and checks where each `TRIGGER` message falls.

ARCHITECTURE.md:46 says "Events marked as markers are also sent to the marker sink as `label key=value ...`, with their identifiers." This is now incomplete, and the paragraph can add the following.

> Passage onsets and offsets, prompts and responses also carry the trigger code of their label, as `code` in the event and in the marker, where the session's table of codes gives one. `EyeLinkMarkerSink` sends the code in a `TRIGGER` message of its own.

The `session_start` row (ARCHITECTURE.md:51) can add `trigger_codes` to its fields and the trigger codes to its meaning. The rows of `prompt` (:52), `passage_onset` and `passage_offset` (:54) and `response` (:59) can add `code` to their fields. ARCHITECTURE.md:59 ends "The marker carries the passage and question only.", which is now false.

> The marker carries the passage, the question and, where the session's table gives one, the code.

The documentation should also say when the codes of prompts and responses are sent (section 6).

The CHANGELOG line belongs among the changes that can break scripts or alter data (CHANGELOG.md:15). It **alters recorded data**, and it **breaks scripts** that read every message in the data file as a readsync marker or compare the session's markers with markers built without a code.

> Passage onsets and offsets, prompts and responses now carry trigger codes by default. The EyeLink data file receives a `TRIGGER n` message after each of them, the events carry `code` in the log and its CSV, and `session_start` records the table of codes as `trigger_codes`. A script that reads every message in the data file as a readsync marker now meets the `TRIGGER` messages, and the session's markers no longer equal markers built without a code. Pass `trigger_codes=None` to send no codes. The events then carry no `code`, and `session_start` records an empty table.

## 6. The sentences the judge required

Each sentence is copied as the judge wrote it, under "Documentation sentences that must appear" in reports/judge-triggers.md. Notes follow where the code or the house style calls for other wording.

For ARCHITECTURE.md:

> "The trigger path has been tested only with stand-ins for the port and the tracker: the tests check the calls readsync makes, their order and that each pulse lasts at least `pulse_s`, and that EYE-EEG's message expression matches the `TRIGGER` messages; the int32 stream has been checked in a pylsl loopback. The delay between the EyeLink message and the rising edge, the latency of the port driver or of a USB trigger box, the offset of Lab Streaming Layer markers from the EEG stream and the delay between a display flip and the codes sent after it have not been measured. EYE-EEG's regression corrects jitter but not a constant delay, so before collecting data record a pilot session, check that every code appears in both records and that EYE-EEG's synchronisation report shows errors of at most one EEG sample, and measure the pulses against a photodiode where timing matters."

The first sentence joins clauses with a semicolon, which the house style does not allow. The same content can be given in these sentences.

> The trigger path has been tested only with stand-ins for the port and the tracker. The tests check the calls readsync makes, their order and that each pulse lasts at least `pulse_s`, and they check that EYE-EEG's message expression matches the `TRIGGER` messages. The int32 stream has been checked in a pylsl loopback. The delay between the EyeLink message and the rising edge, the latency of the port driver or of a USB trigger box, the offset of Lab Streaming Layer markers from the EEG stream and the delay between a display flip and the codes sent after it have not been measured. EYE-EEG's regression corrects jitter but not a constant delay. Before collecting data, record a pilot session, check that every code appears in both records and that EYE-EEG's synchronisation report shows errors of at most one EEG sample, and measure the pulses against a photodiode where timing matters.

On the pulse width:

> "Brain Products recommends pulses at least two sampling intervals long, so the default of 10 ms suits EEG sampled at 200 Hz or more; set `pulse_s` for the slowest device that records the line. The sink waits for the pulse in the session's thread, so each coded marker holds up the display loop by about `pulse_s`."

The recommendation could not be checked. Brain Products' website cannot be reached from this container, the judge saw only summaries in search results, and the PsychoPy pages on Brain Products that the judge saved are error pages. The docstring of `TTLMarkerSink` therefore states only the arithmetic, that "the default of 10 ms spans two sampling intervals of EEG recorded at 200 Hz". The attribution should be checked against Brain Products' own documentation before it is published, or left out. The hold lasts up to twice `pulse_s` (section 4), so "by about `pulse_s`" understates it. Without the semicolon, and with the hold given as a lower bound, the passage can read as follows.

> Brain Products recommends pulses at least two sampling intervals long, so the default of 10 ms suits EEG sampled at 200 Hz or more. Set `pulse_s` for the slowest device that records the line. The sink waits for the pulse in the session's thread, so each coded marker holds up the display loop for at least `pulse_s`.

On the codes of prompts and responses:

> "Prompt and response codes are sent when the session receives the key press, up to a display frame after it, while the log's `t` is the key press itself; use them for synchronisation, not as response onsets."

The sentence is true of responses only. `PsychoPyPresenter.ask` returns the key's own time, the question's onset plus the key's reaction time (presenters.py:388), so a response's `t` is the key press. `show_prompt` returns the session clock at the moment it notices the key after a flip (presenters.py:366), and ARCHITECTURE.md:52 says that a prompt's `t` "is when the reader moved on". A prompt's code is therefore sent just after its `t`. A corrected version follows.

> Prompt and response codes are sent when the session receives the key press, up to a display frame after it. A response's `t` in the log is the key press itself, and a prompt's `t` is the moment the session received it. Use the codes for synchronisation and the log's `t` for response times.

On MNE:

> "`mne.io.read_raw_eyelink` keeps only messages inside recording blocks, so it sees the passage codes but not the prompt and response codes."

This holds. MNE's `_parse_recording_blocks`, in the copy that the judge saved, keeps message lines only between a `START` line and the next `END`, and readsync records only while a passage is shown (section 5). The reader also drops every message that contains `;`, `!V` or `!MODE`, which a `TRIGGER` message never does.

On EEGLAB:

> "EEGLAB's XDF importer turns every Markers stream into events and EYE-EEG reads every run of digits in a text event, so leave out the descriptive stream with `exclude_markerstreams`."

This holds, and with the default stream names the call is `pop_loadxdf(f,'streamtype','EEG','exclude_markerstreams',{'readsync-markers'})`.

For the README's status paragraph:

> "The trigger codes, `TTLMarkerSink` and `LSLCodeSink` have been tested against stand-ins and in a pylsl loopback, not with an amplifier, a trigger box or an EyeLink, and their timing has not been measured."

README.md:21 still says "the Lab Streaming Layer sink has not been tested with pylsl", which A2's test made false (NOTES-A2.md, section 8). A2's replacement and the judge's sentence can stand together.

> The Lab Streaming Layer sinks have been tested with pylsl from an outlet to an inlet on one computer, but not with a recorder such as LabRecorder or across a network. The trigger codes, `TTLMarkerSink` and `LSLCodeSink` have been tested against stand-ins and in a pylsl loopback, not with an amplifier, a trigger box or an EyeLink, and their timing has not been measured.

For the docstring of `TTLMarkerSink`:

> "Tested against a stand-in port only; the pulse timing on hardware has not been measured."

The docstring says this without the semicolon: "The sink has been tested against a stand-in port only, and its pulse timing on hardware has not been measured."

For the CHANGELOG's paragraph of behaviour changes:

> "EyeLink files now receive a `TRIGGER n` message after each coded marker and those events carry `code`; pass `trigger_codes=None` for the previous output."

With `trigger_codes=None`, the EyeLink data file and the markers are as before and no event carries `code`. `session_start` still records an empty `trigger_codes`, however, so the log and its CSV differ from the previous output by that field. The line in section 5 says so, without the semicolon.

## 7. Co-registration in the shared documentation

The last sentence of ARCHITECTURE.md:42 is false (section 2). It can be replaced with this text, followed by the judge's sentences for ARCHITECTURE.md (section 6).

> Co-registration toolboxes such as [EYE-EEG](https://github.com/olafdimigen/eye-eeg) align the eye-tracking and EEG records on integer trigger codes that both records hold. Passage onsets and offsets, prompts and responses carry such codes, 10, 11, 20 and 30 by default, which the `trigger_codes` argument of `ReadingSession` sets. `EyeLinkMarkerSink` follows each coded marker with a `TRIGGER` message, which EYE-EEG's `parseeyelink` reads when it is given the keyword `TRIGGER`. `LSLCodeSink` sends the codes on an `int32` Lab Streaming Layer stream, and `TTLMarkerSink` sends them as pulses on a parallel port. A `TTLMarkerSink` must be the last sink of a `MultiMarkerSink`, because it returns only once its pulse has ended.

The judge gave three ways to wire a study, which the Analysis section (ARCHITECTURE.md:66) or the README can describe.

1. EEG triggers on a parallel port. The marker sink is `MultiMarkerSink(EyeLinkMarkerSink(tracker), TTLMarkerSink(parallel.ParallelPort(address=0x0378)))`, with `from psychopy import parallel` and the port's own address, such as `0x0378` on Windows or `'/dev/parport0'` on Linux, where PsychoPy's `ParallelPort` takes the name of the port's device. After the session, convert the EDF file with edf2asc and run `parseeyelink('s01.asc','s01.mat','TRIGGER')`, then `pop_importeyetracker(EEG,'s01.mat',[10 11],...)`. EYE-EEG synchronises from the first 10 to the last 11 in each record, so start the EEG recording before the first passage and stop it only after the last. If the EEG starts late or stops early, EYE-EEG's synchronisation report shows the misalignment.
2. EEG recorded through Lab Streaming Layer. The marker sink is `MultiMarkerSink(EyeLinkMarkerSink(tracker), LSLMarkerSink(), LSLCodeSink())`, with `wait_for_recorder` called on each Lab Streaming Layer sink. In EEGLAB, load the XDF file with `pop_loadxdf(f,'streamtype','EEG','exclude_markerstreams',{'readsync-markers'})` and continue with EYE-EEG as above. In MNE, read the EEG with `mnextend.io.xdf.read_raw_xdf` and the EyeLink file with `mne.io.read_raw_eyelink`, and align them with `mne.preprocessing.realign_raw` on the paired 10 and 11 events. `realign_raw` warns when it is given fewer than 20 times, so a session of fewer than 10 passages draws the warning.
3. A Y-cable to the EyeLink Host PC. A Y-cable takes the pulses of a `TTLMarkerSink` both to the EEG and to the input port of the Host PC. The codes then reach the data file as `INPUT` events, which the EyeLink backend's filter of file events keeps (trackers.py:66), and `parseeyelink` reads them when it is called without a keyword. This needs no further code.

## 8. The examples and the README example

examples/run_session.py belongs to F3. It runs with `NullTracker` and the default in-memory sink, so its code needs no change, and with the default codes its log and CSV gain the fields `code` and `trigger_codes`. Its docstring says "Pass EyeLinkMarkerSink(tracker) as the marker sink, so that the markers reach the data file." (examples/run_session.py:19-21). It can go on as follows.

> Passage onsets and offsets, prompts and responses then also send a TRIGGER message with their trigger code, 10, 11, 20 and 30 by default, which EYE-EEG's parseeyelink reads when it is given the keyword TRIGGER. With EEG triggers on a parallel port, pass MultiMarkerSink(EyeLinkMarkerSink(tracker), TTLMarkerSink(parallel.ParallelPort(address=0x0378))), with the port's own address, such as 0x0378 on Windows or '/dev/parport0' on Linux, where PsychoPy's ParallelPort takes the name of the port's device. The EEG then receives the same codes as pulses. The TTL sink must come last. Give the session trigger_codes=None to send no codes.

The docstring of `_provenance` in examples/webcam_live_demo.py:131, also F3's, says that its fields "are those that :class:`readsync.ReadingSession` records". The demo writes its own events and sends no codes, so its `session_start` lacks `trigger_codes`. Adding `"trigger_codes": {}` to `_provenance` would keep the claim true and record what a `ReadingSession` records with `trigger_codes=None`.

The README example (README.md:66-84) sends the markers to the EyeLink data file and to Lab Streaming Layer. README.md:66 can say "send the markers and their trigger codes both to the EyeLink data file and to Lab Streaming Layer", and the example can open both Lab Streaming Layer sinks. It stops when no recorder has connected to a stream, which `wait_for_recorder` reports by returning `False`. A code stream left unselected in the recorder would otherwise leave the EEG without codes, and nothing would report it.

```python
from readsync import (
    EyeLinkMarkerSink, EyeLinkTracker, LSLCodeSink, LSLMarkerSink, MultiMarkerSink,
    PsychoPyPresenter,
)

tracker = EyeLinkTracker(edf_name="s01", receive_to="data/s01.edf")
eeg = LSLMarkerSink()
codes = LSLCodeSink()
for stream in (eeg, codes):
    if not stream.wait_for_recorder(timeout=60):   # select both streams in the EEG recorder first
        raise RuntimeError(f"no recorder has connected to {stream.stream_name}")
session = ReadingSession(
    participant=participant,
    tracker=tracker,
    presenter=PsychoPyPresenter(),
    log=EventLog(f"data/{participant}-s2.log", key=data_key),
    layout=layout,
    marker_sink=MultiMarkerSink(EyeLinkMarkerSink(tracker), eeg, codes),
)
```

A sentence after the example can give the parallel port.

> With EEG triggers on a parallel port, add `TTLMarkerSink(parallel.ParallelPort(address=0x0378))` as the last sink, with `from psychopy import parallel` and the port's own address, such as `0x0378` on Windows or `'/dev/parport0'` on Linux, where PsychoPy's `ParallelPort` takes the name of the port's device.

## 9. Tests, and what they cannot show

The branch adds 60 tests, 43 in tests/test_triggers.py, 9 in tests/test_markers.py and 8 in tests/test_session.py, and the suite has 602. ruff check and mypy pass. Each new test fails at 4deaba8. tests/test_triggers.py fails there at its imports, and the 17 others fail one by one. The stand-ins refuse what the real ones refuse. The port refuses any value that is not one unsigned byte. The stand-in for pylsl refuses an unknown channel format, a sample of the wrong length and a value that is not an integer on a stream of integers, as pylsl 1.19.1 does. Each of 37 deliberate faults in markers.py and session.py made the suite fail. They covered the checks of codes and tables, the `TRIGGER` message and its order, the formats and names of the streams, each step of a pulse and its rests, the order of sinks in `MultiMarkerSink` and the way the session checks, attaches and records the codes.

The review found 15 faults that the suite let pass. They concerned the rule that a `TTLMarkerSink` comes last, the length of the waits and the clock they read, the rest after an interrupted pulse, `pulse_s`, a dead port at creation and whether the questions are asked after recording stops. Each now fails a test. Deliberate faults that accept a NumPy float or bool as a code, keep a NumPy code unconverted or refuse a NumPy pulse fail one too. One fault that the review named still passes. It sets the deadline of the next rest just before the lines fall, which shortens the rest by the time that the write of 0 takes. The simulated clock does not advance while the stand-in port writes, and on the real clock the write is too quick for the test to catch the fault reliably.

The timing on hardware has not been tested and cannot be tested in this container. No test has run with a parallel port, a trigger box, an amplifier or an EyeLink. The length of a pulse on the lines, the delay between the EyeLink message and the rising edge, the latency of a port driver or a USB trigger box and the offset between the Lab Streaming Layer streams and the EEG have not been measured. The docstring of `TTLMarkerSink` says so.

## Notes for other implementers

- F3: the text for examples/run_session.py and the `_provenance` of examples/webcam_live_demo.py are in section 8.
- F4: examples/analyse_pymovements.py, as it stands in F4's worktree, reads only the `TRIALID` and `TRIAL_RESULT` messages, so the `TRIGGER` messages do not affect it.
- Everyone: after the merge, each session's `session_start` holds `trigger_codes`, and with the default codes four kinds of event hold `code`. A test that compares a whole session log, or the header of its CSV, must allow for them. The tests on this branch do. F1's tests of the command line run a `ReadingSession` in their `session` fixture and build one log by hand. They compare the command's CSV only with readsync's own export of the same records, and their checks of the header look only for `started_utc` and the leading `type,`. They therefore pass with this branch applied, although the CSV gains the columns `trigger_codes` and `code`.

## Left for later

- `PsychoPyPresenter.show_prompt` returns the time at which it notices the key, while `ask` returns the key's own time. If `show_prompt` returned the key's time as well, a prompt's `t` would be the key press, as a response's is. The presenter was outside this brief.
- `session_start` records the trigger codes but not the settings of the marker sinks, such as `pulse_s` or the stream names, because the sinks do not describe themselves as trackers and presenters do. A `describe` method on the sinks would let the log record them.
- EYE-EEG's `parseeyelink` names an `AREA` column for each eye that the ASC file records (parseeyelink.m, lines 93 to 111, in v1.01). With `file_sample_data=None`, pylink 2.2 records pupil area, so a default recording has the column. A recording made with `MINIMAL_SAMPLE_DATA` has no pupil area, and whether parseeyelink's names then still fit the columns of its ASC file is unverified. A pilot recording should check that the columns line up.
- `parseeyelink` leaves every message that contains `TRIGGER` out of its other messages, so no passage, question or region identifier, layer, condition or pair label should contain `TRIGGER` in capitals. The data file carries each of them in a message: the markers, `TRIALID` and the `!V TRIAL_VAR` messages.
- The sources that the documentation will cite were checked against the copies that the judge saved: EYE-EEG 1.01's `parseeyelink`, `pop_importeyetracker` and `cleantriggers`, MNE's EyeLink reader and `realign_raw`, and EEGLAB's xdfimport plug-in. Brain Products' recommendation could not be checked (section 6).

## Rejected and deferred

The judge's prototype was written before round one. Where this branch departs from it, or from the brief, the reason is given here.

- The prototype refused any code whose type is not exactly `int`, which refuses a member of an `IntEnum` and a NumPy integer. A study may well name its codes with an `IntEnum` or read them with NumPy, so `check_trigger_codes` and `Marker` accept any integer but `bool`, and both keep the code as a plain `int` (section 1). `bool` stays refused, because pylsl would send `True` as 1.
- The prototype's `check_trigger_codes` failed with `AttributeError` when given a list of pairs or `False`. It now raises `TypeError` with a message that asks for a mapping. Its messages also name the label at fault, and both labels when two share a code.
- The prototype's session turned the codes off for any value that evaluates as false, `False` and `0` included. Only `None` and an empty mapping turn them off here, so a mistaken value fails when the session is created.
- The prototype's session kept the checked table as a plain dict. The session keeps a read-only copy, so the codes it sends are always the codes that it checked and recorded.
- The prototype added `trigger_codes` where `session_start` was then built. At 4deaba8, `ReadingSession._record` builds its fields, so the table is added there.
- The prototype accepted any `pulse_s` greater than 0. The upper bound of 1 s catches a value given in milliseconds, and NaN, infinity, `None` and strings are refused. `pulse_s` is a read-only property, so it cannot change after the check.
- The prototype let a port without `setData` fail with `AttributeError` when the sink was created. It now raises `TypeError` and names the method.
- The prototype checked only the sinks given directly to `MultiMarkerSink`. A `TTLMarkerSink` inside a nested `MultiMarkerSink` that is not last would delay the sinks after it as well, so the check looks inside nested sinks.
- The judge's tests skipped the test with a real outlet when discovery failed. As A2 found for `LSLMarkerSink`, discovery on one computer needs only the loopback interface, so a failure points to a fault, and the test fails.
- The judge's sentence for the docstring of `TTLMarkerSink` and the pulse-width passage were reworded (section 6). The docstring leaves out the attribution to Brain Products, which could not be checked.
- As the brief said, these were not built: an adapter for serial trigger boxes and its `pyserial` extra, a `finish()` protocol, the `keyword` and `rest` parameters and any use of `psychopy.hardware.triggerbox`. A serial trigger box can be used through an object of the study's own with a `setData` method.
