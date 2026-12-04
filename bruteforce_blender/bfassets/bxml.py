"""Binary XML descriptor decoding."""

from dataclasses import dataclass, field
import struct

from . import FormatError
from .bxsd import BOOLEAN, DOUBLE, FLOAT, STRING, TYPE_SIZE, WSTRING
from .names import name_hash
from .stream import Reader

TOKEN_START, TOKEN_MARK, TOKEN_ATTR, TOKEN_EMPTY = 0x0, 0x9, 0xA, 0xB
TOKEN_END, TOKEN_VALUE = 0xC, 0xD
RING_WORDS = 512
MAX_BLOCK_WORDS = 0x1200
MAX_VALUE_COUNT = 1 << 26
_NUMERIC = {
    1: "?", 2: "b", 3: "b", 4: "B", 5: "h", 6: "H", 7: "i",
    8: "I", 9: "q", 10: "Q", 11: "f", 12: "d",
}


class TokenStream:
    def __init__(self, reader, version):
        self.r = reader
        self.version = version
        self.block = []
        self.index = 0
        self.blocks = 0
        self.declared = []
        self.emitted = []
        self.ring = [0] * RING_WORDS
        self.pos = 1
        self.match_offset = self.match_left = 0
        self.flags = self._raw()[0]
        self.bit = 0

    def _load(self):
        total = self.r.u16()
        header_words = 3 if self.version == 0x0101 else 2
        if not header_words <= total <= MAX_BLOCK_WORDS:
            raise FormatError(
                f"token block of {total} words at offset {self.r.pos - 2}"
            )
        words = struct.unpack(f"<{total - 1}H", self.r.read(2 * (total - 1)))
        self.block = (total,) + words
        output_words = ((words[0] | (words[1] << 16))
                        if header_words == 3 else words[0])
        self.declared.append(output_words)
        self.emitted.append(0)
        self.index = header_words
        self.pos = 1
        self.match_left = 0
        self.blocks += 1

    def _raw(self):
        loaded = False
        if self.index >= len(self.block):
            self._load()
            loaded = True
            if self.index >= len(self.block):
                raise FormatError("empty token block")
        word = self.block[self.index]
        self.index += 1
        return word, loaded

    def _emit(self, word):
        self.ring[self.pos] = word
        self.pos = (self.pos + 1) % RING_WORDS
        self.emitted[-1] += 1
        return word

    def word(self):
        if self.match_left:
            self.match_left -= 1
            word = self.ring[self.match_offset % RING_WORDS]
            self.match_offset += 1
            return self._emit(word)
        if self.bit == 16:
            self.flags = self._raw()[0]
            self.bit = 0
        is_match = (self.flags >> self.bit) & 1
        self.bit += 1
        word, loaded = self._raw()
        if loaded:
            self.flags, self.bit = word, 1
            is_match = word & 1
            word = self._raw()[0]
        if not is_match:
            return self._emit(word)
        self.match_offset = word & 0x1FF
        self.match_left = (word >> 9) + 2
        return self.word()

    @property
    def unread_words(self):
        return len(self.block) - self.index


@dataclass
class Element:
    name: int
    attributes: list = field(default_factory=list)
    children: list = field(default_factory=list)
    value: object = None
    marker: int | None = None
    resolved: bool = True


@dataclass
class StringId:
    hash: int


@dataclass
class EnumValue:
    index: int


@dataclass
class Document:
    version: int
    flags: int
    namespaces: list
    names: tuple
    root: Element
    blocks: int
    declared_words: list
    emitted_words: list


class _Decoder:
    def __init__(self, data, schemas):
        self.schemas = schemas
        self.r = Reader(data)
        header = self.r.read(16)
        if header[:4] != b"BXML":
            raise FormatError("missing BXML magic")
        if header[5] * 0.1 + header[4] > 1.1 + 1e-6:
            raise FormatError(f"unsupported BXML version {header[4]}.{header[5]}")
        self.version = (header[4] << 8) | header[5]
        self.flags = header[6]
        name_table = int.from_bytes(header[8:12], "little")
        self.namespaces = [
            (self._name(), self._name()) for _ in range(self.r.leb128())
        ]
        self.r.seek(name_table)
        count = self.r.leb128()
        if count * 4 > self.r.remaining:
            raise FormatError(f"name table of {count} entries passes the end")
        self.names = struct.unpack(f"<{count}I", self.r.read(4 * count))
        self.default_ns = dict(self.namespaces).get(0)
        self.tokens = TokenStream(self.r, self.version)

    def _name(self):
        if self.flags & 1:
            return self.r.u32()
        length = self.r.leb128()
        return name_hash(self.r.read(length)) if length else 0

    def _name_at(self, token):
        index = token & 0xFFF
        if index >= len(self.names):
            raise FormatError(
                f"name index {index} outside a {len(self.names)}-entry table"
            )
        return self.names[index]

    def _count(self, token):
        value = token & 0xFFF
        if token & 0x800:
            shift = 11
            while True:
                word = self.tokens.word()
                value |= (word & 0x7FFF) << shift
                shift += 15
                if not word & 0x8000:
                    break
                if shift > 41:
                    raise FormatError("extended count too long")
        return value

    def _value(self, declaration, count, where):
        value_type = self.schemas.value_type(declaration)
        if value_type is None:
            raise FormatError(f"{where}: no value type in the schema")
        if value_type.code in (STRING, WSTRING):
            if self.flags & 3 and value_type.special == "stringid":
                return StringId(self.r.u32())
            if self.flags & 3 and value_type.special == "enum":
                return EnumValue(self.r.leb128() - 1)
            raw = self.r.read(self.r.leb128())
            return raw.decode("utf-16-le" if value_type.code == WSTRING else "latin-1")
        if count > MAX_VALUE_COUNT:
            raise FormatError(f"{where}: value count {count} too large")
        raw = self.r.read(count * TYPE_SIZE[value_type.code])
        items = list(struct.unpack(f"<{count}{_NUMERIC[value_type.code]}", raw))
        if value_type.code in (FLOAT, DOUBLE):
            items = [float(item) for item in items]
        if value_type.code == BOOLEAN:
            items = [bool(item) for item in items]
        return items[0] if count == 1 and not value_type.is_list else items

    def element(self, declaration, name, marker, depth):
        if depth > 64 * 4:
            raise FormatError("elements nest too deeply")
        node = Element(name, marker=marker, resolved=declaration is not None)
        pending = None
        while True:
            token = self.tokens.word()
            kind = token >> 12
            if kind == TOKEN_END:
                return node
            if kind in (TOKEN_START, TOKEN_EMPTY):
                child_name = self._name_at(token)
                child = self.schemas.member(declaration, child_name)
                if child is None:
                    raise FormatError(f"no declaration for element #{child_name:08x}")
                if kind == TOKEN_START:
                    node.children.append(
                        self.element(child, child_name, pending, depth + 1)
                    )
                else:
                    node.children.append(Element(child_name, marker=pending))
                pending = None
            elif kind == TOKEN_ATTR:
                attr_name = self._name_at(token)
                attribute = self.schemas.member(declaration, attr_name)
                if attribute is None:
                    raise FormatError(f"no declaration for attribute #{attr_name:08x}")
                node.attributes.append(
                    (attr_name, self._value(attribute, 1, f"attribute #{attr_name:08x}"))
                )
            elif kind == TOKEN_VALUE:
                node.value = self._value(
                    declaration, self._count(token), f"element #{name:08x}"
                )
            elif kind == TOKEN_MARK:
                pending = self._count(token)

    def document(self):
        token = self.tokens.word()
        if token >> 12 != TOKEN_START:
            raise FormatError(f"document starts with token {token:#06x}")
        name = self._name_at(token)
        declaration = self.schemas.root(self.default_ns, name)
        if declaration is None:
            raise FormatError(f"no root declaration for #{name:08x}")
        root = self.element(declaration, name, None, 0)
        return Document(
            self.version, self.flags, self.namespaces, self.names, root,
            self.tokens.blocks, self.tokens.declared, self.tokens.emitted,
        )


def parse_document(data, schemas, strict=True):
    decoder = _Decoder(data, schemas)
    document = decoder.document()
    if strict:
        if decoder.r.remaining:
            raise FormatError(f"{decoder.r.remaining} bytes left after the document")
        if decoder.tokens.unread_words:
            raise FormatError(f"{decoder.tokens.unread_words} token words left unread")
        if document.declared_words != document.emitted_words:
            raise FormatError(
                f"block word counts {document.declared_words} != "
                f"emitted {document.emitted_words}"
            )
    return document
