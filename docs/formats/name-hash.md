# Name hashes

Reference code: [`names.py`](../../bruteforce_blender/bfassets/names.py).

Nearly every name in the game data is a 32-bit hash: element and attribute
names in descriptors, asset names (meshes, archetypes, materials,
textures, channels, object types) and `stringid` values. The original
strings are mostly **not** on the disc.

## Algorithm

The hash is a CRC-32 variant with one difference: the table is built
with an **arithmetic** right shift, which keeps the top bit, where standard
CRC-32 uses a logical shift. The input is lowercased (ASCII/Latin-1) first,
so the hash ignores case.

```python
def make_table():
    table = []
    for value in range(256):
        state = value
        for _ in range(8):
            shifted = (state >> 1) | (state & 0x80000000)   # arithmetic shift
            state = shifted ^ 0xEDB88320 if state & 1 else shifted
        table.append(state)
    return table

TABLE = make_table()

def name_hash(name: bytes) -> int:
    state = 0xFFFFFFFF
    for byte in name.lower():
        state = TABLE[(byte ^ state) & 0xFF] ^ (state >> 8)
    return state ^ 0xFFFFFFFF
```

Test vectors: `name` → `e02ff698`, `batch` → `fde50e9f`, `root` →
`12688f2d`. Standard `zlib.crc32` gives different values for all three.

## Recovering names

Schema and element names were recovered by hashing words from the game's
XML vocabulary. [`descriptors.py`](../../bruteforce_blender/descriptors.py)
(`_KNOWN_NAMES`) lists every confirmed string. Hashes that are still
unnamed are written `#xxxxxxxx` in these notes.

Asset names are much harder:

- Every string in the bundles and in `default.xbe` was hashed and compared
  with the archetype names. Only `io_tablet` matched.
- A dictionary attack (bundle and `io_` prefixes × English words × `_a`,
  `01`, `_lod0` suffixes) recovered only `io_statuec`, `io_statued`,
  `io_mushroom_lod0`, `e13_lava`, `e40_lava` and `campfire`. Bigger
  searches mostly turn up false matches, because there are about 4,000
  targets and the hash has only 32 bits.
- A guess at a mesh name cannot confirm an archetype name. Meshes are
  named `<archetype>-lod0`, `-lod1`, ..., so a mesh hash follows from the
  archetype hash.
- Material type names were found in `default.xbe` by brute force over
  `BF_<letters>_rtMaterial` (see [Materials](materials.md#material-types)).

Display names come from the string table instead, through object types
(see [Levels](levels.md#display-names)). About 2,000 of the 6,350 top-level
models on the disc get an in-game name this way: characters, enemies,
weapons and pickups. Scenery has none.
