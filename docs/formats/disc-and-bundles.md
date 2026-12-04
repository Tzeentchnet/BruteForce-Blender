# Disc image and bundles

Reference code: [`xiso.py`](../../bruteforce_blender/bfassets/xiso.py),
[`bundle.py`](../../bruteforce_blender/bfassets/bundle.py),
[`sources.py`](../../bruteforce_blender/bfassets/sources.py),
[`assets.py`](../../bruteforce_blender/bfassets/assets.py).

## XDVDFS disc image

The game partition uses Microsoft's XDVDFS file system with 2048-byte
sectors. Two kinds of image are common:

- A **bare game partition**, as written by extract-xiso or xdvdfs. The
  partition starts at byte 0.
- A **full (redump-style) image**, where a DVD-video partition comes first.
  The game partition then starts at `0x18300000` (XGD1),
  `0x0FD90000` (XGD2) or `0x02080000` (XGD3).

To find the partition, try each base in turn. The right one has the
20-byte magic `MICROSOFT*XBOX*MEDIA` at `base + 32 × 2048`.

### Volume descriptor (sector 32 of the partition)

| Offset | Type | Meaning |
|---|---|---|
| 0x000 | char[20] | `MICROSOFT*XBOX*MEDIA` |
| 0x014 | u32 | root directory sector |
| 0x018 | u32 | root directory size in bytes |
| 0x7EC | char[20] | `MICROSOFT*XBOX*MEDIA` again |

### Directories

A directory's data is a binary search tree of entries, sorted by name. The
tree root is at offset 0 of the directory.

| Offset | Type | Meaning |
|---|---|---|
| 0 | u16 | left child, as an offset in dwords from the directory start (0 = none) |
| 2 | u16 | right child, same |
| 4 | u32 | data start sector, relative to the partition |
| 8 | u32 | size in bytes |
| 12 | u8 | attributes (`0x10` = directory) |
| 13 | u8 | name length |
| 14 | char[n] | name (no terminator), padded to a dword boundary |

An entry never crosses a sector boundary. Unused space at the end of a
sector is filled with `0xFF`. An empty directory is a single sector of
`0xFF`, so its first entry reads as left = right = `0xFFFF`.

On the retail disc, the bundles are in `data/` and the executable is
`default.xbe` at the root. The executable matters for asset work because
it holds the vertex-layout table and the normal-map palette (see
[Meshes](meshes.md) and [Textures](textures.md)).

## Bundles (`data/*.tgz`)

Each bundle is an ordinary gzip-compressed POSIX tar archive. The retail
disc has 56 of them: `common.tgz`, one bundle per mission or mission part
(`tutorial`, `m01_a`, `e06`, ...), multiplayer maps (`mp1`, ...) and
`mp_common`. Standard tar readers can open them, and they can be read
straight from the disc image without extracting anything.

Members are kept in subfolders. The files the importer uses:

| Member name | Kind | Contents |
|---|---|---|
| `*.xsb` (in `common.tgz` only) | BXSD schema | Type declarations for every descriptor ([Binary XML](binary-xml.md)) |
| `objects-*.xmb` | BXML | `mesh-library`, `archetype-library` and the `#104db1cd` collision library |
| `objects-*.ivd` | payload | Mesh vertices and indices ([Meshes](meshes.md)) |
| `objects-*.ipn` | payload | Collision shapes ([Collision](collision.md)) |
| `objecttypes-*.xmb` | BXML | Object types: gameplay classes that point at archetypes ([Levels](levels.md#object-types)) |
| `materials-*.xmb` | BXML | `material-library` ([Materials](materials.md)) |
| `textures-*.xmb` / `.tex` | BXML / payload | `texture-library` and pixel data ([Textures](textures.md)) |
| `animations-*.xmb` / `.chnl` | BXML / payload | `animation-library` and channel data ([Animation](animation.md)) |
| `levels-*.xmb` | BXML | A map: placements, terrain, blockers ([Levels](levels.md)) |
| `characters/ms_*.xmb` | BXML | `motion-sequence`: links a character to its motion set |
| `common/stringtable/string-table-en.xmb` | BXML | English `string-dictionary` (display names) |

Bundles also contain `world-materials*.xmb` (surface physics), sounds,
effects, scripts and options. The importer does not use these.

### How a descriptor finds its payload

A library element carries a `data-file` attribute (a plain string), either
on the library itself or on its `#1b8535f0` child. Animation libraries put
it on the `#f1b71e33` channel holder instead. The value is a file name in
**the same tar folder** as the descriptor. Entries in the library then give
byte offsets (and usually sizes) into that file.

`#1b8535f0` is a generic group element. Many entries keep their attributes
on a `#1b8535f0` child instead of on the entry itself, so look in both
places.

### Resolving names across bundles

A level uses the libraries of `common` and of its own bundle. Load `common`
first and the bundle second, and let the second definition of a name
replace the first. Some known cross-bundle references:

- A few textures named by `common` characters exist only in mission
  bundles. Importing `common` on its own leaves those characters partly
  untextured.
- Materials `#eb43ce07` (m04_a, m07_a, m07_c) and `#0c6ac41d` (the
  `#e9e61b85` pickup in mp, sdm and m09) are named by meshes but defined
  nowhere on the disc.
- m02_a materials name texture `#0cb37e27`, which only e01 and e05 ship.
- `splash_screen` names a terrain mesh that is in no library.
