"""Non-overwriting rename primitives for the Linux target platform."""

from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path

from .sanitize import preserved_suffix, sanitize_stem


AT_FDCWD = -100
RENAME_NOREPLACE = 1
# Values from the macOS SDK headers <sys/fcntl.h> and <sys/stdio.h>.
DARWIN_AT_FDCWD = -2
DARWIN_RENAME_EXCL = 0x00000004


class RenameError(RuntimeError):
    """Raised when a requested safe rename cannot be completed."""


class AtomicRenameUnavailableError(RenameError):
    """The host cannot provide an atomic no-replace rename.

    That is ``renameat2(RENAME_NOREPLACE)`` on Linux and
    ``renameatx_np(RENAME_EXCL)`` on macOS.
    """


def unique_destination(source: Path, suggested_stem: str, *, index: int = 1) -> Path:
    """Build one candidate path without claiming it.

    Callers that actually rename a file should use :func:`rename_unique`, whose
    no-replace operation protects against races.
    """

    if index < 1:
        raise ValueError("index must be at least 1")
    suffix = preserved_suffix(source)
    original_stem = source.name[: -len(suffix)] if suffix else source.name
    safe_stem = sanitize_stem(suggested_stem, fallback=original_stem)
    return numbered_destination(source, f"{safe_stem}{suffix}", index=index)


import sys


def numbered_destination(
    source: Path, requested_filename: str, *, index: int = 1,
) -> Path:
    """Build a byte-bounded collision candidate for ``requested_filename``.

    The counter is inserted before a known compound suffix (or the ordinary
    final suffix). Space for both is reserved before the stem is truncated, so
    advancing from the previewed name to ``_2`` cannot exceed ``PC_NAME_MAX``.
    """

    if index < 1:
        raise ValueError("index must be at least 1")
    requested = Path(requested_filename)
    suffix = preserved_suffix(requested)
    stem = requested.name[: -len(suffix)] if suffix else requested.name
    counter = "" if index == 1 else f"_{index}"
    try:
        name_max = os.pathconf(source.parent, "PC_NAME_MAX")
    except (AttributeError, OSError):
        name_max = 255
    if name_max < 1:
        name_max = 255
    stem_budget = name_max - len(os.fsencode(counter + suffix))
    stem = _truncate_to_byte_limit(stem, stem_budget)
    if not stem:
        raise RenameError("file extension leaves no room for a safe stem")
    return source.with_name(f"{stem}{counter}{suffix}")


def _truncate_to_byte_limit(value: str, byte_limit: int) -> str:
    if byte_limit < 1:
        return ""
    if len(os.fsencode(value)) <= byte_limit:
        return value

    lower = 0
    upper = len(value)
    while lower < upper:
        midpoint = (lower + upper + 1) // 2
        if len(os.fsencode(value[:midpoint])) <= byte_limit:
            lower = midpoint
        else:
            upper = midpoint - 1
    return value[:lower].rstrip("_")


def _rename_excl_darwin(source: Path, destination: Path) -> Path:
    """Rename on macOS with ``renameatx_np(RENAME_EXCL)``, never falling back.

    A check-then-rename fallback could overwrite a file created between the
    check and the rename, so every failure is reported instead.
    """

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        renameatx_np = getattr(libc, "renameatx_np", None)
    except (AttributeError, OSError):
        renameatx_np = None

    if renameatx_np is None:
        raise AtomicRenameUnavailableError(
            "atomic no-replace rename is unavailable on this macOS host"
        )

    renameatx_np.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameatx_np.restype = ctypes.c_int
    # macOS defines AT_FDCWD as -2, unlike Linux's -100. The wrong value makes
    # relative paths fail with EBADF.
    result = renameatx_np(
        DARWIN_AT_FDCWD,
        os.fsencode(source),
        DARWIN_AT_FDCWD,
        os.fsencode(destination),
        DARWIN_RENAME_EXCL,
    )
    if result == 0:
        return destination

    error_number = ctypes.get_errno()
    # EINVAL is left to OSError because macOS also uses it for invalid paths.
    if error_number in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}:
        raise AtomicRenameUnavailableError(
            "filesystem does not support atomic no-replace rename"
        )
    # OSError picks the matching subclass, e.g. FileExistsError for EEXIST.
    raise OSError(error_number, os.strerror(error_number), destination)


def rename_noreplace(source: Path | str, destination: Path | str) -> Path:
    """Atomically rename one path without replacing an existing destination.

    On Linux, this uses ``renameat2(RENAME_NOREPLACE)``. On macOS, it uses
    ``renameatx_np(RENAME_EXCL)``. On Windows, Python's ``os.rename()``
    natively fails with ``FileExistsError`` if the destination exists.
    """

    source = Path(source)
    destination = Path(destination)
    if sys.platform == "darwin":
        return _rename_excl_darwin(source, destination)

    if sys.platform.startswith("win"):
        if destination.exists():
            raise FileExistsError(errno.EEXIST, "File exists", os.fspath(destination))
        try:
            os.rename(source, destination)
            return destination
        except FileExistsError:
            raise
        except OSError as exc:
            raise RenameError(f"Windows safe rename failed: {exc}") from exc

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = getattr(libc, "renameat2", None)
    except (AttributeError, OSError):
        renameat2 = None

    if renameat2 is None:
        raise AtomicRenameUnavailableError(
            "atomic no-replace rename is unavailable on this Linux host"
        )

    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        AT_FDCWD,
        os.fsencode(source),
        AT_FDCWD,
        os.fsencode(destination),
        RENAME_NOREPLACE,
    )
    if result == 0:
        return destination

    error_number = ctypes.get_errno()
    if error_number in {errno.ENOSYS, errno.EINVAL}:
        raise AtomicRenameUnavailableError(
            "filesystem does not support atomic no-replace rename"
        )
    raise OSError(error_number, os.strerror(error_number), destination)


def rename_unique(source: Path, suggested_stem: str) -> Path:
    """Atomically rename ``source`` without ever replacing another path.

    Conflicts are retried as ``_2``, ``_3``, and so on. Linux ``renameat2``
    with ``RENAME_NOREPLACE`` and macOS ``renameatx_np`` with ``RENAME_EXCL``
    perform the claim and rename in one syscall.
    """

    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(source)
    if source.is_symlink() or not source.is_file():
        raise RenameError("only regular, non-symlink files may be renamed")

    for index in range(1, 1_000_000):
        destination = unique_destination(source, suggested_stem, index=index)
        if destination == source:
            return source
        try:
            rename_noreplace(source, destination)
        except FileExistsError:
            continue
        except OSError as exc:
            raise RenameError(f"could not safely rename {source.name}") from exc
        return destination
    raise RenameError("could not find an available filename")
