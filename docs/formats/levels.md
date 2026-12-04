# Levels, object types and the string table

Reference code: [`level.py`](../../bruteforce_blender/bfassets/level.py),
[`assets.py`](../../bruteforce_blender/bfassets/assets.py) (`_add_objecttypes`, `_add_strings`).
Research script: [`tools/research/terr.py`](../../tools/research/terr.py).

## Placements (`levels-*.xmb`)

Each element of a level document that has a `#ff8051ee` attribute
places one object. The attribute names the **object type**. The element
tag gives the kind of placement: `game-object`, `character-object`,
`inventory-object`, and so on. The placement's transform is given by one
of:

- `transform`: 12 floats. A 3×3 rotation in row-vector order, then a
  translation. As a column-vector matrix, M = [R^T | t].
- `position`: 3 floats (translation only).

Elements may also carry a `name` (an instance name hash).
`parent type=1/2` links occur only on lights and effects.

What is placed but has no model: world, cover and alert points, spawn and
sound triggers, effects, lights, cameras, particle sheets (`#fe33c7b7`), an
emitter type (`#0187c4d3`) and an e16 weapon type with no mesh.
`plate-detector` and `proximity-detector` volumes refer to collision
shapes.

Height checks:

- On the tutorial level, 948 of 966 placements sit above the decoded
  terrain, and 796 are within 1 m of it. The median is 0.22 m below the
  surface, because pivots sit slightly in the ground.
- Props far above the terrain are on platforms, such as the m01_a
  treehouses at about 95–120 m. Props far below it are in underground
  areas, such as the m09_b/c tunnels about 100 m down.
- `#fda9208e`'s root part is a one-triangle marker 140 m down. This is in
  the data, not a decoding error.

## Terrain

```
terrain  mesh-name=<terrain mesh>  width=<blocks>  length=<blocks>  #e023cdc9=<cell size, m>
  blocks  #051ac63e=<collision shape>  min-height  max-height
  …
```

`width` and `length` are in blocks of 16 cells, and `#e023cdc9` is the
cell size in metres (2 m on most levels). The terrain mesh has **one
geoset per splat layer**, each with its own material and one batch per
block. Its vertices use the packed `#ef44f398` layout, which needs `width`
and the cell size to decode (see
[Meshes: terrain vertices](meshes.md#terrain-vertices-ef44f398)). With
`m = 8·width + 1`, a width of 8 gives m = 65, and the vertices span ±64
cells (±128 m at 2 m cells): the whole level.

Layers above the first are drawn over the lower ones using a per-vertex
blend value, probably vertex byte 31. The importer offsets each layer by
1 mm to avoid z-fighting.

Each `blocks` entry also names a collision shape in level space. Together
these shapes cover exactly the terrain mesh's bounds. Invisible walls are
in `#12020dbb/blocker` (`physics-id`, `transform`,
`#051ac63e=<shape>`). See [Collision](collision.md).

## Object types

Object types are defined in `objecttypes-*.xmb`. An object type is a gameplay class (a prop, pickup, weapon, character,
...) that points to the archetype it shows. Entries are `#e275fb80`
elements, which may be nested (a type derived from another):

```
#e275fb80  [mesh-name=<archetype>]  [motion-archetype="ms_x"]  [stringtable-name | #1dd3a49d]
  base  name=<type name>  mesh-name=<archetype>  object-type=<enum>  stringtable-name=<string id>
```

To resolve an entry:

- **Type name**: the first `base` (inside this entry, not inside a nested
  entry) that has a `name`.
- **Archetype**: the first `base` with a `mesh-name`. If there is none,
  use the entry's own `mesh-name` (295 placed props across the maps need
  this). If neither exists, the archetype has the same name as the type.
- **Class**: the `object-type` enum index on a `base`:

  | Index | Class |
  |---|---|
  | 0 | debris |
  | 2 | prop |
  | 3 | character |
  | 4 | light |
  | 12 | camera |
  | 17 | effect |
  | 19 | pickup |
  | 20 | weapon |
  | 30 | decal |

  The indices were matched by comparing what each class contains. Other
  values occur but have not been named.
- **Motion set**: `motion-archetype` is plain text naming
  `characters/<value>.xmb` (see
  [Animation](animation.md#finding-a-models-motion-set)).
- Character attributes `#f9d94425`, `#00c51907` and `#e2ab97b1` are HUD
  icon textures, not skins.

## Display names

Asset names exist only as hashes, but object types point into the English
string table:

```
common/stringtable/string-table-en.xmb
string-dictionary
  <entry>  id=<string id hash>  value="text"
```

Props, weapons and pickups use `stringtable-name`. Characters use
`#1dd3a49d`. The text can contain formatting codes (`^c1`, `^f(`, `)`)
that should be stripped. "NO NICE NAME" is a placeholder that the
developers left unfilled. For example, archetype `#1f1ff7c1` is named
"Brutus" through its object type.

Across the disc, about 2,000 of the 6,350 top-level models get a name this
way. Scenery has no string-table entry. The importer names it after its
class and hash instead (`prop_15cfea1e`).
