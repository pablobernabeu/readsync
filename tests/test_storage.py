"""Tests for the encrypted, tamper-evident event log."""

from __future__ import annotations

from pathlib import Path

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


def test_the_error_names_the_altered_record(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    key = new_data_key()
    path = tmp_path / "events.log"
    log = EventLog(path, key=key)
    for index in range(3):
        log.append({"type": "gaze", "t": float(index)})
    lines = path.read_bytes().splitlines()
    middle = len(lines[1]) // 2
    swapped = b"B" if lines[1][middle : middle + 1] == b"A" else b"A"
    lines[1] = lines[1][:middle] + swapped + lines[1][middle + 1 :]
    path.write_bytes(b"\n".join(lines) + b"\n")
    with pytest.raises(DecryptionError, match="record 1 could not be read") as opened:
        EventLog(path, key=key)
    with pytest.raises(DecryptionError, match="record 1 could not be read"):
        log.events()
    assert "key" not in str(opened.value)
    assert recover_events(path, key=key)[1] == str(opened.value)


def test_a_wrong_key_is_named_as_a_possible_cause(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    path = tmp_path / "events.log"
    EventLog(path, key=new_data_key()).append({"type": "a"})
    with pytest.raises(DecryptionError, match="record 0 .* the key may be wrong"):
        EventLog(path, key=new_data_key())
    events, problem = recover_events(path, key=new_data_key())
    assert events == []
    assert problem is not None and "the key may be wrong" in problem


def test_changes_that_leave_the_content_alone_go_unreported(tmp_path: Path) -> None:
    # SECURITY.md states this limit of the check.
    key = new_data_key()
    path = tmp_path / "events.log"
    log = EventLog(path, key=key)
    log.append({"type": "a"})
    log.append({"type": "b"})
    events, head = log.events(), log.head
    first, second = path.read_bytes().splitlines()
    path.write_bytes(first[:20] + b" " + first[20:] + b"\n\n  " + second + b" \n")
    reopened = EventLog(path, key=key)
    assert reopened.events() == events
    assert reopened.head == head


def test_a_change_to_the_unused_base64_bits_goes_unreported(tmp_path: Path) -> None:
    # SECURITY.md states this limit of the check.
    alphabet = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    key = new_data_key()
    path = tmp_path / "events.log"
    log = EventLog(path, key=key)
    # The three lengths differ by one cipher block, so one record ends in '=='.
    for length in (0, 16, 32):
        log.append({"type": "note", "text": "x" * length})
    events, head = log.events(), log.head
    lines = path.read_bytes().splitlines()
    index = next(i for i, line in enumerate(lines) if line.endswith(b"=="))
    last = alphabet.index(lines[index][-3:-2])
    assert last % 16 == 0  # the last four bits of this character carry no data
    lines[index] = lines[index][:-3] + alphabet[last + 1 : last + 2] + b"=="
    path.write_bytes(b"\n".join(lines) + b"\n")
    reopened = EventLog(path, key=key)
    assert reopened.events() == events
    assert reopened.head == head


def test_a_malformed_key_gives_a_readable_problem(tmp_path: Path) -> None:
    from readsync.storage import recover_events

    path = tmp_path / "events.log"
    EventLog(path, key=new_data_key()).append({"type": "a"})
    events, problem = recover_events(path, key=b"short")
    assert events == []
    assert problem is not None and problem.endswith("bytes, so the key may be wrong")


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
