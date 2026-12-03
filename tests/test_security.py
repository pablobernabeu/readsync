"""Tests for the security guarantees."""

from __future__ import annotations

import contextlib
import errno
import os
import socket
import stat
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import readsync
from readsync.security import (
    DecryptionError,
    NetworkGuard,
    OfflineViolation,
    decrypt,
    encrypt,
    new_data_key,
    pseudonymise,
    read_key_file,
    write_key_file,
)

posix_only = pytest.mark.skipif(os.name != "posix", reason="Windows has no POSIX permissions")


@contextlib.contextmanager
def _refusing_address() -> Iterator[Any]:
    """A loopback address that refuses connections while the test holds it.

    The socket is bound but not listening, so a connection to it is refused,
    and nothing else can take its port meanwhile.
    """
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        yield held.getsockname()


def test_pseudonym_is_stable_and_key_dependent() -> None:
    key_a = new_data_key()
    key_b = new_data_key()
    assert pseudonymise("alice@example.org", key=key_a) == pseudonymise(
        "alice@example.org", key=key_a
    )
    assert pseudonymise("alice@example.org", key=key_a) != pseudonymise(
        "alice@example.org", key=key_b
    )
    assert pseudonymise("alice@example.org", key=key_a) != pseudonymise(
        "bob@example.org", key=key_a
    )


def test_pseudonym_rejects_empty_and_short_key() -> None:
    with pytest.raises(ValueError):
        pseudonymise("", key=new_data_key())
    with pytest.raises(ValueError):
        pseudonymise("x", key=b"too-short")


def test_encrypt_round_trip() -> None:
    key = new_data_key()
    token = encrypt(b"sensitive", key)
    assert token != b"sensitive"
    assert decrypt(token, key) == b"sensitive"


def test_decrypt_detects_tampering() -> None:
    key = new_data_key()
    token = bytearray(encrypt(b"sensitive", key))
    # Change a character in the middle to another valid base64 character. The
    # last character can be padding, which some Python versions ignore.
    middle = len(token) // 2
    token[middle] = ord("A") if token[middle] != ord("A") else ord("B")
    with pytest.raises(DecryptionError):
        decrypt(bytes(token), key)


@pytest.fixture
def lax_umask() -> Iterator[None]:
    """A umask that lets other users read new files, as many systems set."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


@posix_only
def test_write_key_file_creates_a_key_only_its_owner_can_read(
    tmp_path: Path, lax_umask: None
) -> None:
    path = write_key_file(tmp_path / "study.key")
    assert path == tmp_path / "study.key"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_write_key_file_writes_a_key_and_one_newline(tmp_path: Path) -> None:
    held = write_key_file(tmp_path / "study.key").read_bytes()
    key = held.strip()
    assert held == key + b"\n"
    assert decrypt(encrypt(b"sensitive", key), key) == b"sensitive"


def test_the_key_file_functions_are_exported_by_the_package() -> None:
    assert readsync.write_key_file is write_key_file
    assert readsync.read_key_file is read_key_file
    assert {"write_key_file", "read_key_file"} <= set(readsync.__all__)


def test_write_key_file_never_replaces_a_file(tmp_path: Path) -> None:
    path = write_key_file(tmp_path / "study.key")
    first = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_key_file(path)
    assert path.read_bytes() == first


@posix_only
def test_write_key_file_does_not_follow_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, target = tmp_path / "study.key", tmp_path / "elsewhere.key"
    real_open = os.open

    # The link is planted just before the file is created, where a check for a
    # link made before the creation would miss it.
    def planting_open(file: Any, flags: int, mode: int = 0o777, **kwargs: Any) -> int:
        if Path(file) == path and not os.path.lexists(path):
            path.symlink_to(target)
        return real_open(file, flags, mode, **kwargs)

    monkeypatch.setattr(os, "open", planting_open)
    with pytest.raises(FileExistsError):
        write_key_file(path)
    assert not target.exists()


def test_write_key_file_needs_an_existing_folder(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        write_key_file(tmp_path / "keys" / "study.key")
    assert not (tmp_path / "keys").exists()


def test_write_key_file_commits_the_key_to_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "study.key"
    synced: list[bytes] = []  # what the file held at each fsync
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        if os.path.samestat(os.fstat(fd), os.stat(path)):
            synced.append(path.read_bytes())
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    write_key_file(path)
    assert synced and synced[-1] == path.read_bytes()


def test_write_key_file_removes_a_key_that_may_not_have_reached_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_fsync(fd: int) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "fsync", failing_fsync)
    path = tmp_path / "study.key"
    with pytest.raises(OSError) as failed:
        write_key_file(path)
    assert failed.value.errno == errno.EIO
    assert not path.exists()


def test_read_key_file_returns_the_key_without_the_whitespace_around_it(tmp_path: Path) -> None:
    key = new_data_key()
    path = tmp_path / "study.key"
    path.write_bytes(b" \t" + key + b"\r\n\n")
    path.chmod(0o600)
    assert read_key_file(path) == key


@pytest.mark.parametrize("held", [b"", b"not-a-key-SECRETISH\n", new_data_key()[:30] + b"\n"])
def test_read_key_file_refuses_a_file_without_a_key_and_shows_nothing_of_it(
    tmp_path: Path, held: bytes
) -> None:
    path = tmp_path / "study.key"
    path.write_bytes(held)
    with pytest.raises(ValueError, match="does not hold a key") as refused:
        read_key_file(path)
    shown = str(refused.value)
    assert str(path) in shown
    assert not held.strip() or held.strip().decode() not in shown.replace(str(path), "")


@posix_only
def test_read_key_file_gives_only_the_error_for_a_file_without_a_key(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("not a key\n", encoding="utf-8")
    path.chmod(0o644)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match="does not hold a key"):
            read_key_file(path)


@posix_only
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o602])
def test_read_key_file_warns_when_other_users_can_read_or_change_it(
    tmp_path: Path, mode: int
) -> None:
    path = write_key_file(tmp_path / "study.key")
    path.chmod(mode)
    with pytest.warns(UserWarning) as caught:
        read_key_file(path)
    assert str(caught[0].message) == (
        f"{path} can be read or changed by users other than its owner "
        f"({stat.filemode(path.stat().st_mode)}). Restrict it to its owner, for example "
        "with chmod 600."
    )


@posix_only
@pytest.mark.parametrize("mode", [0o600, 0o400, 0o711])
def test_read_key_file_is_silent_when_only_its_owner_can_read_or_change_it(
    tmp_path: Path, mode: int
) -> None:
    path = write_key_file(tmp_path / "study.key")
    path.chmod(mode)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        read_key_file(path)


def test_read_key_file_leaves_permissions_unchecked_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows reports every file that is not read-only as readable and
    # writable by everyone, whatever its access control list allows.
    key = new_data_key()
    path = tmp_path / "study.key"
    path.write_bytes(key + b"\n")
    path.chmod(0o666)
    with monkeypatch.context() as patched, warnings.catch_warnings():
        warnings.simplefilter("error")
        patched.setattr(os, "name", "nt")
        assert read_key_file(path) == key


def test_network_guard_blocks_outbound() -> None:
    with NetworkGuard():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        with pytest.raises(OfflineViolation):
            sock.connect(("example.org", 80))
        sock.close()


def test_network_guard_restores_connect() -> None:
    original, original_ex = socket.socket.connect, socket.socket.connect_ex
    with NetworkGuard():
        pass
    assert socket.socket.connect is original
    assert socket.socket.connect_ex is original_ex


def test_pseudonymise_known_answer() -> None:
    # Pins the algorithm (HMAC-SHA256, first 16 hex characters), so an
    # accidental change cannot silently unlink previously recorded sessions.
    value = pseudonymise("participant-1", key=b"0123456789abcdef0123456789abcdef")
    assert value == "ea81c7db2c3ab38d"


def test_guard_allows_the_whole_loopback_range() -> None:
    with NetworkGuard():
        for host in ("127.0.0.2", "::ffff:127.0.0.1"):
            sock = socket.socket()
            try:
                # The attempt must reach the real connect (a closed port gives
                # a connection error), never the guard's OfflineViolation.
                sock.connect((host, 1))
            except OfflineViolation as exc:  # pragma: no cover - the guarded failure
                raise AssertionError(f"loopback host {host} was blocked") from exc
            except OSError:
                pass
            finally:
                sock.close()


def test_guard_blocks_a_loopback_looking_hostname() -> None:
    with NetworkGuard():
        sock = socket.socket()
        try:
            with pytest.raises(OfflineViolation):
                sock.connect(("127.attacker.com", 443))
        finally:
            sock.close()


def test_guard_passes_non_tuple_addresses_through() -> None:
    # Non-tuple addresses belong to local transports such as Unix domain
    # sockets; the guard must not block them. On an AF_INET socket the real
    # connect refuses the address form, which proves the call went through.
    with NetworkGuard():
        sock = socket.socket()
        try:
            try:
                sock.connect("/tmp/some-local.sock")
            except OfflineViolation as exc:  # pragma: no cover - the guarded failure
                raise AssertionError("non-tuple address was blocked") from exc
            except (OSError, TypeError):
                pass
        finally:
            sock.close()


def test_guard_blocks_connect_ex_too() -> None:
    with NetworkGuard():
        sock = socket.socket()
        try:
            with pytest.raises(OfflineViolation):
                sock.connect_ex(("93.184.216.34", 80))
        finally:
            sock.close()


def test_a_guard_built_inside_another_restores_the_real_methods() -> None:
    original = socket.socket.connect
    with NetworkGuard():
        later = NetworkGuard()
    with later:
        pass
    assert socket.socket.connect is original


def test_nested_guards_unwind_in_order() -> None:
    original = socket.socket.connect
    with NetworkGuard():
        patched = socket.socket.connect
        with NetworkGuard():
            pass
        assert socket.socket.connect is patched
    assert socket.socket.connect is original


def test_guards_may_overlap_out_of_order() -> None:
    original = socket.socket.connect
    first, second = NetworkGuard(), NetworkGuard()
    first.__enter__()
    second.__enter__()
    first.__exit__(None, None, None)
    # The second guard is still active, so outbound connections stay blocked.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(OfflineViolation):
        sock.connect(("192.0.2.1", 80))
    sock.close()
    second.__exit__(None, None, None)
    assert socket.socket.connect is original


def test_the_strictest_active_guard_decides() -> None:
    with NetworkGuard(), NetworkGuard(allow_loopback=False):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        with pytest.raises(OfflineViolation):
            sock.connect(("127.0.0.1", 9))
        sock.close()


def test_guard_restores_the_methods_after_an_exception() -> None:
    original = socket.socket.connect
    with pytest.raises(RuntimeError), NetworkGuard():
        raise RuntimeError("boom")
    assert socket.socket.connect is original


def test_a_wrapper_left_installed_by_another_patch_is_not_saved_as_the_original() -> None:
    from unittest import mock

    original = socket.socket.connect
    with NetworkGuard():
        # Another patch replaces the guard's wrapper and keeps a reference to it.
        guarded = socket.socket.connect
        patcher = mock.patch.object(socket.socket, "connect", guarded)
        patcher.start()
    patcher.stop()  # puts the guard's wrapper back after the guard has exited
    with (
        _refusing_address() as address,
        NetworkGuard(),
        socket.socket() as sock,
        pytest.raises(ConnectionRefusedError),
    ):
        sock.connect(address)  # loopback is allowed and must not recurse
    assert socket.socket.connect is original


def test_a_connect_ex_wrapper_left_by_another_patch_is_not_saved_as_the_original() -> None:
    from unittest import mock

    original = socket.socket.connect_ex
    with NetworkGuard():
        patcher = mock.patch.object(socket.socket, "connect_ex", socket.socket.connect_ex)
        patcher.start()
    patcher.stop()  # puts the guard's connect_ex wrapper back after the guard has exited
    with _refusing_address() as address, NetworkGuard(), socket.socket() as sock:
        # Loopback is allowed, so the real connect_ex must run and report the
        # refused connection.
        assert sock.connect_ex(address) != 0
    assert socket.socket.connect_ex is original


def test_a_stale_connect_wrapper_does_not_drop_another_patch_of_connect_ex() -> None:
    from unittest import mock

    original = socket.socket.connect
    with NetworkGuard():
        patcher = mock.patch.object(socket.socket, "connect", socket.socket.connect)
        patcher.start()
    patcher.stop()  # puts the guard's connect wrapper back after the guard has exited

    def library_connect_ex(sock: socket.socket, address: object) -> int:
        return 0

    with mock.patch.object(socket.socket, "connect_ex", library_connect_ex):
        with NetworkGuard():
            pass
        # Another library's patch, in place before the guard, is put back after it.
        assert socket.socket.connect_ex is library_connect_ex
    assert socket.socket.connect is original


def test_a_guard_replaces_both_wrappers_left_by_other_patches() -> None:
    from unittest import mock

    original, original_ex = socket.socket.connect, socket.socket.connect_ex
    with NetworkGuard():
        patchers = [
            mock.patch.object(socket.socket, name, getattr(socket.socket, name))
            for name in ("connect", "connect_ex")
        ]
        for patcher in patchers:
            patcher.start()
    for patcher in reversed(patchers):
        patcher.stop()  # puts both of the guard's wrappers back after it has exited
    with _refusing_address() as address, NetworkGuard():
        with socket.socket() as sock, pytest.raises(ConnectionRefusedError):
            sock.connect(address)
        with socket.socket() as sock:
            assert sock.connect_ex(address) != 0
    assert (socket.socket.connect, socket.socket.connect_ex) == (original, original_ex)


def test_a_patch_that_wraps_a_guard_and_outlives_it_does_not_recurse() -> None:
    from unittest import mock

    original = socket.socket.connect
    with NetworkGuard():
        guarded = socket.socket.connect

        def spy(sock: socket.socket, address: object) -> None:
            guarded(sock, address)  # calls the method it replaced, as pytest-mock's spy does

        patcher = mock.patch.object(socket.socket, "connect", spy)
        patcher.start()
    with _refusing_address() as address:
        # The spy is still installed when the next guard is entered.
        with NetworkGuard(), socket.socket() as sock, pytest.raises(ConnectionRefusedError):
            sock.connect(address)
        patcher.stop()  # puts the first guard's wrapper back
        with socket.socket() as sock, pytest.raises(ConnectionRefusedError):
            sock.connect(address)
    with NetworkGuard():
        pass
    assert socket.socket.connect is original


def test_a_patch_left_around_a_stale_wrapper_does_not_recurse() -> None:
    from unittest import mock

    original, original_ex = socket.socket.connect, socket.socket.connect_ex
    with NetworkGuard():
        same = mock.patch.object(socket.socket, "connect", socket.socket.connect)
        same.start()
        guarded_ex = socket.socket.connect_ex
        around = mock.patch.object(
            socket.socket, "connect_ex", lambda sock, address: guarded_ex(sock, address)
        )
        around.start()
    same.stop()  # undone out of order, while the patch of connect_ex stays
    with _refusing_address() as address:
        with NetworkGuard(), socket.socket() as sock:
            assert sock.connect_ex(address) != 0  # the real connect_ex ran
        around.stop()  # puts the first guard's connect_ex wrapper back
        with socket.socket() as sock:
            assert sock.connect_ex(address) != 0
    with NetworkGuard():
        pass
    assert (socket.socket.connect, socket.socket.connect_ex) == (original, original_ex)


def test_pseudonyms_ignore_unicode_form_and_surrounding_whitespace() -> None:
    key = b"k" * 32
    composed = "Jos" + chr(0xE9)  # e with acute accent as one code point
    decomposed = "Jose" + chr(0x301)  # e followed by a combining acute accent
    assert pseudonymise(composed, key=key) == pseudonymise(" " + decomposed + "\n", key=key)
