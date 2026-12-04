# Binary schemas (`.xsb`) and descriptors (`.xmb`)

Reference code: [`bxsd.py`](../../bruteforce_blender/bfassets/bxsd.py),
[`bxml.py`](../../bruteforce_blender/bfassets/bxml.py),
[`stream.py`](../../bruteforce_blender/bfassets/stream.py).

Descriptors are XML documents compiled to a compact binary form (BXML).
They cannot be decoded on their own: the value type of every attribute
and element comes from a set of compiled XML Schemas (BXSD), which ship in
`common.tgz` as `*.xsb`. Load all of them into one set before decoding any
descriptor. The retail disc has 7 schemas.

All integers are little-endian. **LEB128** below means an unsigned
little-endian base-128 varint: 7 bits per byte, high bit set on every byte
except the last.

## BXSD schema

### Header (16 bytes)

| Offset | Type | Meaning |
|---|---|---|
| 0 | char[4] | `BXSD` |
| 4 | u8 | major version (1) |
| 5 | u8 | minor version (0) |
| 6 | u8 | non-zero = names are stored as hashes (all retail schemas) |
| 7 | u8 | unused |
| 8 | u32 | offset of the declaration tree |
| 12 | u32 | unused |

### Body

```
LEB128          unknown (kept, not interpreted)
QName           target namespace (always a local name, tag 0x21)
LEB128 n        namespace prefixes
  n × (u32 prefix hash, u32 namespace hash)
--- the declaration tree starts here (header offset 8) ---
Decls           the top-level declarations
```

`Decls` is recursive:

```
LEB128 n
n × {
  u16    flags          bit 0x04 = list type
  QName  name           (may be absent)
  QName  base type      (may be absent)
  Decls  children       members: child elements, attributes, enum values
}
```

A `QName` starts with a tag byte:

| Tag | Followed by | Meaning |
|---|---|---|
| `0x00` | nothing | absent |
| `0x21` | u32 local hash | a name in the schema's target namespace |
| `0x22` | u32 namespace (or prefix) hash, u32 local hash | a qualified name |

Every byte of the file is accounted for: after the tree there is nothing
else.

### Resolving a value type

A declaration gets its value type by following its `base` chain until it
reaches a built-in type. The chain may pass through other schemas, so look
up `(namespace, name)` across the whole schema set. If any declaration on
the way has flag `0x04`, the value is a list.

| Base type | Code | Size |
|---|---|---|
| `xs:boolean` | 1 | 1 |
| `xs:byte` | 3 | 1 |
| `xs:unsignedByte` | 4 | 1 |
| `xs:short` | 5 | 2 |
| `xs:unsignedShort` | 6 | 2 |
| `xs:int`, `daxns:user-typedef` | 7 | 4 |
| `xs:unsignedInt` | 8 | 4 |
| `xs:float` | 11 | 4 |
| `xs:double` | 12 | 8 |
| `xs:string`, `daxns:stringid`, `daxns:enum-value` | 13 | string |
| `daxns:wstring` | 14 | UTF-16 string |

`xs` is `http://www.w3.org/2001/XMLSchema`. `daxns` is the engine's own
namespace (hash of `daxns`). If the chain passes through
`daxns:stringid` or `daxns:enum-value`, remember that: it changes how a
string is encoded (see below).

To find a member (a child element or an attribute) of a declaration,
search its children first, then the children of its base type, and so on
up the chain.

## BXML descriptor

### Header (16 bytes)

| Offset | Type | Meaning |
|---|---|---|
| 0 | char[4] | `BXML` |
| 4 | u8 | major version (1) |
| 5 | u8 | minor version (0 or 1) |
| 6 | u8 | flags: bit 0 = names are hashes; bits 0–1 = compact strings (below) |
| 7 | u8 | unused |
| 8 | u32 | offset of the name table |
| 12 | u32 | unused |

After the header:

```
LEB128 n        namespaces: n × (Name prefix, Name uri)
...             (seek to the name table)
LEB128 m        name table: m × u32 hash
token blocks and value bytes, interleaved (see below)
```

A `Name` is a u32 hash if flag bit 0 is set. Otherwise it is LEB128
length + bytes, and the decoder hashes the bytes. The namespace with
prefix 0 is the document's default namespace, which is used to look up
the root element's declaration.

### Token stream

The document structure is a stream of 16-bit **tokens**, LZ-compressed in
blocks. Each block is:

```
u16   total         words in the block, this one included (≤ 0x1200)
u16   out_lo        number of words the block expands to
u16   out_hi        (version 1.1 only: the count is 32-bit)
u16   flags         16 literal/match flags, least significant bit first
u16 × ...           words; a new flags word after every 16 of them
```

For each word, take the next flag bit:

- **0**: a literal token.
- **1**: a back-reference. `offset = w & 0x1FF` and
  `length = (w >> 9) + 2`. Copy `length` words from a 512-word ring
  buffer, starting at `offset`.

Every token that is produced, literal or copied, is also written to the
ring at the current write position, which then advances (mod 512). At the
start of each block, the write position resets to 1 and any pending copy
is cancelled. The ring's contents are **not** cleared. The number of
tokens a block produces always equals its `out` count, so a strict
decoder can check this.

**Value bytes are interleaved with the blocks.** The decoder reads a whole
block, and then reads the values of tokens from that block from the file
position right after it. When the block's words run out, the next block
starts at the current file position. A strict decoder ends with no bytes
left over and no unread token words.

### Tokens

The top 4 bits of a token give its kind:

| Kind | Name | Low 12 bits | Meaning |
|---|---|---|---|
| `0x0` | start element | name-table index | Opens a child element; its contents follow, up to the matching end |
| `0xB` | empty element | name-table index | A child element with no contents |
| `0xA` | attribute | name-table index | An attribute on the current element; one value follows in the value bytes |
| `0xD` | value | count | The current element's own value (`count` items) follows in the value bytes |
| `0x9` | mark | count | A number attached to the next child element (meaning unknown; not needed for import) |
| `0xC` | end | — | Closes the current element |

The document starts with a start-element token for the root. Each name is
looked up as a member of the parent's declaration, which gives the child's
declaration and from it the value type.

**Counts** (value and mark tokens): `value = token & 0xFFF`. If bit `0x800`
is set, more words follow. Each one ORs `(w & 0x7FFF) << shift` into the
value, with `shift` starting at 11 and growing by 15 each time. Stop after
a word that has bit `0x8000` clear.

### Value encoding

| Value type | Encoding |
|---|---|
| numeric (codes 1–12) | `count` little-endian items of the type's size. A single item of a non-list type is a scalar. |
| `stringid` (compact flags set) | u32 name hash |
| `enum-value` (compact flags set) | LEB128 `index + 1` |
| other strings | LEB128 byte length + bytes: Latin-1 for `string`, UTF-16LE for `wstring` |

"Compact flags set" means `flags & 3` is non-zero, which is true for
every retail descriptor. As a result, most "string" attributes in game
data (asset names, references, enum choices) are hashes or indices. Only
a few, such as `data-file` and `motion-archetype`, are plain text.

Attributes always carry exactly one value item, while element values can
carry many. For example, a 12-float `transform` is an element value, not
an attribute.

## Decoding checks

All 759 non-empty retail descriptors decode under the strict checks
(nothing left over, every block's `out` count matched). That makes the
strict mode a good regression test for any new implementation.
