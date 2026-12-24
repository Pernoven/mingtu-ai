"""Race-resistant primitives for reading untrusted local input files.

The pathname is resolved exactly once with ``O_NOFOLLOW`` when the platform
provides it.  All content reads and parser subprocesses then use the resulting
regular-file descriptor, so replacing the directory entry cannot redirect an
in-flight analysis to another file.  The exception is PDF parsing on macOS,
where children read a private temporary copy made from that descriptor.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import stat
import sys
from typing import BinaryIO

from .models import AdapterError, FileChangedError


FileIdentity = tuple[int, int, int, int]


def identity_from_stat(info: os.stat_result) -> FileIdentity:
    """Return the stable fields used to detect replacement or modification."""

    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


@dataclass(frozen=True, slots=True)
class OpenedRegularFile:
    """An owned descriptor bound to one regular file for an adapter scope."""

    path: Path
    fd: int
    identity: FileIdentity

    def current_identity(self) -> FileIdentity:
        """Read the identity of the file still referenced by this descriptor."""

        return identity_from_stat(os.fstat(self.fd))

    def proc_path(self) -> str:
        """Return a child-visible Linux path for this inherited descriptor."""

        proc_directory = Path("/proc/self/fd")
        if not proc_directory.is_dir():
            raise AdapterError(
                "secure external parsing requires Linux /proc/self/fd support"
            )
        return f"/proc/self/fd/{self.fd}"

    def path_matches_identity(self) -> bool:
        """Return whether the directory entry still names this exact file."""

        try:
            info = self.path.stat(follow_symlinks=False)
        except OSError:
            return False
        return stat.S_ISREG(info.st_mode) and identity_from_stat(info) == self.identity


@contextmanager
def parser_input(
    opened: OpenedRegularFile,
    temp_directory: Path,
    *,
    max_copy_bytes: int,
) -> Iterator[tuple[str, tuple[int, ...]]]:
    """Yield a child-readable path and the descriptors the child must inherit.

    Linux children read the already-open descriptor through ``/proc/self/fd``.
    macOS has no ``/proc``, so the descriptor's bytes are copied into the
    caller's private temporary directory; the original pathname is not reopened.
    """

    if sys.platform != "darwin":
        yield opened.proc_path(), (opened.fd,)
        return

    if opened.identity[2] > max_copy_bytes:
        raise AdapterError("file is too large for a private parser copy")
    copy = temp_directory / "parser-input.pdf"
    target = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(target, "wb") as stream:
            offset = 0
            while chunk := os.pread(opened.fd, 1024 * 1024, offset):
                offset += len(chunk)
                if offset > max_copy_bytes:
                    raise AdapterError("file is too large for a private parser copy")
                stream.write(chunk)
        yield os.fspath(copy), ()
    finally:
        copy.unlink(missing_ok=True)


class BoundedReadProxy:
    """Proxy a seekable file while rejecting any single unbounded library read.

    ZIP readers request their complete central directory in one read. Capping
    that request before allocation bounds parser metadata memory while member
    payloads retain their separate adapter limits.
    """

    def __init__(self, stream: BinaryIO, max_read_bytes: int) -> None:
        if max_read_bytes <= 0:
            raise ValueError("max_read_bytes must be positive")
        self._stream = stream
        self._max_read_bytes = max_read_bytes

    def read(self, size: int = -1) -> bytes:
        """Read no more than the configured per-call allocation boundary."""

        if size < 0 or size > self._max_read_bytes:
            raise OSError("container parser requested an oversized read")
        return self._stream.read(size)

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        """Delegate bounded-parser seeking to the descriptor-backed stream."""

        return self._stream.seek(offset, whence)

    def tell(self) -> int:
        """Return the current parser stream offset."""

        return self._stream.tell()

    def seekable(self) -> bool:
        """Report the seek capability required by ZIP and TAR parsers."""

        return self._stream.seekable()

    def readable(self) -> bool:
        """Report the read capability required by ZIP and TAR parsers."""

        return self._stream.readable()


@contextmanager
def open_regular_file(path: Path | str) -> Iterator[OpenedRegularFile]:
    """Open *path* without following a final symlink and require a regular file.

    On platforms without ``O_NOFOLLOW``, a pre-open ``lstat`` plus post-open
    descriptor identity comparison is used.  That fallback detects ordinary
    swaps but cannot close every hostile same-user race, so Mingtu's supported
    Linux deployment should retain ``O_NOFOLLOW`` support.
    """

    source = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    before: os.stat_result | None = None
    if nofollow:
        flags |= nofollow
    else:
        try:
            before = source.lstat()
        except FileNotFoundError as error:
            raise FileChangedError(f"cannot inspect file: {error}") from error
        except OSError as error:
            raise AdapterError(f"cannot inspect file: {error}") from error
        if not stat.S_ISREG(before.st_mode):
            raise AdapterError("adapters accept regular files only")

    try:
        descriptor = os.open(source, flags)
    except FileNotFoundError as error:
        raise FileChangedError(f"cannot open file: {error}") from error
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise AdapterError("adapters do not follow symbolic links") from error
        raise AdapterError(f"cannot open file: {error}") from error

    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise AdapterError("adapters accept regular files only")
        identity = identity_from_stat(info)
        if before is not None and identity_from_stat(before) != identity:
            raise FileChangedError("file changed while it was being opened")
        yield OpenedRegularFile(source, descriptor, identity)
    finally:
        os.close(descriptor)


def read_bounded(descriptor: int, limit: int) -> tuple[bytes, bool]:
    """Read at most *limit* bytes plus one overflow sentinel from a descriptor."""

    if limit < 0:
        raise ValueError("limit must be non-negative")
    payload = bytearray()
    offset = 0
    target = limit + 1
    while len(payload) < target:
        amount = min(64 * 1024, target - len(payload))
        try:
            chunk = os.pread(descriptor, amount, offset)
        except InterruptedError:
            continue
        if not chunk:
            break
        payload.extend(chunk)
        offset += len(chunk)
    truncated = len(payload) > limit
    if truncated:
        del payload[limit:]
    return bytes(payload), truncated


@contextmanager
def duplicated_binary_stream(descriptor: int) -> Iterator[BinaryIO]:
    """Yield an independent binary stream for libraries that require file objects."""

    duplicate = os.dup(descriptor)
    with os.fdopen(duplicate, "rb", closefd=True) as stream:
        yield stream
