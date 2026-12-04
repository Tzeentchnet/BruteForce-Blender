# Handoff: real model / material / animation / map import

Goal (from the user): import real **models, animations, materials and maps**.
Drop the empty "descriptor proxy" Empties (e.g. "Animation descriptor_…")
and the per-document JSON Text dumps, which aren't useful.

Status (2026-12-03): **done, version 0.3.0.** The proxies and Text dumps are
gone; models, materials, textures, animations and maps import for real. The
pure decoders live in `bruteforce_blender/bfassets/` (`geometry.py`,
`textures.py`, `xform.py`, `archetypes.py`, `animation.py`, `level.py`, and
`assets.py`, the cross-library index); `brute_import.py` is the Blender
layer. `tests/blender_iso_e2e.py` passes on six bundles (tutorial, m01_a,
e06, mp1, mp_common, common), each importing in 2–11 s. The format notes
below are kept as the reference; see "Found while implementing" and "Open
ends" at the end.

Research scripts (scratch quality, not part of the add-on) are in
`tools/research/`. `bf.py` loads bundles from
`F:\GitHub\BruteForce\game\disc\data` and names from
`F:\GitHub\BruteForce\build\assets\name-candidates.json`; `survey.py`
validates every mesh batch on the disc.

## Name hashes resolved this session (confirmed by hashing)
`batch`=fde50e9f, `geosets`=01283274, `meshes`=ea783362, `parts`=e487418a,
`joints`=1dc52ccb, `joint`=151ace78, `num-indices`=0fdf830e,
`num-vertices`=0c368bc2, `normalmap`=ed0b519d, `detail`=17fc684a,
`emissive`=e01baa40, `specular`=16e7f952, `shininess`=e1664805,
`address-u`=1c82a17b, `address-v`=078bf0c1, `anisotropic`=e0415675,
`left_hand`=f8474385, `right_hand`=1d4b6d69.
Add these to `_KNOWN_NAMES` in `descriptors.py`.

## Coordinate system
The game is **right-handed and Y-up**. Characters face -Z, with the right hand
at +X (checked with the left_hand/right_hand hardpoints, foot→toe direction and
face vertices). Convert to Blender with (x, y, z) → (x, -z, y), as glTF does.
It is a pure rotation, so **keep the triangle index order**: face normals
from (a, b, c) agree with the stored normals for >99% of triangles. Quaternions
in descriptors (joint/hardpoint `orientation`) are **w-first** (identity is
[1,0,0,0]). D3D UVs have their origin at the top left, so flip v and the
image rows.

## Meshes (`objects-*.xmb` + `.ivd`)
`mesh-library` attributes: `#ed4c66fd` = .ivd size; `#085e25da` = start of
the vertex area (the index area comes before it).
`mesh` → `geosets` → `geoset` (material-name, radius `#1ab09530`, centre
`#e99750a9`) → `pvvj-boxing` → `batch` elements with:
- `#1a7eec9f`: `#1d62e437` = triangle strip, `#0e7ab726` = triangle list.
- `num-indices` (`#0fdf830e`): low 16 bits = index count. If the **high 16
  bits** are nonzero, they give a byte length, and `#fbb881da` points at an
  NV2A push buffer of that length: parse its headers (`(count<<18)|method`,
  method 0x1800 = ARRAY_ELEMENT16 with 2 indices per dword, 0x1808 =
  ARRAY_ELEMENT32, 0x17FC = BEGIN/END), then truncate to the count.
  Otherwise there are raw u16 indices at `#fbb881da`.
- `#0cdffa25` = byte offset of the vertex base; indices are relative to it.
  `num-vertices` ≥ max index + 1.
- `#0bdc6e74` = which of the mesh's bone palettes a skinned batch uses
  (0, 1, …; -1 for rigid batches); `#e80dae68` = number of weights per
  vertex (1–4).
- Strips: skip degenerate triangles and swap the winding on odd i.

Vertex layouts come from the XBE table at VA 0x3E2300: 8-byte entries of
(decl ptr, stride), indexed through the switch at code 0x95B40. Formats are
NV2A codes: low nibble = type, high nibble = component count.

| vertex-type | stride | layout |
|---|---|---|
| `#e90647a9` | 32 | pos F3 @0, normal NORMPACKED3 @12, uv F2 @16, normalized short4 @24 (tangent quaternion; ignore) |
| `#1fe75072` | 24 | pos F3, normal NP3 @12, uv F2 @16 |
| `#13d18cfc` | 32 | pos F3, NP3 @12, uv @16, ubyte4 weights @24, ubyte4 bone slots @28 (skinned) |
| `#e7fd942a` | 32 | pos F3, NP3, uv @16, ubyte4 @24, NP3 @28 (8 batches on the whole disc) |
| `#ef44f398` | 32 | terrain, see below |
| `#0ade1ce7` | – | 1 batch on the disc; the game also rejects it (skip) |

NORMPACKED3: x = signed 11 bits (/1023), y = signed 11 bits (/1023), z =
signed 10 bits (/511), from the LSB. Result: **46,852 of 46,853 batches across
all 56 bundles validate** (indices in range, data in bounds).

Skinned bone index byte = 5·slot + 1. A slot indexes one of the mesh's
palettes, `mesh/#f1330520/#e95785cb` (a list of part indices into the
character archetype's `parts`). A mesh can have several `#f1330520`
palettes (2–4 on big characters, e.g. `#1f1ff7c1` in common); each batch
picks one with `#0bdc6e74`. Using only the first one (0.3.0) tore those
characters apart when animated.

## Archetypes (`archetype-library`)
- `meshes` lists LODs (`mesh-name`, `lod-switch`); **the first one is the most
  detailed**.
- Rigid compound: `parts` (`part-name`, `archetype-name`; the first one is
  `root`) plus `joints` → `joint`(parent-part, child-part) → `#002cbac5`
  (type; `parent-point`, `child-point`, `orientation` wxyz, `axis`).
  Child local transform = T(parent-point + child-point)·R(orientation)
  (fixed in 0.3.5; see "Rigid compound joints" below).
- Character: each part's archetype has `#e4b822af`, 12 floats = an
  **inverse bind matrix**: R = rows 0–2, t = row 3. Bone global bind is
  rotation Rᵀ and position -t·R. The joint `parent-point` equals the local
  bind translation exactly. Bones point along local -X.
- `hardpoints/hardpoint` (name, `point`, `orientation` wxyz) sit in their part's
  space.
- `#f3f067ad`/`#01fcdabb` `#051ac63e` → collision shape in the `.ipn`
  (`#104db1cd` library). See "Collision (0.4.0)".

## Textures (`textures-*.tex`): done, see `bfassets/textures.py`
`optimized-texture/#1b8535f0`: name, format (Xbox D3DFORMAT), `#120336ef`
= mip count, width, height, offset, size. Level 0 comes first. L8/A8/P8/
A8R8G8B8/X8R8G8B8 are Morton-swizzled; DXT1 (12), DXT2/3 (14) and DXT4/5 (15)
are plain blocks. **P8 textures (format 11) are normal maps**. Their palette
is 256 BGRA entries at XBE VA **0x3BA968** (the game copies it at code
0x2857BE; entry 255 = flat (128,128,255)). Read it from the user's
`default.xbe` (`xbe_normal_palette`); never ship it. Contact sheets of
decoded DXT/P8/A8 textures looked correct. Negative formats (-12 etc.,
probably cube maps) are unsupported. Textures can live in the bundle or in
`common.tgz`, so the importer must load common's libraries too.

## Materials (`materials-*.xmb`)
`material` (name, `type`) → `#060d1a30` → `textures/texture` (`param-id`,
`texture-name`, address-u/v) and `#f39d8b9b/constant` (`param-id`, values).
Slots: `color` (DXT), `normalmap` (P8), `alpha|…` (A8), `emissive`,
`detail`. Constants: ambient, color, specular, shininess, blend-mode.
Type `#eb58ab52` (189 entries) has no textures (likely not rendered or
collision). Plan: Principled BSDF with color → Base Color, normalmap →
Normal Map node, and an A8 alpha slot → Alpha.

## Animation (`animations-*.xmb` + `.chnl`)
`#f1b71e33` holds `channel/#1b8535f0`: name, data-type, frame-type, offset,
size, num-frames, interval `#f63f0f49`, compressed.
- frame-type `#f8b95953` = uniform frames (dt = `#f63f0f49`); `#00ad833c` =
  keyed, each key = f32 time followed by the value.
- data-type `#06677bcb` = quaternion as 3×int16/32767 (x, y, z), with
  w = +√(1−x²−y²−z²). `#f36d8810` = float3 position. `#06901441` = float3 +
  compressed quaternion (18 bytes). `#007162cc` = events (time, hash).
  `#fed99c09` = scalar.
- `#1517d698/archetype-set` (name) → `archetype` = one motion (name,
  duration, root-height) → `target` (type `#1e2160b3`, `name` = part name,
  `data-channel` = channel name).
- Values are **absolute local rotations**: local = T(parent-point)·R(q), and
  a position channel (root) replaces the translation. This was verified by FK:
  walk strides and crouch look right, and wxyz/abs scored far better than the
  other variants. Match sets to skeletons by bone-name overlap (e.g. set
  `#09af546b` ↔ archetype `#15cfea1e` in mp_common/dm, with 42/42 bones).

## Maps (`levels-*.xmb`)
- Placements: elements with `transform` (12 floats: 3×3 rotation rows + translation,
  row-vector convention) or `position`. `game-object`/`character-object`
  `#ff8051ee` = object-type name. In `objecttypes-*`, an entry `#e275fb80`
  with a nested `base name=…` equal to an archetype name means the same model.
  Characters use `base mesh-name=…` (archetype) and `motion-archetype=ms_*`.
  Tutorial objects sit on the decoded terrain (median dy 0.03 m).
- Terrain: `terrain` (width, length in 16-cell blocks, `#e023cdc9` = cell
  size in metres, `mesh-name`, `blocks` with min/max-height). The terrain mesh
  has one geoset per splat layer (its own material, one batch per block).
  Vertex `#ef44f398`: SHORT2 (s0, s1) @0, NP3 normal @4, uv F2 @8, uv2 F2 @16,
  normalized short3 @24, 2 ubytes @30 (b31 is probably blend alpha; b30
  probably shading; unconfirmed). **Position**: with m = 8·width + 1:
  x = sign(s0)·(|s0| mod m)·cell, z = sign(s1)·(|s0| div m)·cell,
  y = |s1|/16. This matches block min/max heights on every level
  (≥0.95, with misses from 1/16 m quantisation) and the tutorial objects.

## Found while implementing (2026-12-03)
- **Material types are named in `default.xbe`** (found by hashing its
  strings and brute-forcing `BF_<letters>_rtMaterial`): `#eb58ab52`
  `BF_GameMaterial`, `#0eb77796` BF_C, `#e938eea6` BF_CS, `#eae6073b` BF_CSB,
  `#1df292a1` BF_CES, `#0e7658e4` BF_CESB, `#02dca948` BF_CA, `#f6e8f81b`
  BF_CAN, `#1c5f7aab` BF_CAS, `#f539fe8c` BF_AE (all `_rtMaterial`),
  `#0ec4edf0` BF_DetailTextureBlend, `#0f8904b9` BF_OceanMaterialBase,
  `#0112da6f` BF_PowerupMaterial. Letters: C colour, A alpha, S specular,
  E emissive, B bump, N normal.
- **Meshes name `BF_GameMaterial`s**, which hold no textures (the factory at
  code 0x9FF20 makes a 0x18-byte object). In all 61 material libraries on the
  disc, materials strictly alternate game/render (`(GR)*`), and the render
  material right after a game material is the one drawn: this textures every
  character correctly. No name relation was found (no ≤3-character suffix,
  no shared hash), so the pairing is by position.
- The colour map's alpha is opacity only for `A` types; for `S` types it is a
  gloss mask (using it as opacity made characters see-through).
- Character objecttype attributes `#f9d94425`/`#00c51907`/`#e2ab97b1` are HUD
  icon textures and `#1dd3a49d` is a string-table id, not skins.
- A character's motion set is found exactly: objecttype `motion-archetype`
  = `ms_x` names `characters/ms_x.xmb`, whose `motion-sequence name` is the
  `archetype-set` name. Rigid compounds' sets are named after the archetype.
- Terrain `m = 8·width + 1` with `width` in blocks gives 65 for width 8, and the
  vertices then span ±64 cells (±128 m at 2 m cells), the full level.
- Bone frame in Blender = `C·bind·S` with S = Rz(+90°) (bone +Y → game −X);
  pose basis = `S⁻¹·rest_local⁻¹·anim_local·S`. Renders of walk/aim/kneel
  motions look right.
- Tutorial placements raycast onto the terrain: 948 of 966 are above it, 796
  within 1 m (median 0.22 m below the surface: pivots sit slightly in the
  ground).
- Blender 5.2 actions: create with `action.slots.new`, `layers.new`,
  `strips.new(type="KEYFRAME")`, `strip.channelbag(slot, ensure=True)`;
  `action.fcurves` no longer exists.

## Display names (0.3.2)
Asset names are only stored as hashes, but object types point at the English
string table (`common/stringtable/string-table-en.xmb`, `string-dictionary`
→ entries with `id` + `value`) via `stringtable-name` (props, weapons,
pickups) or `#1dd3a49d` (characters). The importer names a model after the
object type that shows it (`AssetLibrary.archetype_display_name`) and a
placement after its type, so `#1f1ff7c1` imports as "Brutus". About 2,000
of 6,350 top-level models across the disc get a name: characters, enemies,
weapons and pickups. Scenery has no string-table entry and keeps
`model_<hash>`. The hashes stay in the `bruteforce_archetype` /
`bruteforce_object_type` / `bruteforce_placement` custom properties.

Scenery (0.3.3): the original archetype strings are not on the disc (every
string in the bundles and `default.xbe` was hashed against them; only
`io_tablet` matched). A dictionary attack (`io_`/bundle prefixes × English
words × `_a`/`01`/`_lod0` suffixes, C cracker) recovered only `io_statuec`,
`io_statued`, `io_tablet`, `io_mushroom_lod0`, `e13_lava`, `e40_lava` and
`campfire`, now in `_KNOWN_NAMES`. Bigger searches only add collisions
(32-bit hash, ~4,000 targets). Meshes are named `<archetype>-lod0`/`-lod1`,
but that cannot verify a guess: a mesh hash follows from the archetype hash.
Unnamed models are now prefixed with their object class (`prop_`, `debris_`,
`pickup_`, `light_`, `decal_`…, from the object type's `object-type` enum)
instead of `model_`; placements take their model's name. The string table's
placeholder "NO NICE NAME" counts as no name.

Names file (0.3.4): `load_names_file` takes plain-string values as user
labels (override everything; lists stay hash-checked candidates).
`collect_renames` compares each model/material/placement's name with its
`bruteforce_import_name` property and `export_scene.bruteforce_names` merges
the renames into the JSON (`save_names_file`). A renamed placed copy names
its model (`bruteforce_model`). The e2e test does a rename → save → re-import
round trip on tutorial.

## Rigid compound joints (0.3.5)
Up to 0.3.4 a joint was read as T(parent-point)·R·T(−child-point), which
scattered the parts of trees and other rigid compounds: the m01_a jungle
trees' trunk segments, roots and canopies ended up 100+ m apart, some under
the ground. The child-point is the child's offset in the parent's space:
local = T(parent-point + child-point)·R(orientation). With it the trunk of
the m01_a tree `#eddffb79` runs continuously from −18 m to 96 m with the
canopy pieces at ~120 m, mirrored copies (e34 `#0baf091a`, m07_c
`#093199f8`) land on their partners, and the summed gaps between parts over
all 194 rigid compounds drop from 1035 m to 358 m (T(cp)·R beat R·T(cp) and
the swapped reading). Character joints have child-point 0, so characters
are unchanged. Rigid compounds' position channels start at 0, so a position
channel is added to the child-point: T(position + child-point)·R(q).

## Map scan (0.3.6)
A scan of all 53 map bundles (every placement: model, parts, meshes,
materials, textures, height over the terrain) found two loader bugs:
- **Object types with `mesh-name` on the entry itself** (`#e275fb80`
  attributes, not a nested `base`) were not resolved: 295 placed props
  (rocks etc.) were missing across the maps. The base's mesh-name still
  wins when both exist.
- **Animated textures** (`texture-library/animated-texture`: name, fps
  `#e6375a47`, `frames/frame` with `frame-number` and `#1ef06846` = index
  into `frame-textures/frame-texture` names) were not loaded, so materials
  naming them (e.g. `#e757ea7c` in e05/e40/mp4) lost their colour map. The
  name now stands for its frame 0 texture (no flipbook animation yet).

Not bugs: what is left unplaced is markers and triggers (world/cover/alert
points, spawn/sound triggers), effects, lights, cameras, particle sheets
(`#fe33c7b7`), an emitter type (`#0187c4d3`) and an e16 weapon type with no
mesh. Props far above the terrain are on platforms (the m01_a treehouses at
~95–120 m); props far below are underground areas (the m09_b/c tunnel system
~100+ m down). Parent links (`parent type=1/2`) occur only on lights and
effects. `#fda9208e`'s root part is a one-triangle marker 140 m down, by
design. Data gaps in the game files: materials `#eb43ce07` (m04_a, m07_a,
m07_c) and `#0c6ac41d` (the `#e9e61b85` pickup in mp/sdm/m09) are named by
meshes but defined nowhere on the disc; m02_a materials name texture
`#0cb37e27`, which only e01/e05 ship.

## Liquid materials (0.3.7)
The white patches in e01 were swamp pools: a 32 m plane (`#fc79b922`)
whose render material (type `#f124a774`, 12 materials) has no `color`
slot. Its textures sit in `texture-0` and `texture-1` (a dark swirling
liquid and a murky green layer, DXT3) with `texture-scale`, `blend-mode`
and small scroll-speed constants: two scrolling layers. `BF_OceanMaterialBase`
uses the same two slots plus a 128×1 ramp (`#0b85cb09`). Type `#06591b8a`
(the ~350 m e05/e40 sea plane) has six unnamed slots: a 256² surface,
wave/foam masks and 128×1 ramps. About 190 placements on the disc use
these, and all imported white. Now a material whose textures are all in
unknown slots mixes `texture-0` and `texture-1` 50/50 (roughness 0.2), or
falls back to its largest 2-D texture. Scrolling and the ramps are not
reproduced.

## Collision (0.4.0)
`objects-*.xmb` holds a `#104db1cd` library (`data-file` = the `.ipn`) of
`#f3f067ad` entries: `name`, `#e9e44859` = byte offset of the shape. Shapes
can be shared (several names, one offset). A shape:

- +0: 32-byte header (centre float3, a float, extents float3?, then a key);
  +32: u32 size, 12 zero bytes. The size covers a whole single-hull shape
  but not every multi-polytope shape: do not rely on it.
- +48: polytope records back to back: `u32 vertex_offset` (from the record
  to the pool), `u32 tree_offset` (type 5 only, from the record to its own
  triangle tree, which lies after the pool), `u32 flags` (low byte **4** =
  convex hull, **5** = triangle soup; the next byte looks like 3V-3 for
  hulls), `u32 triangle_count`. Then 16-byte triangles: a u32 key and three
  u32 whose **low 16 bits are vertex indices** (high bits: edge links).
- The vertex pool (float4, w = 0) starts where the records end; every
  polytope of a shape uses the same pool. After it, a bounding-volume tree
  (32-byte nodes; leaves point back at polytopes with negative offsets) that
  the importer ignores.

Checked over every shape on the disc: 17,416 unique shapes (14,229 hulls
only, 3,187 with soups), 2.44 M triangles, all walk cleanly to their pool.
Spaces (checked by bounds): a simple archetype's shape (`#f3f067ad` on the
archetype) is in mesh space; a compound's `#01fcdabb` shape is in model
space (often covers only part of the model, e.g. a gate's base); parts carry
their own `#f3f067ad` in part space. Levels name shapes in the same library:
`terrain/blocks` (`#051ac63e`, level space: their union is exactly the
terrain mesh's bounds) and `#12020dbb/blocker` (`physics-id`, `transform`):
invisible walls. Level `plate-detector`/`proximity-detector` volumes also
name shapes; they are not imported.

## LODs (0.4.0)
`meshes/mesh` lists LODs most detailed first (`lod-switch` is the switch
distance factor, 0 on the last). Compound parts and characters' skinned
meshes have their own LOD lists (Brutus: 4 skin LODs, 4577 → 563 vertices);
lower LODs use the same palette scheme, so they skin with the same bones.

## Asset catalog (0.4.0)
`bfassets/catalog.py` indexes a disc image (or one loose bundle) for the
sidebar's asset browser: `AssetLibrary(index_only=True)` reads only
descriptors (no `.ivd/.tex/.chnl/.ipn`, no materials or textures), `common`
once (`derived()` copies it per bundle). The whole retail disc takes ~30 s
and lists 6,406 rows: 153 characters, 749 weapons, 1,310 pickups, 3,147
props, 484 debris, 509 other, 54 maps (no unreadable bundle). The JSON
(~0.7 MB) is saved in the add-on's user folder (`catalogs/catalog-<path
hash>.json`) and is valid while the file's size and mtime match. The UI
(`ui.py`) builds it on a worker thread and polls with a timer; the
preferences are mirrored to `settings.json` there, restored by a timer after
registration (preferences are not reachable during `register`).
`import_catalog_asset` imports one row; the last loaded library is cached so
importing several assets of one bundle reads it once.

## Open ends
- Animated textures import as their first frame only; liquid layers do not scroll.
- Lights, cameras, sky placement and non-model level entries (triggers, AI
  points, detector volumes) are not imported. Collision surface types
  (triangle keys, `physics-id`) are not mapped to anything.
- `common.tgz` characters refer to a few textures that live in mission
  bundles; importing `common` alone warns about them.
- Normal-map green channel is flipped on the assumption the maps are
  DirectX convention; not checked against an in-game capture.
- Terrain blend bytes (30 = shade?, 31 = blend alpha?) are still unconfirmed;
  the upper layers use byte 31 as alpha.
- `splash_screen` names a terrain mesh that is in no library: it imports
  nothing.
- `tools/audit_iso.py` and `descriptors.py` still describe the 0.1/0.2
  proxy importer (kept for the audit's descriptor checks).
