# Brute Force (Xbox, 2003) asset formats

These notes describe the file formats this importer reads from the retail
disc of *Brute Force*. They are meant for other people working on the
game's data: modders, preservationists and anyone writing their own tools.
Every layout here has a working decoder in
[`bruteforce_blender/bfassets`](../../bruteforce_blender/bfassets). Those
decoders do not depend on Blender, so they can serve as reference code.
The notes say which details were confirmed against the whole disc and
which are still guesses.

No game data is reproduced here. Hash values, executable addresses and
structure offsets are given so you can find things in your own copy.

## Contents

| Document | Covers |
|---|---|
| [Disc image and bundles](disc-and-bundles.md) | XDVDFS images, the `data/*.tgz` bundles, member naming, how descriptors find their payloads |
| [Name hashes](name-hash.md) | The 32-bit name hash used for every element, attribute and asset name |
| [Binary schemas and descriptors](binary-xml.md) | `.xsb` (BXSD) schemas and `.xmb` (BXML) descriptors |
| [Meshes](meshes.md) | `mesh-library` descriptors and `.ivd` vertex/index payloads |
| [Textures](textures.md) | `texture-library` descriptors and `.tex` payloads, including the normal-map palette |
| [Materials](materials.md) | `material-library` descriptors, game/render material pairs, texture slots |
| [Archetypes (models)](archetypes.md) | Models, LODs, rigid compounds, character skeletons, hardpoints |
| [Animation](animation.md) | `animation-library` descriptors, `.chnl` channels, motion sets |
| [Levels](levels.md) | Placements, terrain, object types and the string table |
| [Collision](collision.md) | `.ipn` collision shapes and where they are used |

## Overview

The game keeps all its data in gzip-compressed tar bundles under `data/`
on the disc: one per mission or multiplayer map, plus `common.tgz`, which
every level also loads. A bundle contains two kinds of files:

- **Descriptors** (`.xmb`): binary XML documents. Their element and
  attribute names, and most string values, are stored as 32-bit
  [name hashes](name-hash.md). The schemas (`.xsb`) needed to decode them
  are in `common.tgz`.
- **Payloads**: raw binary blobs that a descriptor library names with its
  `data-file` attribute and indexes by byte offset. These are `.ivd` (mesh
  vertices and indices), `.tex` (texture pixels), `.chnl` (animation
  channels) and `.ipn` (collision shapes).

Assets refer to each other by name hash, and the game looks those names up
across `common` and the level's own bundle. A placed object resolves like
this:

```
levels-*.xmb  game-object #ff8051ee=<object type>
  → objecttypes-*.xmb  #e275fb80 entry → base mesh-name=<archetype>
    → objects-*.xmb  archetype → meshes/mesh mesh-name=<mesh>   (LOD0 first)
      → objects-*.xmb  mesh-library/mesh → geosets/geoset material-name=<game material>
        → materials-*.xmb  game material, then the render material after it
          → textures/texture texture-name=<texture>
            → textures-*.xmb  optimized-texture → range of textures-*.tex
      → mesh geoset/batch → ranges of objects-*.ivd
```

To reproduce the game's lookup, load `common` first and the level's bundle
second, so that the level's entries win when a name occurs in both.

## Conventions used throughout

- **Byte order**: little-endian everywhere (the Xbox is x86).
- **Space**: the game is right-handed and Y-up, in metres. Characters face
  −Z, with their right hand at +X. Converting to a Z-up tool such as
  Blender is (x, y, z) → (x, −z, y). This is a pure rotation, so triangle
  winding stays the same.
- **Quaternions** in descriptors are stored **w-first** (identity is
  `[1, 0, 0, 0]`).
- **Matrices** in descriptors are 12 floats: a 3×3 rotation stored as rows
  for the row-vector convention, followed by a translation. As a
  column-vector matrix, M = [R^T | t].
- **UVs** use the Direct3D convention (v = 0 at the top). Flip v, or the
  image rows, for OpenGL-style tools.
- **Hash notation**: `#xxxxxxxx` is a name hash whose source string has
  not been recovered. A plain name such as `mesh-name` is a hash whose
  string is known (see [Name hashes](name-hash.md)).

## How much is understood

| Area | State |
|---|---|
| Disc image, bundles, schemas, descriptors | Complete. All 759 non-empty descriptors on the disc decode strictly, with no bytes or token words left over. |
| Meshes | 46,852 of 46,853 batches decode. The remaining one uses a vertex type the game itself rejects. |
| Textures | DXT1/3/5, swizzled and linear 8- and 32-bit formats, and palettised normal maps. Negative format codes (probably cube maps) are not decoded. |
| Materials | Texture slots and the game/render pairing are understood. Shader constants are only partly interpreted. |
| Skeletons and animation | Characters and rigid compounds pose correctly (checked visually on walk, aim and crouch cycles). Event and scalar channels are not interpreted. |
| Levels | Placements and terrain positions are confirmed. The terrain's per-vertex blend bytes are a guess. |
| Collision | Every one of the 17,416 shapes on the disc walks cleanly. Surface-type keys and the bounding-volume tree are not interpreted. |

[Open questions](open-questions.md) lists what is still unknown.
