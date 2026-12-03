"""The ``readsync`` command: write keys, and verify and export session logs.

The command lets an analyst who works in R, or a lab manager after a crash,
check and export a session's encrypted log without writing Python.
``readsync keygen`` writes a new key to a new file, which only its owner can
read on systems with POSIX permissions. ``readsync verify`` checks every
record of a log and, given the head stored at the end of the session, that
the log ends there. ``readsync export`` writes the verified events as CSV, as
:func:`readsync.export.log_to_csv` does, and the quality report of
:func:`readsync.quality.log_quality` as JSON, as
:func:`readsync.quality.quality_to_json` does.

Keys are read from files, or from standard input with ``--key-file -``. A key
given on the command line could be seen by other users of the computer and
would stay in the shell's history, and a key in an environment variable would
pass to every program started from the shell, so the command accepts neither.
The exit status is 0 on success, 1 when a log fails verification or does not
end at the stored head, 2 for a usage error or a file that cannot be read or
written, and 3 when ``export --recover`` wrote the records before the damage in
a log.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import re
import sys
import tempfile
import warnings
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from ._version import __version__
from .export import events_to_csv
from .quality import quality_to_json, session_quality
from .security import DecryptionError, _key_from, read_key_file, write_key_file
from .storage import EventLog, IntegrityError, recover_events

__all__ = ["main"]

# The exit statuses, which scripts that run the command depend on.
_OK = 0
_FAILED = 1
_USAGE = 2
_RECOVERED = 3

# What EventLog and recover_events raise when a record decrypts under the key
# but is not a record of a log, such as JSON that is not an object.
_NOT_A_RECORD = (ValueError, LookupError, TypeError, AttributeError)
_UNVERIFIED = (DecryptionError, IntegrityError, *_NOT_A_RECORD)

_EPILOG = """\
Run readsync COMMAND --help for the options of a command. Keys are read from
files, or from standard input with --key-file -, and never from the command
line. Exports are not encrypted, so store them under the same controls as the
participant data.

exit status:
  0  success
  1  the log failed verification, or it does not end at the stored head
  2  a usage error, or a file that cannot be read or written
  3  export --recover wrote the records before the damage in a log
"""


class _UsageError(Exception):
    """A problem with the arguments or the files, reported in one line."""


def _count(n: int, noun: str) -> str:
    """``n`` followed by ``noun``, made plural unless ``n`` is 1."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _head(text: str) -> tuple[int, str]:
    """Parse a head written as COUNT:HASH."""
    match = re.fullmatch(r"([0-9]+):([0-9a-fA-F]{64})", text.strip())
    if match is None:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a head. Write it as COUNT:HASH, the number of records and "
            "the 64-character chain hash, as verify prints it."
        )
    return int(match[1]), match[2].lower()


def _rate(text: str) -> float:
    """Parse a rate, which must be a positive, finite number of samples per second."""
    try:
        rate = float(text)
    except ValueError:
        rate = math.nan
    # The rate is checked here, so that a wrong one is refused with the
    # option's name before the log is decrypted.
    if not (math.isfinite(rate) and rate > 0):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a rate. Give a positive, finite number of samples per second."
        )
    try:
        # A rate typed as a whole number stays an int, so that the report
        # records it as log_quality does when given that number in Python.
        return int(text)
    except ValueError:
        return rate


def _output(text: str) -> Path:
    """Parse the path of a file to write."""
    # Path drops a final separator, so a folder that does not exist yet would
    # become a file of its name, and - could later mean standard output.
    if text == "-" or text.endswith(("/", os.sep)):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not the path of a file. Give the path of the file to write."
        )
    return Path(text)


def _read_key(source: str) -> bytes:
    """Return the key held in the file ``source``, or on standard input for ``-``."""
    if source == "-":
        if sys.stdin is None:
            # Python sets sys.stdin to None when it starts with standard input
            # closed.
            raise _UsageError(
                "--key-file - reads the key from standard input, which is closed here. "
                "Pipe the key in, or give the path of the key file."
            )
        if sys.stdin.isatty():
            # Typing the key would show it on the screen.
            raise _UsageError(
                "--key-file - reads the key from standard input, which is a terminal here. "
                "Pipe the key in, for example from a password manager, or give the path of "
                "the key file."
            )
        try:
            return _key_from(sys.stdin.buffer.read(), "standard input")
        except ValueError as exc:
            raise _UsageError(f"{exc}. Check what is piped to the command.") from None
    try:
        # The warning about the file's permissions is printed as one line, as
        # the command's errors are.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            key = read_key_file(source)
    except ValueError as exc:
        raise _UsageError(f"{exc}. Check that --key-file names the key file.") from None
    except OSError as exc:
        raise _UsageError(f"cannot read the key file {source}: {exc.strerror or exc}") from None
    for warning in caught:
        print(f"readsync: warning: {warning.message}", file=sys.stderr)
    return key


def _existing_log(path: Path) -> Path:
    """Return ``path``, or raise :class:`_UsageError` unless it is a file."""
    # EventLog creates the folder of a log that does not exist and reads the
    # missing file as a log of no records, which verifies, so a mistyped path
    # must be refused before EventLog sees it.
    if not path.exists():
        raise _UsageError(f"{path} does not exist. Check the path of the log.")
    if not path.is_file():
        raise _UsageError(f"{path} is not a file. Give the path of a session's log.")
    return path


def _read_log(path: Path, key: bytes) -> tuple[list[dict[str, Any]], tuple[int, str]]:
    """Return the events of the log at ``path`` and its head, once every
    record has been verified."""
    log = EventLog(path, key=key)
    return log.events(), log.head


def _damage(path: Path, key: bytes, error: Exception) -> tuple[list[dict[str, Any]], str]:
    """Return the verified events before the damage in a log that failed
    verification with ``error``, and a description of the damage."""
    try:
        events, problem = recover_events(path, key=key)
    except _NOT_A_RECORD:
        # recover_events raises, instead of returning the records before it,
        # at a record that is JSON but not a record of a log, such as a list.
        return [], (
            "a record decrypts under the key but is not a record of a readsync log, so the "
            "file is not a readsync log, or someone who holds the key altered it"
        )
    if problem is None:
        # A second reading found no damage, so the file changed between the
        # two, as when a session is still writing it.
        raise _UsageError(
            f"{path} changed while it was read. Run the command again once no session "
            "is writing to it."
        )
    first = len(events)
    if isinstance(error, IntegrityError):
        return events, (
            f"the hash chain breaks at record {first}, so records were removed, reordered "
            "or inserted"
        )
    if isinstance(error, DecryptionError):
        if first == 0:
            return events, (
                "record 0 cannot be decrypted, so the key is wrong, the first record is "
                "damaged or the file is not a readsync log"
            )
        return events, f"record {first} cannot be decrypted, so it was altered or damaged"
    not_a_record = f"record {first} decrypts under the key but is not a record of a readsync log"
    if first == 0:
        return events, (
            f"{not_a_record}, so the file is not a readsync log, or someone who holds the key "
            "altered it"
        )
    return events, f"{not_a_record}, so someone who holds the key altered the log"


def _verified_before(n: int) -> str:
    """The sentence that says how many records before the damage verify."""
    if n == 0:
        return ""
    if n == 1:
        return " The record before it verifies."
    return f" The {n} records before it verify."


def _status(events: list[dict[str, Any]]) -> str:
    """The status in the ``session_end`` event that ends the log, or why the
    log gives none."""
    last = events[-1] if events else {}
    if last.get("type") != "session_end":
        return (
            "none (the log does not end with a session_end event, so the session did not "
            "finish or the log lost its last records)"
        )
    if last.get("status") is None:
        # readsync 0.1.0 wrote session_end without a status, after an error as
        # well as at the end of a session.
        return (
            "unknown (the session_end event that ends the log records no status, as in a "
            "log from readsync 0.1.0)"
        )
    return str(last["status"])


def _shown(value: object) -> str:
    """``value`` as the report prints it."""
    return "none" if value is None else str(value)


def _mismatch(count: int, chain: str, stored: tuple[int, str]) -> str:
    """Why a log that ends at the head ``count:chain`` differs from ``stored``."""
    held = f"it holds {_count(count, 'record')} where the stored head counts {stored[0]}"
    if count < stored[0]:
        return f"{held}, so records were removed from its end, or it is another log"
    if count > stored[0]:
        return f"{held}, so records were added after the head was stored, or it is another log"
    return (
        f"it holds the {_count(count, 'record')} that the stored head counts, but its last "
        f"chain hash is {chain}, so it is another log, or someone who holds the key "
        "rewrote it"
    )


def _check_outputs(outputs: list[Path], inputs: list[Path], *, force: bool) -> None:
    """Refuse, before anything is written, an output that is an input, another
    output, a folder or a key, or lies under a file, and, without ``force``,
    one that exists."""
    for i, out in enumerate(outputs):
        if any(_same_file(out, given) for given in inputs):
            raise _UsageError(
                f"{out} is an input of this export, and an export never replaces its log "
                "or its key. Give another path for the output."
            )
        if any(_same_file(out, other) for other in outputs[:i]):
            raise _UsageError(f"--events and --quality both name {out}. Give each its own file.")
        if out.is_dir():
            raise _UsageError(f"{out} is a folder. Give the path of the file to write.")
        folder = next((parent for parent in out.parents if os.path.lexists(parent)), None)
        if folder is not None and not folder.is_dir():
            raise _UsageError(
                f"{folder} is not a folder, so {out} cannot be written. Give another path "
                "for the output."
            )
        # A key file can reach the command on standard input, where it is not
        # among the inputs, and the pseudonymisation key is never an input.
        if _holds_key(out):
            raise _UsageError(
                f"{out} holds a key, and an export never replaces a key. Give another path "
                "for the output."
            )
        if os.path.lexists(out) and not force:
            raise _UsageError(f"{out} already exists. Pass --force to replace it.")


def _holds_key(path: Path) -> bool:
    """Whether ``path`` is a file that holds a key."""
    if not path.is_file():
        return False
    try:
        with path.open("rb") as fh:
            _key_from(fh.read(1024), str(path))
    except (OSError, ValueError):
        return False
    return True


def _same_file(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` name the same file, which need not exist yet."""
    if a.exists() and b.exists():
        return os.path.samefile(a, b)
    return a.resolve() == b.resolve()


def _write_privately(out: Path, write: Callable[[Path], object], *, force: bool) -> None:
    """Create ``out`` with ``write``, replacing an existing file only when
    ``force`` is true. On systems with POSIX permissions, only its owner can
    read and write it."""
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        # The file is written in a new folder and then moved into place, so a
        # write that fails leaves no partial file. On POSIX systems, only the
        # owner can open the folder, so other users cannot read the file while
        # it is written.
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".readsync-") as scratch:
            draft = Path(scratch) / out.name
            write(draft)
            draft.chmod(0o600)
            if force:
                os.replace(draft, out)
            else:
                _move_unless_taken(draft, out)
    except OSError as exc:
        raise _UsageError(f"cannot write {out}: {exc.strerror or exc}") from None


def _move_unless_taken(draft: Path, out: Path) -> None:
    """Move ``draft`` to ``out``, unless a file of that name already exists."""
    # Claiming the name fails if a file has appeared there since the outputs
    # were checked, and that file is then left as it is.
    try:
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise _UsageError(f"{out} already exists. Pass --force to replace it.") from None
    claimed = os.fstat(fd)
    os.close(fd)
    try:
        os.replace(draft, out)
    except BaseException:
        # Left in place, the empty file that claims the name would make the
        # next export refuse it. An interrupt can arrive after the move, so the
        # name is removed only while it is still that empty file.
        with contextlib.suppress(OSError):
            if os.path.samestat(claimed, os.lstat(out)):
                os.unlink(out)
        raise


def _cmd_keygen(args: argparse.Namespace) -> int:
    """Run ``readsync keygen``, which writes a new key file."""
    out: Path = args.out
    if out.is_dir():
        raise _UsageError(f"{out} is a folder. Give the path of the key file to create.")
    try:
        write_key_file(out)
    except FileExistsError:
        raise _UsageError(
            f"{out} already exists, and keygen never replaces a file, since replacing a key "
            "would leave the logs encrypted with it unreadable. Choose another name."
        ) from None
    except FileNotFoundError:
        raise _UsageError(
            f"{out.parent} does not exist. Create the folder first, so that you choose who "
            "can open it."
        ) from None
    except OSError as exc:
        raise _UsageError(f"cannot write the key file {out}: {exc.strerror or exc}") from None
    print(f"wrote a new key to {out}")
    print("Keep it apart from the data. Logs encrypted with it cannot be read without it.")
    return _OK


def _cmd_verify(args: argparse.Namespace) -> int:
    """Run ``readsync verify``, which checks a log and prints its head and status."""
    path = _existing_log(args.log)
    key = _read_key(args.key_file)
    try:
        events, (count, chain) = _read_log(path, key)
    except _UNVERIFIED as exc:
        before, damage = _damage(path, key, exc)
        print(
            f"readsync: {path} failed verification: {damage}.{_verified_before(len(before))}",
            file=sys.stderr,
        )
        return _FAILED
    starts = [event for event in events if event.get("type") == "session_start"]
    start = starts[-1] if starts else {}
    print(f"log: {path}")
    print(f"records: {count}")
    print(f"head: {count}:{chain}")
    print(f"participant: {_shown(start.get('participant'))}")
    print(f"session: {_shown(start.get('session'))}")
    print(f"status: {_status(events)}")
    if args.head is None:
        return _OK
    if (count, chain) == args.head:
        print("stored head: matches")
        return _OK
    print("stored head: does not match")
    print(
        f"readsync: {path} does not end at the stored head: "
        f"{_mismatch(count, chain, args.head)}.",
        file=sys.stderr,
    )
    return _FAILED


def _cmd_export(args: argparse.Namespace) -> int:
    """Run ``readsync export``, which verifies a log and exports its events."""
    path = _existing_log(args.log)
    if args.expected_rate_hz is not None and args.quality is None:
        raise _UsageError("--expected-rate-hz is for the quality report, so give --quality too.")
    outputs: list[Path] = [args.events] if args.quality is None else [args.events, args.quality]
    inputs = [path] if args.key_file == "-" else [path, Path(args.key_file)]
    _check_outputs(outputs, inputs, force=args.force)
    key = _read_key(args.key_file)
    status = _OK
    try:
        events, _ = _read_log(path, key)
    except _UNVERIFIED as exc:
        events, damage = _damage(path, key, exc)
        failed = f"readsync: {path} failed verification: {damage}."
        if not args.recover or not events:
            advice = " Pass --recover to export the records before the damage." if events else ""
            print(
                f"{failed}{_verified_before(len(events))} Nothing was written.{advice}",
                file=sys.stderr,
            )
            return _FAILED
        kept = "the record" if len(events) == 1 else f"the {len(events)} records"
        print(f"{failed} Exporting {kept} before it, as --recover asks.", file=sys.stderr)
        status = _RECOVERED
    report = None
    if args.quality is not None:
        try:
            report = session_quality(events, expected_rate_hz=args.expected_rate_hz)
        except ValueError as exc:
            raise _UsageError(
                f"no quality report can be made from {path}, so nothing was written: {exc}"
            ) from None
    _write_privately(
        args.events,
        partial(events_to_csv, events, include_start_time=args.include_start_time),
        force=args.force,
    )
    print(f"wrote {_count(len(events), 'event')} to {args.events}")
    if report is not None:
        _write_privately(args.quality, partial(quality_to_json, report), force=args.force)
        print(f"wrote the quality report to {args.quality}")
    return status


def _parser() -> argparse.ArgumentParser:
    """The parser of the command and its three subcommands."""
    parser = argparse.ArgumentParser(
        prog="readsync",
        description="Write keys, and verify and export the encrypted logs of readsync sessions.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # Every parser refuses abbreviated options, so that --key is not taken
        # for --key-file and a new option cannot make a script's abbreviation
        # ambiguous.
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"readsync {__version__}")
    commands = parser.add_subparsers(
        title="commands", dest="command", required=True, metavar="COMMAND"
    )
    key_help = "the file that holds the log's key, or - to read the key from standard input"

    keygen = commands.add_parser(
        "keygen",
        help="write a new key to a new file",
        description="""\
Write a new key to OUT, a new file that only its owner can read and write.
An existing file is never replaced, and the key is never printed. Run it once
for the data key, which encrypts the logs, and once for the pseudonymisation
key, and keep both apart from the data. On Windows, the file takes the
permissions of its folder instead, so keep it in a folder that only you can
open.""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    keygen.add_argument("out", metavar="OUT", type=_output, help="the key file to create")
    keygen.set_defaults(run=_cmd_keygen)

    verify = commands.add_parser(
        "verify",
        help="check that a log is intact, and print its head and status",
        description="""\
Decrypt every record of LOG and check the hash chain, without writing
anything. Then print the number of records, the head (COUNT:HASH), the
participant, the session and its status. A log that has lost its last
records still verifies, so give the head stored at the end of the session
with --head to check that the log is complete.""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    verify.add_argument("log", metavar="LOG", type=Path, help="the session's log")
    verify.add_argument("--key-file", metavar="FILE", required=True, help=key_help)
    verify.add_argument(
        "--head",
        metavar="COUNT:HASH",
        type=_head,
        help="the head stored at the end of the session, at which the log must end",
    )
    verify.set_defaults(run=_cmd_verify)

    export = commands.add_parser(
        "export",
        help="verify a log, then write its events as CSV",
        description="""\
Verify LOG, then write its events to a CSV with one row per event. With
--quality, also write the session's quality report as JSON. The files hold
what log_to_csv and quality_to_json write in Python. If the log fails
verification, nothing is written unless --recover is given. An existing
file is replaced only with --force. On systems with POSIX permissions, such
as Linux and macOS, the files are created readable and writable by their
owner only. On Windows, keep them in a folder that only you can open. They
are not encrypted, so store them under the same controls as the
participant data.""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    export.add_argument("log", metavar="LOG", type=Path, help="the session's log")
    export.add_argument("--key-file", metavar="FILE", required=True, help=key_help)
    export.add_argument(
        "--events",
        metavar="OUT.csv",
        type=_output,
        required=True,
        help="the CSV to write, with one row per event",
    )
    export.add_argument(
        "--quality",
        metavar="OUT.json",
        type=_output,
        help="also write the session's quality report as JSON",
    )
    export.add_argument(
        "--expected-rate-hz",
        metavar="HZ",
        type=_rate,
        help="the rate at which new gaze samples were expected, in samples per second. The "
        "session polls the tracker once per frame, so give the lower of the display's refresh "
        "rate and the rate at which the tracker delivers new samples. Without it, an EyeLink "
        "or NullTracker session expects one sample for each frame recorded with a passage, "
        "and for other trackers the report's sample_loss is null",
    )
    export.add_argument(
        "--include-start-time",
        action="store_true",
        help="also export the date and time at which the session started, which can "
        "identify the participant",
    )
    export.add_argument(
        "--recover",
        action="store_true",
        help="if the log fails verification, write the records before the damage and exit "
        "with status 3, or with status 1 when no record verifies",
    )
    export.add_argument("--force", action="store_true", help="replace files that already exist")
    export.set_defaults(run=_cmd_export)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``readsync`` command and return its exit status.

    Parameters
    ----------
    argv:
        The arguments that follow the command's name, or ``None`` for those
        in ``sys.argv``.

    Raises
    ------
    SystemExit
        With status 2 when the parser finds a usage error, such as a missing
        option, and with status 0 after ``--help`` or ``--version``.
    """
    args = _parser().parse_args(argv)
    try:
        status: int = args.run(args)
    except _UsageError as exc:
        print(f"readsync: error: {exc}", file=sys.stderr)
        return _USAGE
    except OSError as exc:
        # Reading the log can fail as reading any file can, for example on its
        # permissions, and the error names the file where it can.
        where = "" if exc.filename is None else f"{exc.filename}: "
        print(f"readsync: error: {where}{exc.strerror or exc}", file=sys.stderr)
        return _USAGE
    return status
