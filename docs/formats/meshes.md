# Meshes (`objects-*.xmb` + `.ivd`)

Reference code: [`geometry.py`](../../bruteforce_blender/bfassets/geometry.py).
Research scripts: [`tools/research/geo.py`](../../tools/research/geo.py),
[`vtx.py`](../../tools/research/vtx.py),
[`pb.py`](../../tools/research/pb.py),
[`survey.py`](../../tools/research/survey.py) (checks every batch on the disc).

## Descriptor tree

```
mesh-library                    data-file = "objects-….ivd"
  #ed4c66fd                     .ivd size in bytes
  #085e25da                     start of the vertex area (the index area is before it)
  mesh  name=<mesh>
    #f1330520                   a bone palette (zero or more; skinned meshes only)
      #e95785cb                 list of int: part indices into the archetype's parts
    geosets
      geoset  material-name=<game material>
        #1ab09530               bounding radius
        #e99750a9               bounding centre
        pvvj-boxing
          batch  …              one draw call
          batch  …
```

A **mesh** has one geoset per material, and each geoset has one or more
batches. The importer merges all batches of a mesh into a single mesh,
with one material slot per geoset. Meshes are named `<archetype>-lod0`,
`-lod1`, ... (inferred from hashes, because the archetype strings are
unknown).

### Batch attributes

| Attribute | Meaning |
|---|---|
| `vertex-type` | Vertex layout hash (table below) |
| `#1a7eec9f` | Primitive: `#1d62e437` = triangle strip, `#0e7ab726` = triangle list |
| `num-indices` | Low 16 bits: index count. High 16 bits: push-buffer byte length, or 0 |
| `#fbb881da` | Byte offset of the indices (or of the push buffer) in the `.ivd` |
| `#0cdffa25` | Byte offset of vertex 0 in the `.ivd`. Indices are relative to it |
| `num-vertices` | Vertex count (≥ largest index + 1) |
| `#0bdc6e74` | Skinned batches: which of the mesh's palettes to use (0, 1, ...). −1 for rigid batches |
| `#e80dae68` | Skinned batches: weights used per vertex (1–4) |

## Indices

If the high half of `num-indices` is **zero**, the batch has `count` raw
u16 indices at `#fbb881da`.

If it is **non-zero**, it is the byte length of an **NV2A push buffer** at
`#fbb881da`, which the game sends straight to the GPU. Walk it as a
sequence of method headers:

```
header = u32
length = (header >> 18) & 0x7FF      # data dwords that follow
method = header & 0x1FFC
```

| Method | Meaning | Data |
|---|---|---|
| `0x1800` | ARRAY_ELEMENT16 | each dword holds two u16 indices (low half first) |
| `0x1808` | ARRAY_ELEMENT32 | one u32 index per dword |
| `0x17FC` | BEGIN/END | primitive type; skip |
| others | — | skip `length` dwords |

Join the indices from all `ARRAY_ELEMENT` packets and cut the list at
`count`. The padding in the last 16-bit pair is the reason for the cut.

### Triangles

- **List**: consecutive groups of three.
- **Strip**: triangle *i* is (*i*, *i*+1, *i*+2). Swap the first two on
  odd *i* to keep the winding consistent, and drop degenerate triangles
  (any two indices equal). The degenerates join separate strips together.

Keep the index order when converting to another coordinate system: face
normals computed from (a, b, c) agree with the stored vertex normals for
more than 99% of triangles.

## Vertex layouts

`vertex-type` selects a layout from a table in `default.xbe` at virtual
address `0x3E2300`: 8-byte entries of (vertex declaration pointer,
stride), indexed through a switch statement at code address `0x95B40`.
The declarations use NV2A type codes: the low nibble is the component
type and the high nibble is the component count.

| `vertex-type` | Stride | Layout | Used by |
|---|---|---|---|
| `#1fe75072` | 24 | pos F32×3 @0, normal NP3 @12, uv F32×2 @16 | plain static meshes |
| `#e90647a9` | 32 | as above + normalized S16×4 @24 (a tangent-frame quaternion; not needed for import) | normal-mapped static meshes |
| `#13d18cfc` | 32 | pos, NP3 @12, uv @16, U8×4 weights @24, U8×4 bone slots @28 | skinned meshes |
| `#e7fd942a` | 32 | pos, NP3 @12, uv @16, U8×4 @24, NP3 @28 | 8 batches on the whole disc; the meaning of the extras is unknown |
| `#ef44f398` | 32 | terrain (below) | terrain meshes |
| `#0ade1ce7` | — | — | 1 batch on the disc; the game rejects it as well |

### NORMPACKED3 (NP3)

A u32 holding three signed fields, starting from the least significant bit:

| Bits | Component | Scale |
|---|---|---|
| 0–10 | x, signed 11-bit | /1023 |
| 11–21 | y, signed 11-bit | /1023 |
| 22–31 | z, signed 10-bit | /511 |

Normalise the result afterwards.

### Skinning

For skinned vertices (`#13d18cfc`):

- **Weights** are bytes / 255. Use only the first `#e80dae68` weights.
  With a single weight, treat it as 1.0. Normalise the sum to 1.
- **Bone slot bytes** store `5 × slot + 1`, so `slot = (byte − 1) / 5`.
  The factor 5 is probably the size of a matrix-palette entry in shader
  constant registers.
- A slot indexes one of the mesh's **palettes**: the batch's `#0bdc6e74`
  picks `mesh/#f1330520[n]`. Its `#e95785cb` list maps slot → index into
  the character archetype's `parts` (see [Archetypes](archetypes.md)).

Large characters have 2–4 palettes, because the NV2A can hold only a
limited number of bone matrices per draw. Using only the first palette
pulls those characters apart when they animate. A rigid batch inside a
skinned mesh belongs entirely to the root part.

Lower LODs use the same palette scheme, so they skin to the same bones.

### Terrain vertices (`#ef44f398`)

| Offset | Type | Meaning |
|---|---|---|
| 0 | S16 s0, S16 s1 | packed grid position (below) |
| 4 | NP3 | normal |
| 8 | F32×2 | uv (layer texture) |
| 16 | F32×2 | uv2 |
| 24 | normalized S16×3 | unknown |
| 30 | U8 | unknown; probably shading |
| 31 | U8 | probably the splat layer's blend alpha |

The position comes from the terrain's size, which is stored in the level
(see [Levels](levels.md#terrain)). With `width` in 16-cell blocks and
`cell` in metres:

```
m = 8 × width + 1
x = sign(s0) × (|s0| mod m) × cell
z = sign(s1) × (|s0| div m) × cell
y = |s1| / 16
```

This matches every terrain block's min/max height on every level (≥ 95%
of blocks, with the misses explained by the 1/16 m height step). It also
matches the objects placed on the tutorial level. The meaning of bytes 30
and 31 is not confirmed. Using byte 31 as the alpha of the upper layers
gives plausible results.

## Validation

46,852 of the 46,853 batches across all 56 bundles decode, with indices
in range and all data inside the `.ivd`. The one failure is the
`#0ade1ce7` batch.
