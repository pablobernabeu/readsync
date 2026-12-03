"""Tests for the encrypted, tamper-evident event log."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from readsync.security import DecryptionError, new_data_key
from readsync.storage import EventLog, IntegrityError


def test_append_and_read_round_trip(tmp_path: Path) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "events.log", key=key)
    log.append({"type": "passage_onset", "passage": "p1"})
    log.append({"type": "gaze", "t": 0.1, "x": 120.0, "y": 540.0})
    events = log.events()
    assert [e["type"] for e in events] == ["passage_onset", "gaze"]
    assert len(log) == 2


def test_file_is_encrypted_at_rest(tmp_path: Path) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "events.log", key=key)
    log.append({"type": "note", "secret": "participant-said-hello"})
    raw = (tmp_path / "events.log").read_bytes()
    assert b"participant-said-hello" not in raw


def test_reopening_resumes_chain(tmp_path: Path) -> None:
    key = new_data_key()
    path = tmp_path / "events.log"
    EventLog(path, key=key).append({"type": "a"})
    log2 = EventLog(path, key=key)  # re-scans and verifies the existing file
    log2.append({"type": "b"})
    assert [e["type"] for e in log2.events()] == ["a", "b"]


def test_tampering_with_a_record_is_detected(tmp_path: Path) -> None:
    key = new_data_key()
    path = tmp_path / "events.log"
    log = EventLog(path, key=key)
    log.append({"type": "a"})
    log.append({"type": "b"})
    lines = path.read_bytes().splitlines()
    flipped = bytearray(lines[0])
    middle = len(flipped) // 2  # a ciphertext character, never base64 padding
    flipped[middle] = ord("A") if flipped[middle] != ord("A") else ord("B")
    path.write_bytes(b"\n".join([bytes(flipped), lines[1]]) + b"\n")
    with pytest.raises((DecryptionError, IntegrityError)):
        EventLog(path, key=key).events()


def test_deleting_a_record_is_detected(tmp_path: Path) -> None:
    key = new_data_key()
    path = tmp_path / "events.log"
    log = EventLog(path, key=key)
    log.append({"type": "a"})
    log.append({"type": "b"})
    lines = path.read_bytes().splitlines()
    path.write_bytes(lines[1] + b"\n")  # drop the first record
    with pytest.raises(IntegrityError):
        EventLog(path, key=key).events()


def test_a_torn_final_write_is_recovered_up_to_the_damage(tmp_path: Path) -> None:
    from readsync.security import DecryptionError
    from readsync.storage import recover_events

    key = new_data_key()
    path = tmp_path / "s.log"
    log = EventLog(path, key=key)
    for index in range(3):
        log.append({"type": "gaze", "t": float(index)})
    log.sync()
    with path.open("ab") as fh:
        fh.write(b"gAAAAABpartial-token-without-newline\x00\x00")
    with pytest.raises(DecryptionError):
        EventLog(path, key=key)
    events, problem = recover_events(path, key=key)
    assert [e["t"] for e in events] == [0.0, 1.0, 2.0]
    assert problem is not None and "record 3" in problem


def test_recover_events_reports_a_clean_log_and_the_head_counts_records(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    log.append({"type": "session_start"})
    log.append({"type": "session_end"})
    assert recover_events(log.path, key=key) == (log.events(), None)
    count, chain = log.head
    assert count == 2 and len(chain) == 64
    assert EventLog(log.path, key=key).head == log.head


def test_a_key_that_fernet_cannot_use_is_refused_when_the_log_is_opened(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "s.log"
    # Raw random bytes, as os.urandom(32) gives, are not a Fernet key.
    with pytest.raises(ValueError, match="new_data_key"):
        EventLog(path, key=bytes(range(32)))
    # None stands for a key that was never loaded.
    with pytest.raises(TypeError):
        EventLog(path, key=None)  # type: ignore[arg-type]
    assert not path.parent.exists()  # refused before anything was created


def test_recovery_reports_a_key_that_fernet_cannot_use(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    log = EventLog(tmp_path / "s.log", key=new_data_key())
    log.append({"type": "a"})
    # The error names the key, so the log does not look damaged.
    with pytest.raises(ValueError, match="new_data_key"):
        recover_events(log.path, key=bytes(range(32)))


def test_an_unterminated_last_record_survives_the_next_append(tmp_path: Path) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    for index in range(3):
        log.append({"type": "gaze", "i": index})
    log.path.write_bytes(log.path.read_bytes()[:-1])  # the crash took the last newline
    reopened = EventLog(log.path, key=key)
    reopened.append({"type": "gaze", "i": 3})
    assert [e["i"] for e in reopened.events()] == [0, 1, 2, 3]
    assert EventLog(log.path, key=key).head == reopened.head


def test_a_log_file_left_empty_opens_and_takes_records(tmp_path: Path) -> None:
    path = tmp_path / "s.log"
    path.touch()  # a first append that failed after opening the file leaves it empty
    log = EventLog(path, key=new_data_key())
    log.append({"type": "a"})
    assert path.read_bytes().count(b"\n") == 1
    assert [e["type"] for e in log.events()] == ["a"]


def _fail_writes(monkeypatch: pytest.MonkeyPatch, *, keep: float, error: BaseException) -> None:
    """Make each write to a file opened through ``Path.open`` store the share
    ``keep`` of its data and then raise ``error``."""
    real_open = Path.open

    class _FailingFile:
        def __init__(self, fh: Any) -> None:
            self._fh = fh

        def __enter__(self) -> _FailingFile:
            return self

        def __exit__(self, *exc_info: object) -> None:
            self._fh.close()  # flushes what was written

        def write(self, data: bytes) -> int:
            self._fh.write(data[: int(len(data) * keep)])
            raise error

    monkeypatch.setattr(Path, "open", lambda self, *a, **k: _FailingFile(real_open(self, *a, **k)))


def test_a_record_after_a_failed_write_starts_on_a_new_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    log.append({"type": "a"})
    # Half of the line reaches the file before the disk is full.
    _fail_writes(monkeypatch, keep=0.5, error=OSError("No space left on device"))
    with pytest.raises(OSError):
        log.append({"type": "b"})
    monkeypatch.undo()
    log.append({"type": "c"})
    lines = log.path.read_bytes().splitlines()
    assert len(lines) == 3  # the torn record keeps a line of its own
    # Removing that line repairs the log, because the torn record never joined the chain.
    log.path.write_bytes(b"\n".join([lines[0], lines[2]]) + b"\n")
    assert [e["type"] for e in EventLog(log.path, key=key).events()] == ["a", "c"]


def test_a_record_written_in_full_before_an_interrupt_stays_in_the_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = new_data_key()
    log = EventLog(tmp_path / "s.log", key=key)
    log.append({"type": "a"})
    # Python raises a pending KeyboardInterrupt as soon as the write call
    # returns, and closing the file then flushes the whole line.
    _fail_writes(monkeypatch, keep=1.0, error=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        log.append({"type": "b"})
    monkeypatch.undo()
    log.append({"type": "session_end"})  # as the session does when it stops
    assert [e["type"] for e in EventLog(log.path, key=key).events()] == ["a", "b", "session_end"]


def test_a_record_spliced_in_from_another_log_breaks_the_chain(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    key = new_data_key()  # one data key for several sessions, as in the README
    first, second = EventLog(tmp_path / "a.log", key=key), EventLog(tmp_path / "b.log", key=key)
    for log in (first, second):
        for index in range(3):
            log.append({"type": "gaze", "t": float(index), "log": log.path.stem})
    lines_a = first.path.read_bytes().splitlines()
    lines_b = second.path.read_bytes().splitlines()
    # The spliced record has the right sequence number, so only its link fails.
    first.path.write_bytes(b"\n".join([lines_a[0], lines_b[1], lines_a[2]]) + b"\n")
    with pytest.raises(IntegrityError):
        first.events()
    with pytest.raises(IntegrityError):
        EventLog(first.path, key=key)  # reopening to append verifies the chain too
    events, problem = recover_events(first.path, key=key)
    assert [e["log"] for e in events] == ["a"] and problem == "chain broken at record 1"
