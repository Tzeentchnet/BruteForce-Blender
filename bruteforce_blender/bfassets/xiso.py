"""Read-only access to Xbox XDVDFS disc images (``.iso`` / ``.xiso``).

An XDVDFS volume has 2048-byte sectors. Sector 32 of the game partition holds
the volume descriptor: ``MICROSOFT*XBOX*MEDIA`` at offset 0, the root
directory's sector and byte size at 0x14, and the magic again at 0x7EC.

A directory is a binary tree of entries::

    u16 left, u16 right   # sibling offsets within the directory, in dwords
    u32 sector, u32 size  # data start (in sectors) and length (in bytes)
    u8 attributes         # 0x10 = directory
    u8 name_length
    char name[name_length]  # padded so the next entry is dword-aligned

Entries never straddle a sector; 0xFF bytes pad the rest of a sector.

Files are opened as bounded, seekable streams over the image, so a bundle can
be handed to :mod:`tarfile` without extracting anything to disk. Every
offset, size, and tree link read from the image is bounds-checked.
"""

from dataclasses import dataclass
import io
import os
import struct

from . import FormatError

SECTOR = 2048
DESCRIPTOR_SECTOR = 32
MAGIC = b"MICROSOFT*XBOX*MEDIA"
ATTR_DIRECTORY = 0x10
ENTRY_HEADER = 14
MAX_DIRECTORY_DEPTH = 32
MAX_DIRECTORY_SIZE = 64 * 1024 * 1024

# Where the game partition starts: a bare game partition (extract-xiso,
# xdvdfs), or a full redump-style image whose DVD-video partition comes first
# (XGD1, XGD2, XGD3 layouts respectively).
PARTITION_BASES = (0x00000000, 0x18300000, 0x0FD90000, 0x02080000)


@dataclass(frozen=True)
class XisoEntry:
    path: str  # "/"-separated, original case, no leading slash
    sector: int
    size: int
    attributes: int

    @property
    def name(self):
        return self.path.rsplit("/", 1)[-1]

    @property
    def is_dir(self):
        return bool(self.attributes & ATTR_DIRECTORY)


class _BoundedStream(io.RawIOBase):
    """A seekable read-only window [start, start + size) over an open file."""

    def __init__(self, handle, start, size, name):
        self._handle = handle
        self._start = start
        self._size = size
        self._pos = 0
        self.name = name

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self._size + offset
        else:
            raise ValueError(f"invalid whence {whence}")
        if target < 0:
            raise OSError("seek before the start of the file")
        self._pos = target
        return target

    def readinto(self, buffer):
        if self.closed:
            raise ValueError("read from a closed stream")
        count = min(len(buffer), max(0, self._size - self._pos))
        if count == 0:
            return 0
        # The handle is shared between streams; always seek first.
        self._handle.seek(self._start + self._pos)
        data = self._handle.read(count)
        if len(data) != count:
            raise FormatError(f"{self.name}: disc image truncated")
        buffer[:count] = data
        self._pos += count
        return count


class XisoImage:
    """An XDVDFS disc image. Use as a context manager, or call close()."""

    def __init__(self, path):
        self.path = os.fspath(path)
        self._handle = open(self.path, "rb")
        try:
            self._handle.seek(0, io.SEEK_END)
            self.image_size = self._handle.tell()
            self.base = self._find_base()
            descriptor = self._read_absolute(
                self.base + DESCRIPTOR_SECTOR * SECTOR, SECTOR
            )
            if descriptor[0x7EC:0x800] != MAGIC:
                raise FormatError("XDVDFS descriptor is missing its trailing magic")
            self.root_sector, self.root_size = struct.unpack_from(
                "<II", descriptor, 0x14
            )
            self._index = None
        except BaseException:
            self._handle.close()
            raise

    # -- lifetime -----------------------------------------------------------

    def close(self):
        self._handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- low level ----------------------------------------------------------

    def _find_base(self):
        for base in PARTITION_BASES:
            offset = base + DESCRIPTOR_SECTOR * SECTOR
            if offset + SECTOR > self.image_size:
                continue
            self._handle.seek(offset)
            if self._handle.read(len(MAGIC)) == MAGIC:
                return base
        raise FormatError(
            f"{os.path.basename(self.path)} is not an Xbox XDVDFS image "
            "(no volume descriptor at any known partition offset)"
        )

    def _read_absolute(self, offset, size):
        if offset < 0 or size < 0 or offset + size > self.image_size:
            raise FormatError(
                f"read of {size} bytes at {offset:#x} passes the end of the image"
            )
        self._handle.seek(offset)
        data = self._handle.read(size)
        if len(data) != size:
            raise FormatError("disc image truncated")
        return data

    def _check_extent(self, sector, size, where):
        start = self.base + sector * SECTOR
        if start + size > self.image_size:
            raise FormatError(
                f"{where}: extent of {size} bytes at sector {sector} passes "
                "the end of the image"
            )
        return start

    def _read_directory(self, sector, size, path, depth):
        if depth > MAX_DIRECTORY_DEPTH:
            raise FormatError(f"{path or '/'}: directories nest too deeply")
        if size == 0:
            return []
        if size > MAX_DIRECTORY_SIZE:
            raise FormatError(f"{path or '/'}: directory of {size} bytes is too large")
        data = self._read_absolute(
            self._check_extent(sector, size, path or "/"), size
        )
        entries = []
        visited = set()
        pending = [0]
        while pending:
            offset = pending.pop()
            if offset in visited:
                raise FormatError(f"{path or '/'}: directory tree has a cycle")
            visited.add(offset)
            if offset + ENTRY_HEADER > size:
                raise FormatError(
                    f"{path or '/'}: entry at {offset} passes the directory end"
                )
            left, right, entry_sector, entry_size, attributes, name_length = (
                struct.unpack_from("<HHIIBB", data, offset)
            )
            if left == 0xFFFF and right == 0xFFFF:
                if offset == 0:
                    return []  # an empty directory is a single padded sector
                raise FormatError(f"{path or '/'}: link to padding at {offset}")
            end = offset + ENTRY_HEADER + name_length
            if name_length == 0 or end > size:
                raise FormatError(f"{path or '/'}: bad entry name at {offset}")
            if offset // SECTOR != (end - 1) // SECTOR:
                raise FormatError(f"{path or '/'}: entry at {offset} straddles a sector")
            name = data[offset + ENTRY_HEADER:end].decode("latin-1")
            if name in (".", "..") or any(c in name for c in "/\\:\0"):
                raise FormatError(f"{path or '/'}: unsafe entry name {name!r}")
            entry_path = f"{path}/{name}" if path else name
            entries.append(XisoEntry(entry_path, entry_sector, entry_size, attributes))
            for link in (left, right):
                if link:
                    pending.append(link * 4)
        return entries

    def _build_index(self):
        index = {}
        stack = [("", self.root_sector, self.root_size, 0)]
        while stack:
            path, sector, size, depth = stack.pop()
            for entry in self._read_directory(sector, size, path, depth):
                key = entry.path.casefold()
                if key in index:
                    raise FormatError(f"duplicate entry {entry.path}")
                index[key] = entry
                if entry.is_dir:
                    stack.append((entry.path, entry.sector, entry.size, depth + 1))
                else:
                    self._check_extent(entry.sector, entry.size, entry.path)
        return index

    # -- public -------------------------------------------------------------

    @property
    def index(self):
        if self._index is None:
            self._index = self._build_index()
        return self._index

    @staticmethod
    def _key(path):
        return path.replace("\\", "/").strip("/").casefold()

    def entries(self):
        """Every file and directory, sorted by path."""
        return sorted(self.index.values(), key=lambda entry: entry.path.casefold())

    def files(self):
        return [entry for entry in self.entries() if not entry.is_dir]

    def find(self, path):
        """The entry at a case-insensitive path, or None."""
        return self.index.get(self._key(path))

    def listdir(self, path=""):
        key = self._key(path)
        if key and (key not in self.index or not self.index[key].is_dir):
            raise FileNotFoundError(f"no directory {path!r} in {self.path}")
        prefix = f"{key}/" if key else ""
        return sorted(
            (entry for name, entry in self.index.items()
             if name.startswith(prefix) and "/" not in name[len(prefix):]),
            key=lambda entry: entry.path.casefold(),
        )

    def open(self, path, buffer_size=1 << 20):
        """A buffered, seekable binary stream over one file; nothing is extracted."""
        entry = self.find(path)
        if entry is None or entry.is_dir:
            raise FileNotFoundError(f"no file {path!r} in {self.path}")
        start = self._check_extent(entry.sector, entry.size, entry.path)
        raw = _BoundedStream(self._handle, start, entry.size, entry.path)
        return io.BufferedReader(raw, buffer_size=buffer_size)

    def read_bytes(self, path):
        with self.open(path) as stream:
            return stream.read()


def is_xiso(path):
    """True if the file has an XDVDFS volume descriptor."""
    try:
        with XisoImage(path):
            return True
    except (OSError, FormatError):
        return False
