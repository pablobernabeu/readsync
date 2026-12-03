"""Tests for the readsync command."""

from __future__ import annotations

import errno
import importlib
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pytest

from readsync import __version__, cli
from readsync.cli import main
from readsync.export import events_to_csv, log_to_csv
from readsync.quality import log_quality, quality_to_json
from readsync.security import DecryptionError, encrypt, read_key_file
from readsync.session import HeadlessPresenter, ReadingSession, SessionResult
from readsync.storage import EventLog, recover_events
from readsync.text import FixedWidthLayout, Passage
from readsync.trackers import NullTracker

posix_only = pytest.mark.skipif(os.name != "posix", reason="Windows has no POSIX permissions")


@dataclass
class _Session:
    key_file: Path
    log: Path
    result: SessionResult

    @property
    def head(self) -> str:
        count, chain = self.result.log_head
        return f"{count}:{chain}"

    def lines(self) -> list[bytes]:
        return self.log.read_bytes().splitlines()

    def write_lines(self, lines: list[bytes], name: str) -> Path:
        path = self.log.with_name(name)
        path.write_bytes(b"\n".join(lines) + b"\n")
        return path


@pytest.fixture
def session(tmp_path: Path) -> _Session:
    """A log written by a headless session, under a key that keygen wrote."""
    key_file = tmp_path / "keys" / "study.key"
    key_file.parent.mkdir()
    assert main(["keygen", str(key_file)]) == 0
    log = EventLog(tmp_path / "data" / "s1.log", key=read_key_file(key_file))
    result = ReadingSession(
        participant="3f2a9c1d0b7e6a54",
        tracker=NullTracker(),
        presenter=HeadlessPresenter(seconds_per_passage=0.5),
        log=log,
        layout=FixedWidthLayout(y0=520),
    ).run([Passage(id="p1", text="The cat sat on the mat."), Passage(id="p2", text="A dog ran.")])
    return _Session(key_file=key_file, log=log.path, result=result)


@pytest.fixture
def lax_umask() -> Iterator[None]:
    """A umask that lets other users read new files, as many systems set."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


def _verify(session: _Session, *extra: str, log: Path | None = None) -> int:
    return main(["verify", str(log or session.log), "--key-file", str(session.key_file), *extra])


def _export(session: _Session, *extra: str, log: Path | None = None) -> int:
    return main(["export", str(log or session.log), "--key-file", str(session.key_file), *extra])


def _altered(line: bytes) -> bytes:
    """``line`` with one base64 character in its middle changed to another."""
    changed = bytearray(line)
    middle = len(changed) // 2
    changed[middle] = ord("A") if changed[middle] != ord("A") else ord("B")
    return bytes(changed)


def _snapshot(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(path.relative_to(folder)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


# keygen


@posix_only
def test_keygen_writes_a_key_that_only_its_owner_can_read(
    tmp_path: Path, lax_umask: None
) -> None:
    key_file = tmp_path / "study.key"
    assert main(["keygen", str(key_file)]) == 0
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    EventLog(tmp_path / "s.log", key=read_key_file(key_file)).append({"type": "probe"})


def test_keygen_never_replaces_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key_file = tmp_path / "study.key"
    assert main(["keygen", str(key_file)]) == 0
    first = key_file.read_bytes()
    capsys.readouterr()
    assert main(["keygen", str(key_file)]) == 2
    assert key_file.read_bytes() == first
    assert capsys.readouterr().err == (
        f"readsync: error: {key_file} already exists, and keygen never replaces a file, since "
        "replacing a key would leave the logs encrypted with it unreadable. Choose another "
        "name.\n"
    )


def test_keygen_refuses_a_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["keygen", str(tmp_path)]) == 2
    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr().err == (
        f"readsync: error: {tmp_path} is a folder. Give the path of the key file to create.\n"
    )


def test_keygen_never_prints_the_key(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key_file = tmp_path / "study.key"
    assert main(["keygen", str(key_file)]) == 0
    printed = capsys.readouterr()
    assert read_key_file(key_file).decode() not in printed.out + printed.err


def test_keygen_refuses_a_missing_folder_and_creates_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "keys"
    assert main(["keygen", str(folder / "study.key")]) == 2
    assert not folder.exists()
    err = capsys.readouterr().err
    assert err.startswith(f"readsync: error: {folder} does not exist.")
    assert err.count("\n") == 1


# verify


def test_verify_reports_the_head_that_the_session_returned(
    session: _Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _verify(session) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"log: {session.log}",
        f"records: {session.result.log_head[0]}",
        f"head: {session.head}",
        "participant: 3f2a9c1d0b7e6a54",
        f"session: {session.result.session_id}",
        "status: completed",
    ]


def test_verify_accepts_the_head_stored_at_the_end_of_the_session(
    session: _Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _verify(session, "--head", f" {session.head.upper()}\n") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "stored head: matches"


def test_a_log_cut_short_verifies_but_does_not_end_at_the_stored_head(
    session: _Session, capsys: pytest.CaptureFixture[str]
) -> None:
    cut = session.write_lines(session.lines()[:-1], "cut.log")  # without session_end
    assert _verify(session, log=cut) == 0
    assert "status: none (the log does not end with a session_end event" in capsys.readouterr().out
    assert _verify(session, "--head", session.head, log=cut) == 1
    printed = capsys.readouterr()
    assert printed.out.splitlines()[-1] == "stored head: does not match"
    assert "so records were removed from its end, or it is another log" in printed.err


def test_verify_reports_the_session_that_ends_the_log(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # readsync 0.1.0 appended each session to the log it was given, without a
    # session identifier or a status, so a session that ended can be followed
    # by one that never finished.
    log = EventLog(tmp_path / "data" / "two.log", key=read_key_file(session.key_file))
    for event in (
        {"type": "session_start", "participant": "p1"},
        {"type": "session_end", "participant": "p1"},
        {"type": "session_start", "participant": "p2"},
        {"type": "passage_onset", "t": 0.0, "passage": "a"},
    ):
        log.append(event)
    assert _verify(session, log=log.path) == 0
    assert capsys.readouterr().out.splitlines()[3:] == [
        "participant: p2",
        "session: none",
        "status: none (the log does not end with a session_end event, so the session did "
        "not finish or the log lost its last records)",
    ]


def test_verify_says_that_a_log_from_0_1_0_records_no_status(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = EventLog(tmp_path / "data" / "old.log", key=read_key_file(session.key_file))
    for event in (
        {"type": "session_start", "participant": "p1"},
        {"type": "passage_onset", "t": 0.0, "passage": "a"},
        {"type": "passage_offset", "t": 0.5, "passage": "a"},
        {"type": "session_end", "participant": "p1"},
    ):
        log.append(event)
    assert _verify(session, log=log.path) == 0
    assert capsys.readouterr().out.splitlines()[3:] == [
        "participant: p1",
        "session: none",
        "status: unknown (the session_end event that ends the log records no status, as in "
        "a log from readsync 0.1.0)",
    ]


@pytest.mark.parametrize(
    ("change", "explanation"),
    [
        ("fewer", "so records were added after the head was stored, or it is another log"),
        ("hash", "so it is another log, or someone who holds the key rewrote it"),
    ],
)
def test_verify_says_how_the_log_differs_from_the_stored_head(
    session: _Session, capsys: pytest.CaptureFixture[str], change: str, explanation: str
) -> None:
    count, chain = session.result.log_head
    stored = f"{count - 1}:{chain}" if change == "fewer" else f"{count}:{'0' * 64}"
    assert _verify(session, "--head", stored) == 1
    assert explanation in capsys.readouterr().err


@pytest.mark.parametrize(
    ("record", "before"),
    [(1, "The record before it verifies."), (30, "The 30 records before it verify.")],
)
def test_verify_fails_on_an_altered_record(
    session: _Session, capsys: pytest.CaptureFixture[str], record: int, before: str
) -> None:
    lines = session.lines()
    lines[record] = _altered(lines[record])
    assert _verify(session, log=session.write_lines(lines, "altered.log")) == 1
    assert capsys.readouterr().err.endswith(
        f"record {record} cannot be decrypted, so it was altered or damaged. {before}\n"
    )


def test_verify_fails_on_reordered_records(
    session: _Session, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = session.lines()
    lines[20], lines[21] = lines[21], lines[20]
    assert _verify(session, log=session.write_lines(lines, "reordered.log")) == 1
    assert (
        "the hash chain breaks at record 20, so records were removed, reordered or inserted"
        in capsys.readouterr().err
    )


def test_verify_with_another_key_says_the_key_may_be_wrong(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = tmp_path / "keys" / "other.key"
    assert main(["keygen", str(other)]) == 0
    capsys.readouterr()
    assert main(["verify", str(session.log), "--key-file", str(other)]) == 1
    assert capsys.readouterr().err == (
        f"readsync: {session.log} failed verification: record 0 cannot be decrypted, so the "
        "key is wrong, the first record is damaged or the file is not a readsync log.\n"
    )


@pytest.mark.parametrize(
    ("record", "plaintext", "damage"),
    [
        (
            5,
            b"not json",
            "record 5 decrypts under the key but is not a record of a readsync log, so "
            "someone who holds the key altered the log. The 5 records before it verify.",
        ),
        (
            0,
            b"not json",
            "record 0 decrypts under the key but is not a record of a readsync log, so the "
            "file is not a readsync log, or someone who holds the key altered it.",
        ),
        (
            5,
            b"[1, 2]",
            "a record decrypts under the key but is not a record of a readsync log, so the "
            "file is not a readsync log, or someone who holds the key altered it.",
        ),
    ],
)
def test_verify_fails_on_a_record_that_decrypts_but_is_not_a_log_record(
    session: _Session,
    capsys: pytest.CaptureFixture[str],
    record: int,
    plaintext: bytes,
    damage: str,
) -> None:
    lines = session.lines()
    lines[record] = encrypt(plaintext, read_key_file(session.key_file))
    foreign = session.write_lines(lines, "foreign.log")
    assert _verify(session, log=foreign) == 1
    assert capsys.readouterr().err == f"readsync: {foreign} failed verification: {damage}\n"


def test_verify_writes_nothing(session: _Session, tmp_path: Path) -> None:
    before = _snapshot(tmp_path)
    assert _verify(session, "--head", session.head) == 0
    assert _snapshot(tmp_path) == before


def test_verify_reports_a_log_that_changed_while_it_was_read(
    session: _Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The first reading fails as if a session were writing a record at that
    # moment, and the second reading finds the log whole.
    def unreadable(path: Path, *, key: bytes) -> EventLog:
        raise DecryptionError("ciphertext failed authentication")

    monkeypatch.setattr(cli, "EventLog", unreadable)
    assert _verify(session) == 2
    assert f"{session.log} changed while it was read" in capsys.readouterr().err


@pytest.mark.parametrize(
    "head",
    [
        "69",
        "69:abc",
        f"x:{'0' * 64}",
        f"-1:{'0' * 64}",
        f":{'0' * 64}",
        f"69:{'0' * 64}0",
        f"69:{'0' * 64}Z",
    ],
)
def test_verify_refuses_a_head_not_written_as_count_and_hash(
    session: _Session, capsys: pytest.CaptureFixture[str], head: str
) -> None:
    with pytest.raises(SystemExit) as exited:
        _verify(session, f"--head={head}")
    assert exited.value.code == 2
    assert "Write it as COUNT:HASH" in capsys.readouterr().err


# the log and the key


@pytest.mark.parametrize("command", ["verify", "export"])
def test_a_log_that_is_not_a_file_is_refused_and_nothing_is_created(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    missing = tmp_path / "typo" / "s1.log"
    out = tmp_path / "export" / "s1.csv"
    args = ["--key-file", str(session.key_file), "--events", str(out)]
    args = args if command == "export" else args[:2]
    assert main([command, str(missing), *args]) == 2
    assert f"{missing} does not exist" in capsys.readouterr().err
    assert not missing.parent.exists() and not out.parent.exists()
    assert main([command, str(session.log.parent), *args]) == 2
    assert f"{session.log.parent} is not a file" in capsys.readouterr().err


def test_a_log_that_cannot_be_read_is_reported_in_one_line(
    session: _Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # EventLog meets this error when it opens a log that the user may not
    # read. Permissions do not stop root, who may run the suite, so the test
    # raises it.
    def unreadable(path: Path, *, key: bytes) -> EventLog:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))

    monkeypatch.setattr(cli, "EventLog", unreadable)
    assert _verify(session) == 2
    assert capsys.readouterr().err == (
        f"readsync: error: {session.log}: {os.strerror(errno.EACCES)}\n"
    )


def test_the_key_can_come_from_standard_input(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    piped = io.TextIOWrapper(io.BytesIO(session.key_file.read_bytes()))
    monkeypatch.setattr(sys, "stdin", piped)
    assert main(["verify", str(session.log), "--key-file", "-"]) == 0


def test_a_closed_standard_input_is_reported_as_a_usage_error(
    session: _Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", None)  # as Python sets it when the input is closed
    assert main(["verify", str(session.log), "--key-file", "-"]) == 2
    assert capsys.readouterr().err == (
        "readsync: error: --key-file - reads the key from standard input, which is closed "
        "here. Pipe the key in, or give the path of the key file.\n"
    )


def test_a_terminal_on_standard_input_is_not_read(
    session: _Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Terminal(io.TextIOWrapper):
        def isatty(self) -> bool:
            return True

    typed = io.BytesIO(session.key_file.read_bytes())
    monkeypatch.setattr(sys, "stdin", Terminal(typed))
    assert main(["verify", str(session.log), "--key-file", "-"]) == 2
    assert typed.tell() == 0
    assert "which is a terminal here" in capsys.readouterr().err


def test_standard_input_without_a_key_is_refused_without_showing_it(
    session: _Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    piped = io.TextIOWrapper(io.BytesIO(b"not-a-key-SECRETISH\n"))
    monkeypatch.setattr(sys, "stdin", piped)
    assert main(["verify", str(session.log), "--key-file", "-"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("readsync: error: standard input does not hold a key")
    assert "SECRETISH" not in err


@pytest.mark.parametrize(("before", "after", "status"), [(b"\n", b"", 0), (b"", b"more\n", 2)])
def test_the_key_is_all_of_standard_input(
    session: _Session, monkeypatch: pytest.MonkeyPatch, before: bytes, after: bytes, status: int
) -> None:
    piped = io.TextIOWrapper(io.BytesIO(before + session.key_file.read_bytes() + after))
    monkeypatch.setattr(sys, "stdin", piped)
    assert main(["verify", str(session.log), "--key-file", "-"]) == status


def test_a_file_without_a_key_is_refused_without_showing_it(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "keys" / "bad.key"
    bad.write_text("not-a-key-SECRETISH\n", encoding="utf-8")
    assert main(["verify", str(session.log), "--key-file", str(bad)]) == 2
    err = capsys.readouterr().err
    assert f"{bad} does not hold a key" in err and "SECRETISH" not in err


def test_a_missing_key_file_is_named(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    absent = tmp_path / "keys" / "absent.key"
    assert main(["verify", str(session.log), "--key-file", str(absent)]) == 2
    assert f"cannot read the key file {absent}" in capsys.readouterr().err


@posix_only
@pytest.mark.parametrize("action", ["default", "ignore", "error"])
def test_a_key_file_others_can_read_draws_a_one_line_warning(
    session: _Session,
    capsys: pytest.CaptureFixture[str],
    action: Literal["default", "ignore", "error"],
) -> None:
    session.key_file.chmod(0o640)
    # The warning is printed whatever the filters, which PYTHONWARNINGS can set.
    with warnings.catch_warnings():
        warnings.simplefilter(action)
        assert _verify(session) == 0
    assert capsys.readouterr().err == (
        f"readsync: warning: {session.key_file} can be read or changed by users other "
        "than its owner (-rw-r-----). Restrict it to its owner, for example with chmod 600.\n"
    )


@pytest.mark.parametrize(
    "args",
    [
        ["verify", "LOG", "--key", "KEY"],
        ["export", "LOG", "--key", "KEY", "--events", "OUT"],
        ["export", "LOG", "--key-file", "KEY", "--ev", "OUT"],
    ],
)
def test_no_option_may_be_abbreviated(session: _Session, tmp_path: Path, args: list[str]) -> None:
    named = {"LOG": str(session.log), "KEY": str(session.key_file), "OUT": str(tmp_path / "s1.csv")}
    with pytest.raises(SystemExit) as exited:
        main([named.get(arg, arg) for arg in args])
    assert exited.value.code == 2
    assert not (tmp_path / "s1.csv").exists()


# export


@pytest.mark.parametrize(("typed", "rate"), [("60", 60), ("60.0", 60.0)])
def test_export_writes_the_same_files_as_the_python_functions(
    session: _Session, tmp_path: Path, typed: str, rate: float
) -> None:
    out, quality = tmp_path / "export" / "s1.csv", tmp_path / "export" / "s1.quality.json"
    args = ["--events", str(out), "--quality", str(quality), "--expected-rate-hz", typed]
    assert _export(session, *args) == 0
    log = EventLog(session.log, key=read_key_file(session.key_file))
    expected = tmp_path / "expected"
    assert out.read_bytes() == log_to_csv(log, expected / "s1.csv").read_bytes()
    report = log_quality(log, expected_rate_hz=rate)
    assert quality.read_bytes() == quality_to_json(report, expected / "q.json").read_bytes()
    assert "started_utc" not in out.read_text(encoding="utf-8").splitlines()[0]


def test_export_includes_the_start_time_only_when_asked(session: _Session, tmp_path: Path) -> None:
    out = tmp_path / "s1.csv"
    assert _export(session, "--events", str(out), "--include-start-time") == 0
    log = EventLog(session.log, key=read_key_file(session.key_file))
    expected = log_to_csv(log, tmp_path / "expected.csv", include_start_time=True)
    assert out.read_bytes() == expected.read_bytes()
    assert "started_utc" in out.read_text(encoding="utf-8").splitlines()[0]


@posix_only
def test_exports_are_readable_by_their_owner_only(
    session: _Session, tmp_path: Path, lax_umask: None
) -> None:
    out, quality = tmp_path / "s1.csv", tmp_path / "s1.quality.json"
    quality.write_text("{}", encoding="utf-8")
    quality.chmod(0o644)
    assert _export(session, "--events", str(out), "--quality", str(quality), "--force") == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert stat.S_IMODE(quality.stat().st_mode) == 0o600


@posix_only
def test_an_export_is_private_when_it_appears(
    session: _Session, tmp_path: Path, lax_umask: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes: list[int] = []
    replace = os.replace

    def recording_replace(source: Path, target: Path) -> None:
        modes.append(stat.S_IMODE(os.stat(source).st_mode))
        replace(source, target)

    monkeypatch.setattr(os, "replace", recording_replace)
    assert _export(session, "--events", str(tmp_path / "s1.csv")) == 0
    assert modes == [0o600]


def test_export_does_not_need_the_system_temporary_folder(
    session: _Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A temporary folder on another file system would make the move fail.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-such-folder"))
    assert _export(session, "--events", str(tmp_path / "s1.csv")) == 0


def test_export_replaces_a_file_only_with_force(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "s1.csv"
    out.write_text("earlier export", encoding="utf-8")
    assert _export(session, "--events", str(out)) == 2
    assert out.read_text(encoding="utf-8") == "earlier export"
    assert f"{out} already exists. Pass --force to replace it." in capsys.readouterr().err
    assert _export(session, "--events", str(out), "--force") == 0
    assert out.read_text(encoding="utf-8").startswith("type,")


def test_export_leaves_a_file_that_appeared_while_it_was_written(
    session: _Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "s1.csv"

    def another_writer_too(events: Any, path: Path, *, include_start_time: bool = False) -> Path:
        out.write_text("another export", encoding="utf-8")
        return events_to_csv(events, path, include_start_time=include_start_time)

    monkeypatch.setattr(cli, "events_to_csv", another_writer_too)
    assert _export(session, "--events", str(out)) == 2
    assert out.read_text(encoding="utf-8") == "another export"
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith(".")] == []
    assert capsys.readouterr().err == (
        f"readsync: error: {out} already exists. Pass --force to replace it.\n"
    )


@pytest.mark.parametrize("moved", [False, True])
def test_an_interrupted_move_removes_only_the_empty_file_that_claimed_the_name(
    session: _Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    out = tmp_path / "s1.csv"
    replace = os.replace

    def interrupted(source: Path, target: Path) -> None:
        if moved:
            replace(source, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _export(session, "--events", str(out))
    assert out.exists() == moved


def test_an_existing_output_is_refused_before_the_log_is_read(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = session.lines()
    lines[1] = _altered(lines[1])
    damaged = session.write_lines(lines, "damaged.log")
    out = tmp_path / "s1.csv"
    out.write_text("earlier export", encoding="utf-8")
    assert _export(session, "--events", str(out), log=damaged) == 2
    assert f"{out} already exists" in capsys.readouterr().err


def test_export_writes_nothing_when_one_output_exists(session: _Session, tmp_path: Path) -> None:
    out, quality = tmp_path / "s1.csv", tmp_path / "s1.quality.json"
    quality.write_text("{}", encoding="utf-8")
    assert _export(session, "--events", str(out), "--quality", str(quality)) == 2
    assert not out.exists()


def test_export_never_replaces_its_log_or_key(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log, key = session.log.read_bytes(), session.key_file.read_bytes()
    assert _export(session, "--events", str(session.log), "--force") == 2
    indirect = session.key_file.parent / ".." / "keys" / session.key_file.name
    assert _export(session, "--events", str(tmp_path / "a.csv"), "--quality", str(indirect)) == 2
    assert (session.log.read_bytes(), session.key_file.read_bytes()) == (log, key)
    assert capsys.readouterr().err.count("an export never replaces its log or its key") == 2


def test_export_never_replaces_a_key_read_from_standard_input(
    session: _Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key = session.key_file.read_bytes()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(key)))
    outputs = ["--events", str(tmp_path / "s1.csv"), "--quality", str(session.key_file)]
    assert main(["export", str(session.log), "--key-file", "-", *outputs, "--force"]) == 2
    assert session.key_file.read_bytes() == key
    assert capsys.readouterr().err == (
        f"readsync: error: {session.key_file} holds a key, and an export never replaces a "
        "key. Give another path for the output.\n"
    )


def test_an_output_under_a_file_is_refused_before_anything_is_written(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, not_a_folder = tmp_path / "s1.csv", tmp_path / "export"
    not_a_folder.write_text("a file", encoding="utf-8")
    quality = not_a_folder / "q.json"
    assert _export(session, "--events", str(out), "--quality", str(quality), "--force") == 2
    assert not out.exists()
    assert capsys.readouterr().err == (
        f"readsync: error: {not_a_folder} is not a folder, so {quality} cannot be written. "
        "Give another path for the output.\n"
    )


@pytest.mark.parametrize("out", ["-", "keys/"])
def test_keygen_refuses_a_path_that_names_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], out: str
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exited:
        main(["keygen", out])
    assert exited.value.code == 2
    assert f"{out!r} is not the path of a file." in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "outputs",
    [["--events", "-"], ["--events", "export/"], ["--events", "s1.csv", "--quality", "-"]],
)
def test_export_refuses_a_path_that_names_no_file(
    session: _Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outputs: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    with pytest.raises(SystemExit) as exited:
        _export(session, *outputs)
    assert exited.value.code == 2
    assert f"{outputs[-1]!r} is not the path of a file." in capsys.readouterr().err
    assert sorted(tmp_path.rglob("*")) == before


def test_export_refuses_one_file_for_both_outputs(session: _Session, tmp_path: Path) -> None:
    out, again = tmp_path / "s1.csv", tmp_path / "sub" / ".." / "s1.csv"
    assert _export(session, "--events", str(out), "--quality", str(again)) == 2
    assert not out.exists()


def test_export_refuses_a_folder_as_an_output(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _export(session, "--events", str(tmp_path), "--force") == 2
    assert f"{tmp_path} is a folder" in capsys.readouterr().err


def test_a_damaged_log_is_exported_only_with_recover(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    torn = session.write_lines([*session.lines(), b"gAAAAABtorn"], "torn.log")
    out = tmp_path / "s1.csv"
    assert _export(session, "--events", str(out), log=torn) == 1
    assert not out.exists()
    assert "Pass --recover to export the records before the damage." in capsys.readouterr().err
    assert _export(session, "--events", str(out), "--recover", log=torn) == 3
    recovered, _ = recover_events(torn, key=read_key_file(session.key_file))
    assert len(recovered) == session.result.log_head[0]
    assert out.read_bytes() == events_to_csv(recovered, tmp_path / "expected.csv").read_bytes()


def test_recover_exports_the_records_before_one_that_is_not_a_log_record(
    session: _Session, tmp_path: Path
) -> None:
    key = read_key_file(session.key_file)
    lines = session.lines()
    lines[5] = encrypt(b"not json", key)
    out = tmp_path / "s1.csv"
    foreign = session.write_lines(lines, "foreign.log")
    assert _export(session, "--events", str(out), "--recover", log=foreign) == 3
    kept = EventLog(session.log, key=key).events()[:5]
    assert out.read_bytes() == events_to_csv(kept, tmp_path / "expected.csv").read_bytes()


def test_recover_exports_a_log_that_verifies_in_full(session: _Session, tmp_path: Path) -> None:
    out = tmp_path / "s1.csv"
    assert _export(session, "--events", str(out), "--recover") == 0
    log = EventLog(session.log, key=read_key_file(session.key_file))
    assert out.read_bytes() == log_to_csv(log, tmp_path / "expected.csv").read_bytes()


def test_recover_writes_nothing_when_no_record_verifies(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = tmp_path / "keys" / "other.key"
    assert main(["keygen", str(other)]) == 0
    out = tmp_path / "s1.csv"
    args = ["export", str(session.log), "--key-file", str(other), "--events", str(out)]
    assert main([*args, "--recover"]) == 1
    assert not out.exists()
    assert capsys.readouterr().err.endswith(
        "the first record is damaged or the file is not a readsync log. Nothing was written.\n"
    )


def test_an_expected_rate_needs_the_quality_report(session: _Session, tmp_path: Path) -> None:
    out = tmp_path / "s1.csv"
    assert _export(session, "--events", str(out), "--expected-rate-hz", "60") == 2
    assert not out.exists()


@pytest.mark.parametrize("rate", ["0", "-60", "nan", "inf", "sixty", "1" + "0" * 400])
def test_an_expected_rate_must_be_a_positive_number(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str], rate: str
) -> None:
    args = ["--events", str(tmp_path / "s1.csv"), "--quality", str(tmp_path / "q.json")]
    with pytest.raises(SystemExit) as exited:
        _export(session, *args, "--expected-rate-hz", rate)
    assert exited.value.code == 2
    assert capsys.readouterr().err.endswith(
        f"argument --expected-rate-hz: {rate!r} is not a rate. Give a positive, finite number "
        "of samples per second.\n"
    )


def test_the_rate_help_says_which_rate_to_pass(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["export", "--help"])
    # The help is wrapped to the width of the terminal.
    shown = " ".join(capsys.readouterr().out.split())
    assert (
        "give the lower of the display's refresh rate and the rate at which the tracker "
        "delivers new samples" in shown
    )


def test_a_rate_that_the_samples_exceed_writes_nothing(
    session: _Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, quality = tmp_path / "s1.csv", tmp_path / "q.json"
    args = ["--events", str(out), "--quality", str(quality), "--expected-rate-hz", "10"]
    assert _export(session, *args) == 2
    assert not out.exists() and not quality.exists()
    assert "no quality report can be made" in capsys.readouterr().err


def test_a_failed_write_leaves_no_partial_file_and_keeps_the_old_one(
    session: _Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def full_disk(events: Any, path: Path, *, include_start_time: bool = False) -> Path:
        Path(path).write_text("type,t\nsession_start,", encoding="utf-8")
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(cli, "events_to_csv", full_disk)
    out, kept = tmp_path / "export" / "new.csv", tmp_path / "export" / "kept.csv"
    kept.parent.mkdir()
    kept.write_text("earlier export", encoding="utf-8")
    assert _export(session, "--events", str(out)) == 2
    assert _export(session, "--events", str(kept), "--force") == 2
    assert [path.name for path in kept.parent.iterdir()] == ["kept.csv"]
    assert kept.read_text(encoding="utf-8") == "earlier export"
    assert f"cannot write {out}: {os.strerror(errno.ENOSPC)}" in capsys.readouterr().err


# the command


def test_python_m_readsync_runs_the_command() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "readsync", "--help"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    assert all(command in done.stdout for command in ("keygen", "verify", "export"))


def test_python_m_readsync_returns_the_exit_status(session: _Session) -> None:
    done = subprocess.run(
        [
            sys.executable, "-m", "readsync", "verify", str(session.log),
            "--key-file", str(session.key_file), "--head", f"1:{'0' * 64}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "does not end at the stored head" in done.stderr


def test_the_console_script_runs_main() -> None:
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    table = re.search(
        r'^\[project\.scripts\]\s+readsync\s*=\s*"([^"]+)"',
        pyproject.read_text(encoding="utf-8"),
        re.M,
    )
    assert table is not None
    module, _, name = table.group(1).partition(":")
    assert getattr(importlib.import_module(module), name) is main


def test_the_help_lists_the_exit_statuses(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    shown = capsys.readouterr().out
    for line in (
        "  0  success\n",
        "  1  the log failed verification, or it does not end at the stored head\n",
        "  2  a usage error, or a file that cannot be read or written\n",
        "  3  export --recover wrote the records before the damage in a log\n",
    ):
        assert line in shown


def test_the_command_reports_its_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["--version"])
    assert exited.value.code == 0
    assert capsys.readouterr().out == f"readsync {__version__}\n"


def test_a_command_must_be_named(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main([])
    assert exited.value.code == 2
    assert "the following arguments are required: COMMAND" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("args", "missing"),
    [
        (["verify", "LOG"], "--key-file"),
        (["export", "LOG", "--events", "OUT"], "--key-file"),
        (["export", "LOG", "--key-file", "KEY"], "--events"),
    ],
)
def test_a_missing_option_is_a_usage_error(
    session: _Session,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    missing: str,
) -> None:
    named = {"LOG": str(session.log), "OUT": str(tmp_path / "s1.csv"), "KEY": str(session.key_file)}
    with pytest.raises(SystemExit) as exited:
        main([named.get(arg, arg) for arg in args])
    assert exited.value.code == 2
    assert f"the following arguments are required: {missing}\n" in capsys.readouterr().err
