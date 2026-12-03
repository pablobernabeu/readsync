# NOTES-F1: the readsync command and key files

These notes cover branch `impl/F1`, which starts at 4deaba8. The branch adds `write_key_file` and `read_key_file` to src/readsync/security.py and exports them from src/readsync/__init__.py. It adds the `readsync` command in a new src/readsync/cli.py, with a new src/readsync/__main__.py and a `[project.scripts]` table in pyproject.toml. The tests are a new tests/test_cli.py and new tests in tests/test_security.py. Line numbers in the shared documents refer to 4deaba8, and the branch leaves those documents unchanged. Wording proposed for them is quoted as a block. The judge is Part 2 of the release report (reports/judge-release.md in the scratch folder), and the prototype is the one that it tested.

Both changes are new features. Neither breaks a script written for 0.1.0 or alters recorded data, so nothing belongs in the CHANGELOG paragraph of changes that can break scripts or alter data (CHANGELOG.md:15). Both CHANGELOG lines belong among the new features (CHANGELOG.md:7). Once the command is released, its options, output and exit statuses are an interface that scripts depend on, so a later change to them belongs in that paragraph.

## 1. Keys kept in files

Commits 2068a48 and 9fe3f17.

`write_key_file(path)` writes a key from `new_data_key()`, followed by a newline, to a new file and returns the file's path as a `Path`. It creates the file with `O_CREAT` and `O_EXCL`, so it raises `FileExistsError` when anything exists at the path, even a link that points nowhere. It therefore never replaces a key and never writes through a link. On systems with POSIX permissions, such as Linux and macOS, the file is created readable and writable by its owner only (mode 0o600), whatever the umask, because a umask can only take permissions away. The key is synced to the disk before the function returns (9fe3f17), since a key lost in a crash would leave the logs encrypted under it unreadable. When the file's folder does not exist, the function raises `FileNotFoundError` and creates nothing, so that the person who runs it chooses who can open the folder. On Windows, the newline is written as one byte, and the file takes the permissions of its folder.

`read_key_file(path)` returns the key in a file without the whitespace around it, such as the final newline. When the file holds no key that Fernet accepts, it raises `ValueError` with the message "PATH does not hold a key from readsync keygen or new_data_key()", which names the file and shows nothing of what it holds. It checks the key with A2's `_check_data_key`, so it accepts the keys that the installed cryptography accepts. On systems with POSIX permissions, it gives a `UserWarning` when the group or other users can read or write the file. The message reads "PATH can be read or changed by users other than its owner (-rw-r-----). Restrict it to its owner, for example with chmod 600." The permissions are read from the open file, so they are those of the file whose key is returned, and they are checked only once the key is valid. On Windows, they are not checked, because Windows reports every file that is not read-only as readable and writable by everyone (0o666), whatever its access control list allows.

Where the code departs from the judge's design and the prototype:

- The warning is given for `mode & 0o066`, the read and write permissions of the group and other users. The judge proposed `mode & 0o077`, which adds their execute permission. That permission gives no access to what a file holds, so a key file with mode 0o711 would draw a false warning. The brief asked for a warning when the group or others can read the file. Write permission is included as well. A user who can change the file can destroy the key, or put a key of their own in its place and then read every log written with it.
- The message for a file without a key names `readsync keygen` and `new_data_key()`, which make keys, where the judge proposed "does not hold a readsync key".
- The prototype read the permissions from the path before it opened the file, and it warned before it checked the key. `read_key_file` reads them from the open file, and a file without a key draws only the error.
- `write_key_file` syncs the key to the disk, which the prototype did not. A session syncs its log after every passage, and that log cannot be read without its key.
- A write that fails, for example on a full disk, leaves the file in place, and the error names it. What such a write leaves cannot pass for a new key, since `read_key_file` refuses a partial key and `keygen` will not replace the file.

### What the documentation must now state

SECURITY.md has no paragraph on key files. Section 3 proposes one, which covers both changes.

SECURITY.md:11 ends "Keep the pseudonymisation key separate from the encryption key. `new_data_key()` generates either." This stays true, but a key that exists only in memory is lost when the program ends. With the new section, the sentences can read as follows.

> Keep the pseudonymisation key separate from the encryption key. `new_data_key()` generates either, and `readsync keygen` writes either to a file of its own (see Key files).

ARCHITECTURE.md:9 describes the `security` module, and the row can read as follows.

> | `security` | Pseudonymisation, encryption of log records, key files and the offline `NetworkGuard`. |

README.md:44-45 make both keys in memory, so the log that the quick start writes cannot be read once the script ends. The quick start could read them from key files instead, with `read_key_file` added to the import at README.md:38-42 and a sentence before the code block saying to write the keys once, with `readsync keygen keys/data.key` and `readsync keygen keys/id.key`.

```python
data_key = read_key_file("keys/data.key")   # keep both keys apart from the data
id_key = read_key_file("keys/id.key")
```

.gitignore keeps logs, exports and EyeLink files out of commits, but not key files. `readsync keygen` writes a key wherever it is told, inside a checkout as well. No implementer owns .gitignore in this round. These lines would keep the usual names out of commits, and out of the sdist, since hatchling reads the top-level .gitignore.

```
# Keys must never be committed either.
*.key
keys/
```

The package job of ci.yml could then create `study.key` and `keys/data.key` in its check of ignored files (ci.yml:99-110), and add `key` to the extensions that the sdist must not hold (ci.yml:118).

The CHANGELOG line belongs among the new features (CHANGELOG.md:7).

> `write_key_file` writes a new key to a new file, which only its owner can read where the system has POSIX permissions, and `read_key_file` reads the key back and warns when other users can read or change the file.

## 2. The readsync command

Commit 47ab6f5.

Installing readsync installs a `readsync` command, and `python -m readsync` runs the same command. `[project.scripts]` names the command, so it stays `readsync` whatever the distribution is called on PyPI. It has three subcommands, which `readsync --help` lists and `readsync COMMAND --help` describes.

- `readsync keygen OUT` writes a new key to OUT with `write_key_file` and never prints it. An existing OUT, and an OUT whose folder does not exist, are refused with exit status 2.
- `readsync verify LOG --key-file FILE [--head COUNT:HASH]` decrypts every record of LOG, checks the hash chain and writes nothing. It prints the number of records, the head, the participant, the session and the status, as shown after this list. The status is that of the `session_end` event that ends the log, `completed` or `aborted`. When the log does not end with one, the status reads "none (the log does not end with a session_end event, so the session did not finish or the log was cut short)". The participant and session come from the last `session_start` event. With `--head`, a last line says "stored head: matches" or "stored head: does not match". When the log does not match, a line on standard error says how it differs, for example "it holds 251 records where the stored head counts 252, so records were removed from its end, or it is another log". `--head` takes the head as `verify` prints it, with the hash in either case, and anything else there is a usage error.
- `readsync export LOG --key-file FILE --events OUT.csv [--quality OUT.json] [--expected-rate-hz HZ] [--include-start-time] [--recover] [--force]` verifies LOG and writes its events as `log_to_csv` does, byte for byte. With `--quality`, it also writes the quality report as `quality_to_json(log_quality(log, expected_rate_hz=HZ), path)` does. The command passes the rate as a float, so `--expected-rate-hz 60` gives `"expected_rate_hz": 60.0` in the JSON, where `expected_rate_hz=60` in Python gives `60`. The rate must be a positive number, and it needs `--quality`. The CSV leaves out the session's start time unless `--include-start-time` is given, as `log_to_csv` does unless `include_start_time=True` is passed. If the log fails verification, nothing is written. With `--recover`, the command writes the records before the damage instead and exits with status 3.

For a session that completed, `verify` prints lines such as these.

```
log: data/3f2a9c1d0b7e6a54-s1.log
records: 252
head: 252:<the 64-character chain hash>
participant: 3f2a9c1d0b7e6a54
session: <the session identifier>
status: completed
```

The exit status is 0 on success, 1 when a log fails verification or does not end at the stored head, 2 for a usage error or a file that cannot be read or written, and 3 when `export --recover` wrote the records before the damage in a log. `readsync --help` lists them.

An error that the parser finds, such as a missing option, prints the usage and then the error, as argparse does. Every other error is one line on standard error, which names the file concerned, if any, and says what to do. No message shows a key. An error in the arguments or the files begins "readsync: error:". A failed verification gives a line that begins "readsync: LOG failed verification:", names the record and says how many records before it verify, as in "record 30 cannot be decrypted, so it was altered or damaged. The 30 records before it verify." For record 0, the cause reads "the key is wrong, the first record is damaged or the file is not a readsync log", and for a broken chain "the hash chain breaks at record N, so records were removed, reordered or inserted".

`--key-file FILE` reads the key with `read_key_file`, and the warning about the file's permissions is printed as one line that begins "readsync: warning:". `--key-file -` reads the key from standard input, for example from a password manager. It refuses standard input that is a terminal, since the key would be shown as it was typed. No option or environment variable takes a key, and the command needs only the data key.

LOG must be an existing file. `EventLog` creates the folders of a path that does not exist and reads a missing file as a log without records, which verifies, so a mistyped path would pass. The command refuses such a path with exit status 2 before `EventLog` sees it, and creates nothing.

Before it decrypts the log, `export` refuses an output that exists, unless `--force` is given. With or without `--force`, it refuses an output that is its log or its key file, one file named by both `--events` and `--quality`, and an output that is a folder. It computes the quality report before it writes anything, so a report that `session_quality` refuses, such as one for a rate that the samples exceed or for a log of several sessions, leaves no file. Each file is written in a new temporary folder beside it, given mode 0o600 and then moved into place. On POSIX systems, only the file's owner can open that folder. Other users therefore cannot read a file while it is written, and a write that fails leaves no partial file and keeps any file that it was to replace. A file that appears at the path between the check and the move is left as it is, and `export` says that it exists. With `--force`, the file that replaces an existing one also has mode 0o600. Folders that do not exist are created for the outputs, as `log_to_csv` creates them.

Importing the command loads none of the optional extras (checked for psychopy, pylink, pylsl, mediapipe, wordfreq and cv2), so SECURITY.md:33 and ARCHITECTURE.md:24 stay true.

### Where the code departs from the judge's design and the prototype

1. `--include-start-time` is added, off by default as in `log_to_csv`. Without it, someone who uses only the command could never export the start time.
2. `--head` is parsed with the other arguments, so a malformed head is a usage error with exit status 2. The prototype compared strings, so a mistyped head failed with exit status 1, as if the log had changed. The hash may be in either case.
3. `--expected-rate-hz` must be finite as well as positive. `session_quality` reads a rate that is not a number as no loss at all, and an infinite rate as total loss. The rate is refused without `--quality`, because nothing would use it.
4. `--key-file -` reads all of standard input and removes the whitespace around the key, where the prototype read one line, and it refuses a terminal.
5. No option may be abbreviated, so `--key` is not taken for `--key-file`, and a new option cannot make an abbreviation in a script ambiguous.
6. The kind of damage comes from the type of the exception that `EventLog` raises, `DecryptionError` or `IntegrityError`, and the record's number from the count of records that `recover_events` returns. The prototype read the text of the message from `recover_events`. A broken chain reads "removed, reordered or inserted", where the judge wrote "removed or reordered", because a record copied in from another log also breaks the chain, as A2's test of such a record shows. For record 0, "or the file is not a readsync log" is added to the judge's "the key is wrong, or the first record is damaged", because a file that is not a log fails in the same way. A2 found that the documentation should not say that `recover_events` reports a wrong key, and the message names the possible causes without choosing one.
7. When the first reading of the log fails but `recover_events` then finds no damage, the file changed between the two readings, as when a session is still writing it. The command says so and exits with status 2, asking for it to be run again once no session is writing to the log. The prototype reported this as a broken chain.
8. `export --recover` writes nothing and exits with status 1 when no record verifies. The prototype wrote a CSV without events and exited with status 3.
9. `export` checks its outputs before it decrypts the log, and it computes the quality report before it writes anything. The prototype wrote the CSV first, so a report that `session_quality` refused left the CSV behind and ended with a traceback. Of the checks on outputs, it made only the one for an existing file.
10. The prototype created each output with mode 0o600, or emptied it under `--force`, and `events_to_csv` or `quality_to_json` then opened it again by name. A failed write therefore left a partial file, and under `--force` it destroyed the old one. Under `--force`, the prototype also wrote through a link at the output's path. Writing in a temporary folder avoids all three.
11. `verify` takes the status from the event that ends the log, and the participant and session from the last `session_start`. The prototype took the status from the last `session_end` anywhere in the log, and the participant and session from the first `session_start`. A 0.1.0 log of two sessions whose second did not finish therefore read as `completed`.
12. `verify` prints the participant and the session on lines of their own, and the result of `--head` on a line that begins "stored head:". The prototype printed the session and participant on one line and the result on a second line that began "head:", so a script that looked for the head could find two.

Ideas considered and rejected:

- A notice from `keygen` on Windows. Its help, `write_key_file`'s docstring and the proposed SECURITY.md section say how Windows differs.
- Recognising a key given as the value of `--key-file`. The error then names the file it could not read, which is the key, but the key is already on the command line, and recognising it would mean guessing what a key looks like.
- Removing a byte-order mark before the key. A file that begins with one is refused with a message that names it.
- A limit on the size of a key file, handling for a process without standard input, and a check that the head agrees with the events after the log has verified. The first two would only change how a rare mistake is reported, and the third cannot fail once the log has verified.

## 3. What the judge required, and the proposed wording

Under Documentation, the judge required the following.

> - **SECURITY.md:** a key-files paragraph covering `keygen` and 0o600, the Windows caveat, never putting keys on the command line or in environment variables, the data key being the only one the command needs, and owner-only exports.
> - **README:** print `result.log_head` as `COUNT:HASH` into the lab's records at the end of each session, so `verify --head` has something to check. Add a short "without Python" section showing the three commands and `pipx install <name>`.

Under Key handling, two points also concern the documentation, and a side finding concerns the library.

> - **Windows** has no POSIX modes; a file takes its folder's permissions. Document this.
> - **The command only ever needs the data key**, never the pseudonymisation key, so an analyst can be given the data key alone.
> - **Side finding:** under `umask 022`, the library's `log_to_csv` and `quality_to_json` write `-rw-r--r--` (checked). The command creates its plaintext outputs at 0o600, which is an improvement. The library could adopt the same.

The judge's introduction to Part 2 also names a second way of installing the command.

> It reaches R and MATLAB users through `pipx install <name>` or `uv tool install <name>`.

### SECURITY.md

A section after Encryption at rest (SECURITY.md:15) can read as follows.

> ## Key files
>
> `readsync keygen PATH` writes a new key to a new file, as `write_key_file(path)` does in Python, and `read_key_file(path)` reads it back. Run it once for the data key and once for the pseudonymisation key. It never prints the key and never replaces an existing file, because a key that is lost leaves the logs encrypted under it unreadable. On Linux, macOS and other systems with POSIX permissions, the file is created readable and writable by its owner only (mode 0o600), and `read_key_file` warns when other users can read or change a key file. Windows has no such permissions. There, a new file takes the permissions of its folder, and `read_key_file` cannot check them, so keep key files in a folder that only their owner can open. Keep key files outside the folders that hold the logs and exports, and outside any repository.
>
> The `readsync` command reads the key from the file named by `--key-file`, or from standard input with `--key-file -`, for example from a password manager or the institution's secrets store. It never takes a key from the command line, where other users of the computer could see it and the shell's history would keep it, or from an environment variable, which every program started from the shell would inherit. It needs only the data key, never the pseudonymisation key, so an analyst who checks and exports logs can be given the data key alone. `readsync export` creates its CSV and JSON files readable and writable by their owner only, and it replaces an existing file only with `--force`. `log_to_csv` and `quality_to_json` create their files with the permissions that the umask allows, which on many systems let every user of the computer read them.

SECURITY.md:19 says "For stronger assurance, store the log's head, which `EventLog.head` and the session result report as the record count and the last chain hash, separately from the log." This stays true, but nothing in readsync checked the head until now. The sentence can read as follows.

> For stronger assurance, write the log's head into the lab's records of the session as `COUNT:HASH`, apart from the log. `EventLog.head` and the session result's `log_head` give the record count and the last chain hash, and `readsync verify LOG --key-file KEY --head COUNT:HASH` checks that the log still ends there.

The paragraph's last sentence, on `recover_events`, can add that `readsync export --recover` exports the records before the damage.

SECURITY.md:7 calls the exports plain CSV and JSON that need the same storage controls as any participant data. This stays true, and the section above says how the command and the library create them. SECURITY.md:29 stays true as well.

### README.md

The judge's requirement on the head belongs in the quick start, at README.md:58.

```python
result = session.run(passages)
count, chain = result.log_head
print(f"log head: {count}:{chain}")   # write it into the lab's records of the session
```

A sentence after the code block can explain it.

> At the end of each session, write the head that the script prints into the lab's records of the session. `readsync verify --head` then checks that the log still ends where the session left it.

When a session stops on an error, `run` raises the error after logging the `session_end` event, so there is no result. `log.head` then gives the head.

A section after the quick start (README.md:86) can read as follows, with the distribution's name in place of `<name>` once the maintainer has chosen it.

> ## Without Python
>
> Installing readsync also installs the `readsync` command, which writes keys and checks and exports session logs without any Python code, for example before an analysis in R or MATLAB, or after a crash. `pipx install <name>` or `uv tool install <name>` installs the command on its own.
>
> ```bash
> readsync keygen keys/data.key   # once per study, and once more for the pseudonymisation key
> readsync verify data/3f2a9c1d0b7e6a54-s1.log --key-file keys/data.key --head COUNT:HASH
> readsync export data/3f2a9c1d0b7e6a54-s1.log --key-file keys/data.key \
>     --events export/3f2a9c1d0b7e6a54-s1.csv --quality export/3f2a9c1d0b7e6a54-s1.quality.json
> ```
>
> `verify` checks every record and prints the log's head and the session's status. Given the head stored at the end of the session, it also checks that the log still ends there. `export` writes the same files as `log_to_csv` and `quality_to_json`. If the log fails verification, it writes nothing, or with `--recover` the records before the damage. Keys are read from files, or from standard input with `--key-file -`, and never from the command line. The exit status is 0 on success, 1 when a log fails verification or does not end at the stored head, 2 for a usage error or a file that cannot be read or written, and 3 when `--recover` exported part of a damaged log. `readsync COMMAND --help` describes the options.

README.md:13 says what can be exported after a session. It can end with the sentence below. README.md:90 can add that `readsync --help` describes the command.

> The `readsync` command exports a log and its quality report without Python (see Without Python).

The install commands at README.md:25-28 install the command as well, so they need no change.

### ARCHITECTURE.md

The module table (ARCHITECTURE.md:7-20) has no row for the command. After the `quality` row (ARCHITECTURE.md:19), it can read as follows.

> | `cli` | The `readsync` command, which writes key files and verifies and exports logs. |

### CHANGELOG.md

The CHANGELOG line belongs among the new features (CHANGELOG.md:7), with section 1's line.

> The `readsync` command writes key files and verifies and exports session logs without Python. `readsync verify` checks every record of a log and, given the head stored at the end of the session as `COUNT:HASH`, that the log still ends there. `readsync export` writes the event CSV and the quality report from a log that verifies, or with `--recover` the records before the damage in one that does not. Keys are read from files or from standard input, never from the command line, and the exports are created readable by their owner only. `python -m readsync` runs the same command.

## 4. Notes for others

Each point names the files it concerns. None of these files is F1's.

- CI (ci.yml): the sdist's tests run `python -m readsync` against the installed wheel, but nothing runs the console script that `[project.scripts]` declares. The judge's draft of the package job ran `"$RUNNER_TEMP/wheel-env/bin/readsync" --help` once the command existed (Part 1 of the report). A step after "Install the wheel outside the checkout" (ci.yml:126-129) can run it. On windows-latest, 12 of the new tests are skipped, because they need POSIX permissions or symbolic links. `test_read_key_file_leaves_permissions_unchecked_on_windows` runs on every system, on Linux with `os.name` set to "nt". The command has not run on Windows. There, `os.replace` fails while another program holds the output open, as Excel holds a CSV, and the command then says that it cannot write the file and exits with status 2.
- quality.py (A1's in round one): `session_quality` accepts a rate that is not a number, which gives no loss and passes the check for a rate that the samples exceed, and an infinite rate, which gives total loss. The command refuses both. `QualityReport.status` comes from the last `session_end` anywhere in the events. For a 0.1.0 log that holds two sessions of one participant, the second unfinished, the report gives the first session's `completed`, while `readsync verify` gives `none` (checked on such a list of events). Resetting the status at each `session_start` would make the two agree.
- export.py and quality.py: the judge's side finding stands. Under umask 022, `log_to_csv` and `quality_to_json` create files with mode 0o644 (checked again on 4deaba8). The library could create its exports with mode 0o600, as the command does.
- examples/ (F3's in this round): examples/run_session.py:56-57, examples/webcam_session.py:61-62 and examples/webcam_live_demo.py:427-428 make keys in memory, so their logs cannot be read once the script ends. They could read key files with `read_key_file` and print `result.log_head` as `COUNT:HASH`.
- The distribution's name: `pipx install <name>` waits for the maintainer's choice (Part 1 of the report). The command's name does not depend on it.
- The judge's risks: "The exit codes and output format become an interface that scripts will depend on." and "There will be pressure to add more commands (pseudonymise, interest areas); keep them out." The brief also asks for the command set to stay small.
- src/readsync/__init__.py: `write_key_file` and `read_key_file` follow `new_data_key` in the security group of both the import and `__all__`.

## 5. How this was checked

- ruff check, mypy (21 source files) and the full suite pass on 9fe3f17: 608 tests pass, 66 of them new, 49 in tests/test_cli.py and 17 in tests/test_security.py. The one warning, from pylink's import, comes on 4deaba8 too. Each new test fails before the commit that it tests, and the new tests also pass with `-W error::DeprecationWarning -W error::UserWarning`.
- Thirty-four deliberate faults in security.py and cli.py were tried one at a time, each breaking a rule of the brief or of the judge's design, and the new tests caught 33 of them. The fault that they miss turns abbreviation back on in the top-level parser, whose only options are `--help` and `--version`.
- A wheel built from 9fe3f17 declares the console script `readsync = readsync.cli:main`. In a venv of its own on Python 3.10, with cryptography 51.0.0, the branch's tests pass against the installed wheel: 590 passed and 18 skipped, the tests of pylink, pylsl and OpenCV, which were not installed. On Python 3.14, the command and key-file tests pass.
- End to end with the installed console script, under umask 022: `keygen` wrote a key with mode 0o600 and refused to replace it. A `ReadingSession` with `NullTracker` and `HeadlessPresenter`, given the key by `read_key_file`, returned a head with 252 records. `verify --head` with that head printed "stored head: matches" and the status `completed`, and exited with status 0. `export --key-file -`, with the key piped in, wrote the CSV, without a `started_utc` column, and the quality report, both with mode 0o600, and exited with status 0. The report gave the status `completed`, two passages and a loss of 0. With the log's last record cut short, `verify` and `export` exited with status 1 and `export` wrote nothing. `export --recover` wrote the 251 records before it and exited with status 3. `python -m readsync --version` printed "readsync 0.2.0.dev0".
- The help of the command and of each subcommand was read through, and so was every message.
