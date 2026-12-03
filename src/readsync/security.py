"""Security primitives for readsync.

The toolkit handles data from human participants, and this module provides the
three controls it relies on. ``pseudonymise`` derives a stable code from an
identifier with HMAC-SHA256 under a study key, so a participant's sessions can be
linked while the identifier cannot be recovered without the key. ``encrypt`` and
``decrypt`` wrap Fernet, which uses AES-128 in CBC mode authenticated with
HMAC-SHA256, so an altered record is detected when it is read. ``NetworkGuard``
blocks outbound connections from Python code while a session runs. SECURITY.md
sets out what each control covers and where it stops. ``write_key_file`` and
``read_key_file`` keep a key in a file of its own, which only its owner can read
on systems with POSIX permissions, such as Linux and macOS.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import ipaddress
import os
import socket
import stat
import threading
import unicodedata
import warnings
import weakref
from contextlib import AbstractContextManager
from pathlib import Path
from types import FunctionType, TracebackType
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

__all__ = [
    "pseudonymise",
    "new_data_key",
    "write_key_file",
    "read_key_file",
    "encrypt",
    "decrypt",
    "DecryptionError",
    "NetworkGuard",
    "OfflineViolation",
]


class DecryptionError(Exception):
    """Raised when ciphertext fails authentication, i.e. it was altered or the
    wrong key was supplied."""


class OfflineViolation(RuntimeError):
    """Raised when code attempts a network connection while a ``NetworkGuard`` is
    active. Raising an error makes a blocked connection visible."""


def pseudonymise(identifier: str, *, key: bytes) -> str:
    """Return a stable, non-reversible pseudonym for ``identifier``.

    Uses HMAC-SHA256 so that the pseudonym depends on a secret study key. The
    same identifier yields the same pseudonym within a study, which lets sessions
    be linked, while the original identifier cannot be recovered from the
    pseudonym without the key. The identifier is put in Unicode NFC form and
    stripped of surrounding whitespace first, so the same identifier typed on
    different systems gives the same code. Case is kept, so identifiers that
    should match whatever their case, such as email addresses, must be
    lower-cased beforehand. Store the key separately from the data, under
    stricter access control than the data themselves.
    """
    identifier = unicodedata.normalize("NFC", identifier).strip()
    if not identifier:
        raise ValueError("identifier must be a non-empty string")
    if len(key) < 16:
        raise ValueError("key must be at least 16 bytes; use new_data_key()")
    digest = hmac.new(key, identifier.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:16]


def new_data_key() -> bytes:
    """Generate a fresh symmetric key for encryption at rest.

    The key is a URL-safe base64 token for ``Fernet``, and it is also long enough
    for :func:`pseudonymise`. Use separate keys for the two purposes, and keep
    them outside the data directory.
    """
    return Fernet.generate_key()


def write_key_file(path: str | Path) -> Path:
    """Write a new key from :func:`new_data_key` to a new file and return its path.

    Replacing a key, or losing it, would leave the logs encrypted under it
    unreadable. The file is therefore created only if nothing exists at
    ``path``, not even a link, and the operating system is asked to commit the
    key to the disk before the function returns. On systems with POSIX
    permissions, such as Linux and macOS, only the file's owner can read and
    write it. Windows has no such permissions, and the file takes those of its
    folder, so keep it in a folder that only its owner can open. The key is
    followed by a newline, which :func:`read_key_file` removes.

    Parameters
    ----------
    path:
        The key file to create. Its folder must already exist.

    Raises
    ------
    FileExistsError
        If anything exists at ``path``.
    FileNotFoundError
        If the folder of ``path`` does not exist.
    OSError
        If the key cannot be written or committed to the disk, for example on a
        full disk. The file is then removed.
    """
    out = Path(path)
    # O_EXCL makes creation and the check for an existing file one step, and
    # it refuses a link, so a link planted at the path cannot redirect the key.
    # Without O_BINARY, Windows would write the newline as two characters.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(out, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(new_data_key() + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        # A key that may not have reached the disk must not stay where
        # read_key_file would take it for a good one.
        with contextlib.suppress(OSError):
            out.unlink()
        raise
    return out


def read_key_file(path: str | Path) -> bytes:
    """Return the key held in a key file, such as one from :func:`write_key_file`.

    Whitespace around the key, such as the newline at the end of the file, is
    removed. On systems with POSIX permissions, a ``UserWarning`` is given when
    the file's permissions let users other than its owner read or change it,
    since anyone who can read a key can use it. Windows has no such
    permissions, so there they are not checked.

    Parameters
    ----------
    path:
        The key file.

    Raises
    ------
    ValueError
        If the file does not hold a key that Fernet accepts. The message names
        the file and shows nothing of what it holds.
    """
    with open(path, "rb") as fh:
        # The permissions are read from the open file, so they are those of
        # the file whose key is returned.
        mode = os.fstat(fh.fileno()).st_mode
        data = fh.read()
    key = _key_from(data, str(path))
    if os.name == "posix" and mode & 0o066:
        warnings.warn(
            f"{path} can be read or changed by users other than its owner "
            f"({stat.filemode(mode)}). Restrict it to its owner, for example with "
            "chmod 600.",
            stacklevel=2,
        )
    return key


def _key_from(data: bytes, source: str) -> bytes:
    """Return the key in ``data``, read from ``source``, without the whitespace
    around it, or raise ``ValueError`` naming ``source``."""
    key = data.strip()
    try:
        _check_data_key(key)
    except ValueError:
        # The message of _check_data_key suggests removing a final newline,
        # which has been done here, so it is not chained.
        raise ValueError(
            f"{source} does not hold a key from readsync keygen or new_data_key()"
        ) from None
    return key


def _check_data_key(key: bytes) -> None:
    """Raise ``ValueError`` unless Fernet accepts ``key``.

    :class:`readsync.storage.EventLog` calls this when it is opened, so a key
    that Fernet cannot use fails before a session connects the tracker. The check
    is left to Fernet itself, because the keys it accepts differ between
    versions of cryptography: version 42 accepts a key followed by a newline,
    and version 51 refuses it. A key of the wrong type, such as ``None``, still
    raises Fernet's ``TypeError``.
    """
    try:
        Fernet(key)
    except ValueError as exc:
        raise ValueError(
            "the data key is not a key from new_data_key(). A key read from a file "
            "may end in a newline, which has to be removed."
        ) from exc


def encrypt(data: bytes, key: bytes) -> bytes:
    """Encrypt ``data`` with authenticated encryption and return the token."""
    return Fernet(key).encrypt(data)


def decrypt(token: bytes, key: bytes) -> bytes:
    """Decrypt and authenticate ``token``.

    Raises :class:`DecryptionError` if the token was altered or the key is wrong,
    which is how tampering with stored data is detected.
    """
    try:
        return Fernet(key).decrypt(token)
    except InvalidToken as exc:
        raise DecryptionError("ciphertext failed authentication") from exc


def _is_loopback(host: str) -> bool:
    """Whether ``host`` names the local machine, parsed as an address.

    ``localhost`` and every loopback address are accepted, including the whole
    ``127.0.0.0/8`` range, ``::1`` and IPv4-mapped forms such as
    ``::ffff:127.0.0.1``. Anything that does not parse as an IP address is
    refused, so a hostname engineered to look local, ``127.attacker.com`` for
    example, stays blocked instead of being resolved over DNS.
    """
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped is not None and bool(mapped.is_loopback)


# The guards active in this process. The socket methods are replaced when the
# first guard is entered and restored when the last one exits, under a lock, so
# guards may overlap in any order, including across threads.
_GUARD_LOCK = threading.Lock()
_ACTIVE_GUARDS: list[NetworkGuard] = []
# The wrappers installed by the active guards, by method name.
_INSTALLED: dict[str, Any] = {}
# Each wrapper made by _wrap, with the method it calls. Only a wrapper that is
# still referenced somewhere can be installed again, so the keys are weak.
_WRAPPED: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()


def _blocked(address: Any) -> bool:
    """Whether any active guard refuses a connection to ``address``."""
    return any(not guard._permitted(address) for guard in list(_ACTIVE_GUARDS))


def _wrap(method: Any) -> Any:
    """Return a wrapper of the socket method ``method`` that raises
    :class:`OfflineViolation` for a connection that an active guard refuses and
    passes any other to ``method``.

    Each wrapper calls a method that was installed before it was made, so it
    never calls itself, even through another library's patch that wraps it.
    A wrapper of ours can be found installed when another patch replaced it and
    was undone after the last guard exited. The new wrapper then calls the
    method that the old one called, so that wrappers do not pile up.
    """
    # Only a plain function can be one of the wrappers made here.
    if isinstance(method, FunctionType) and method in _WRAPPED:
        method = _WRAPPED[method]

    def guarded(sock: socket.socket, address: Any) -> Any:
        if _blocked(address):
            raise OfflineViolation(
                f"network connection to {address!r} blocked during an offline session"
            )
        return method(sock, address)

    _WRAPPED[guarded] = method
    return guarded


class NetworkGuard(AbstractContextManager["NetworkGuard"]):
    """Block outbound network connections for the duration of a ``with`` block.

    Implemented by replacing ``socket.socket.connect`` and ``connect_ex`` with
    functions that raise :class:`OfflineViolation`. ``allow_loopback`` keeps
    Python clients of local services working, along with Unix domain sockets,
    while still blocking other hosts. The replacement is installed when the
    first guard is entered and removed when the last one exits, so guards may
    overlap in any order, and while several are active a connection must be
    allowed by all of them.

    This is a guard against accidental disclosure, such as an upload or a
    telemetry call made by a dependency. DNS lookups, connectionless sends such
    as UDP ``sendto``, connections opened before the guard started, inbound
    connections, child processes and native-code transports are out of its
    scope. Lab Streaming Layer and the EyeLink link keep working under the
    guard, because their native libraries open their own sockets. A proxy
    listening on a loopback address, for example one named in ``HTTPS_PROXY``,
    would let requests leave through it, so pass ``allow_loopback=False`` on a
    machine that runs one. For stronger isolation, run the session on a machine
    disconnected from external networks.
    """

    def __init__(self, *, allow_loopback: bool = True) -> None:
        self.allow_loopback = allow_loopback

    def _permitted(self, address: Any) -> bool:
        if not self.allow_loopback:
            return False
        if not isinstance(address, tuple):
            # Non-tuple addresses (a path string or bytes) belong to local
            # transports such as Unix domain sockets, which carry no network.
            return True
        host = str(address[0]) if address else ""
        return _is_loopback(host)

    def __enter__(self) -> NetworkGuard:
        with _GUARD_LOCK:
            if not _ACTIVE_GUARDS:
                for name in ("connect", "connect_ex"):
                    _INSTALLED[name] = _wrap(getattr(socket.socket, name))
                    setattr(socket.socket, name, _INSTALLED[name])
            _ACTIVE_GUARDS.append(self)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        with _GUARD_LOCK:
            _ACTIVE_GUARDS.remove(self)
            if not _ACTIVE_GUARDS:
                for name, wrapper in _INSTALLED.items():
                    # Restore only if nothing else has replaced the method
                    # since, so another library's patch is never overwritten.
                    if getattr(socket.socket, name) is wrapper:
                        setattr(socket.socket, name, _WRAPPED[wrapper])
                _INSTALLED.clear()
