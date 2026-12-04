"""Binary schema decoding needed to interpret BXML descriptors."""

from dataclasses import dataclass, field

from . import FormatError
from .names import name_hash
from .stream import Reader

XS_NS = name_hash("http://www.w3.org/2001/XMLSchema")
DAXNS = name_hash("daxns")

TYPE_SIZE = (0, 1, 1, 1, 1, 2, 2, 4, 4, 8, 8, 4, 8, 1, 2)
BOOLEAN, BYTE, UBYTE, SHORT, USHORT, INT, UINT = 1, 3, 4, 5, 6, 7, 8
INT64, UINT64, FLOAT, DOUBLE, STRING, WSTRING = 9, 10, 11, 12, 13, 14
BUILTIN_TYPES = {
    (XS_NS, name_hash("boolean")): BOOLEAN,
    (XS_NS, name_hash("byte")): BYTE,
    (XS_NS, name_hash("unsignedByte")): UBYTE,
    (XS_NS, name_hash("short")): SHORT,
    (XS_NS, name_hash("unsignedShort")): USHORT,
    (XS_NS, name_hash("int")): INT,
    (XS_NS, name_hash("unsignedInt")): UINT,
    (XS_NS, name_hash("float")): FLOAT,
    (XS_NS, name_hash("double")): DOUBLE,
    (XS_NS, name_hash("string")): STRING,
    (DAXNS, name_hash("stringid")): STRING,
    (DAXNS, name_hash("wstring")): WSTRING,
    (DAXNS, name_hash("user-typedef")): INT,
    (DAXNS, name_hash("enum-value")): STRING,
}
STRINGID = (DAXNS, name_hash("stringid"))
ENUM_VALUE = (DAXNS, name_hash("enum-value"))
FLAG_LIST = 0x04
MAX_DEPTH = 64


@dataclass
class Decl:
    flags: int
    ns: int
    name: int | None
    base: tuple | None
    children: list = field(default_factory=list)


@dataclass
class Schema:
    version: tuple
    unknown: int
    target_ns: int
    namespaces: list
    decls: list


def _qname(reader):
    tag = reader.u8()
    if tag == 0:
        return None
    if tag == 0x21:
        return None, reader.u32()
    if tag == 0x22:
        return reader.u32(), reader.u32()
    raise FormatError(f"unknown QName tag {tag:#04x} at offset {reader.pos - 1}")


def parse_schema(data):
    reader = Reader(data)
    header = reader.read(16)
    if header[:4] != b"BXSD":
        raise FormatError("missing BXSD magic")
    version = (header[4], header[5])
    if header[5] * 0.1 + header[4] > 1.0 + 1e-6:
        raise FormatError(f"unsupported BXSD version {version}")
    if header[6] == 0:
        raise FormatError("BXSD with text names is not supported")
    tree_offset = int.from_bytes(header[8:12], "little")
    unknown = reader.leb128()
    target = _qname(reader)
    if target is None or target[0] is not None:
        raise FormatError("BXSD target namespace must be a local name")
    namespaces = [(reader.u32(), reader.u32()) for _ in range(reader.leb128())]
    if reader.pos != tree_offset:
        raise FormatError(
            f"declarations start at {reader.pos}, header says {tree_offset}"
        )
    prefixes = dict(namespaces)
    target_ns = target[1]

    def resolve(qname):
        if qname is None:
            return None
        namespace, local = qname
        return (target_ns if namespace is None else prefixes.get(namespace, namespace),
                local)

    def parse_decls(depth):
        if depth > MAX_DEPTH:
            raise FormatError("BXSD declarations nest too deeply")
        declarations = []
        for _ in range(reader.leb128()):
            flags = reader.u16()
            name = _qname(reader)
            base = _qname(reader)
            declarations.append(
                Decl(flags, target_ns, None if name is None else name[1],
                     resolve(base), parse_decls(depth + 1))
            )
        return declarations

    declarations = parse_decls(0)
    if reader.remaining:
        raise FormatError(
            f"{reader.remaining} unexplained bytes after the declarations"
        )
    return Schema(version, unknown, target_ns, namespaces, declarations)


@dataclass
class ValueType:
    code: int
    is_list: bool
    special: str | None


class SchemaSet:
    def __init__(self, schemas=()):
        self.types = {}
        for schema in schemas:
            self.add(schema)

    def add(self, schema):
        for declaration in schema.decls:
            self.types.setdefault((declaration.ns, declaration.name), declaration)

    def root(self, default_ns, name):
        declaration = self.types.get((default_ns, name))
        if declaration is None:
            declaration = next(
                (item for (_, local), item in self.types.items() if local == name),
                None,
            )
        return declaration

    def value_type(self, declaration):
        if declaration is None or declaration.base is None:
            return None
        is_list = bool(declaration.flags & FLAG_LIST)
        special = None
        current = declaration.base
        for _ in range(MAX_DEPTH):
            if current == ENUM_VALUE:
                special = "enum"
            if current == STRINGID:
                special = "stringid"
            if current in BUILTIN_TYPES:
                return ValueType(BUILTIN_TYPES[current], is_list, special)
            base_decl = self.types.get(current)
            if base_decl is None:
                raise FormatError(
                    f"unknown type #{current[0]:08x}:#{current[1]:08x}"
                )
            is_list = is_list or bool(base_decl.flags & FLAG_LIST)
            if base_decl.base is None:
                return None
            current = base_decl.base
        raise FormatError("type derivation chain too long")

    def members(self, declaration):
        seen = set()
        while declaration is not None and id(declaration) not in seen:
            seen.add(id(declaration))
            yield from declaration.children
            if declaration.base is None or declaration.base in BUILTIN_TYPES:
                return
            declaration = self.types.get(declaration.base)

    def member(self, declaration, name):
        return next((child for child in self.members(declaration)
                     if child.name == name), None)
