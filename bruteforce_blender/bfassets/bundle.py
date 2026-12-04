"""Safe, read-only access to Brute Force's gzip-compressed tar bundles."""

from pathlib import PurePosixPath
import tarfile
import zlib

from . import FormatError

MAX_MEMBER_SIZE = 256 * 1024 * 1024


def _check_name(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        raise FormatError(f"unsafe member name {name!r}")


def _open_archive(bundle):
    """Open a path, or a seekable binary stream (for example one from an ISO)."""
    if hasattr(bundle, "read"):
        return tarfile.open(fileobj=bundle, mode="r:gz")
    return tarfile.open(bundle, "r:gz")


def iter_members(bundle, suffixes=None, include_empty=False):
    """Yield ``(name, data)`` for regular members, without extracting files.

    ``bundle`` is a path or a seekable binary stream. Links, devices and
    directories are skipped; unsafe names and oversized members raise
    FormatError. Empty members are skipped unless ``include_empty`` is set.
    """
    try:
        yield from _iter_members(bundle, suffixes, include_empty)
    except (tarfile.TarError, EOFError, zlib.error) as error:
        label = getattr(bundle, "name", bundle)
        raise FormatError(f"{label}: unreadable bundle ({error})") from error


def _iter_members(bundle, suffixes, include_empty):
    with _open_archive(bundle) as archive:
        for member in archive:
            if not member.isfile():
                continue
            _check_name(member.name)
            if suffixes and not member.name.lower().endswith(tuple(suffixes)):
                continue
            if member.size > MAX_MEMBER_SIZE:
                raise FormatError(
                    f"{member.name}: member too large ({member.size} bytes)"
                )
            if member.size == 0 and not include_empty:
                continue
            handle = archive.extractfile(member)
            data = handle.read() if handle else b""
            if len(data) != member.size:
                raise FormatError(f"{member.name}: truncated member")
            yield member.name, data


def read_member(bundle, name):
    for member_name, data in iter_members(bundle, include_empty=True):
        if member_name == name:
            return data
    raise KeyError(name)
