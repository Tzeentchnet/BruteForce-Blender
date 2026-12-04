"""A bounds-checked little-endian byte reader."""

import struct

from . import FormatError


class Reader:
    def __init__(self, data, pos=0):
        self.data = memoryview(data)
        self.pos = pos

    @property
    def remaining(self):
        return len(self.data) - self.pos

    def read(self, size):
        if size < 0 or size > self.remaining:
            raise FormatError(
                f"read of {size} bytes at offset {self.pos} passes the end "
                f"({len(self.data)})"
            )
        result = self.data[self.pos:self.pos + size].tobytes()
        self.pos += size
        return result

    def u8(self):
        return self.read(1)[0]

    def u16(self):
        return struct.unpack("<H", self.read(2))[0]

    def u32(self):
        return struct.unpack("<I", self.read(4))[0]

    def leb128(self):
        value = shift = 0
        while True:
            if shift > 35:
                raise FormatError(f"LEB128 value too long at offset {self.pos}")
            byte = self.u8()
            value |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                return value

    def seek(self, offset):
        if not 0 <= offset <= len(self.data):
            raise FormatError(f"offset {offset} outside a {len(self.data)}-byte file")
        self.pos = offset
