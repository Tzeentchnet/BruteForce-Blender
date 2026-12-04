# Archetypes: models, skeletons and hardpoints

Reference code: [`archetypes.py`](../../bruteforce_blender/bfassets/archetypes.py),
[`xform.py`](../../bruteforce_blender/bfassets/xform.py).
Research scripts: [`tools/research/skel.py`](../../tools/research/skel.py),
[`chars.py`](../../tools/research/chars.py).

An **archetype** is a model definition: its meshes (LODs), its parts and
joints if it is built from several pieces, its hardpoints and its
collision shape. Object types and levels refer to archetypes by name.

## Descriptor tree

```
archetype-library
  archetype  name=<archetype>
    meshes
      mesh  mesh-name=<mesh>  lod-switch=<float>     LOD0 (most detailed) first
      mesh  …
    parts                                            compound models only
      part  part-name=root  archetype-name=<part archetype>
      part  part-name=<…>   archetype-name=<…>
    joints
      joint  parent-part=<part name>  child-part=<part name>
        #002cbac5  type=…
          parent-point   float×3
          child-point    float×3
          orientation    float×4 (w, x, y, z)
          axis           float×3
    hardpoints
      hardpoint  name=<…>
        point         float×3
        orientation   float×4 (w, x, y, z)
    #f3f067ad  #051ac63e=<collision shape>          simple models and parts (own space)
    #01fcdabb  #051ac63e=<collision shape>          compound models (model space)
    #e4b822af  float×12                             on character part archetypes: inverse bind matrix
```

## LODs

`meshes/mesh` lists the levels of detail, **most detailed first**.
`lod-switch` is the switch-distance factor, and it is 0 on the last LOD.
Compound parts and characters' skinned meshes have their own LOD lists.
Brutus, for example, has 4 skin LODs, going from 4,577 to 563 vertices.

## Kinds of model

The game does not mark the kind of model. It follows from what the
archetype contains:

| Kind | Recognised by | Geometry |
|---|---|---|
| **Simple** | no `parts` | the archetype's own LOD0 mesh, in model space |
| **Rigid compound** (doors, turrets, trees, vehicles) | `parts`, and no part archetype has `#e4b822af` | each part archetype's own mesh, in that part's space, placed by the joints |
| **Character** | `parts`, and the part archetypes have `#e4b822af` | the top archetype's own mesh, skinned to the parts (see [Meshes: skinning](meshes.md#skinning)) |

The first part is always `root`. A **top-level** archetype is one that no
other archetype uses as a part and that has a mesh or parts. These are
the models worth listing: there are about 6,350 on the retail disc.

## Rigid compound joints

Each joint hangs a child part off its parent. The child's rest transform
relative to its parent is:

```
local(child) = T(parent-point + child-point) · R(orientation)
```

The child-point is the child's offset **in the parent's space**. It is
not a pivot in the child's own space. Two other readings were tried,
T(parent-point)·R·T(−child-point) and R·T(child-point), and both scatter
the pieces of trees and other compounds by up to 100 m. With the formula
above, the summed gaps between parts across all 194 rigid compounds on the
disc fall from 1,035 m to 358 m. The trunk of the m01_a jungle tree
`#eddffb79` then runs continuously from −18 m to 96 m, and mirrored copies
(e34 `#0baf091a`, m07_c `#093199f8`) land on their partners.

The global rest transform of a part is the product of the local transforms
from the root down. Character joints have a child-point of zero, so this
formula is consistent with characters too.

## Character skeletons

Each part archetype of a character carries `#e4b822af`: 12 floats making
an **inverse bind matrix**, laid out as 4 rows of 3. Rows 0–2 are the
rotation R and row 3 is the translation t, in the row-vector convention.
The part's global bind transform is:

```
rotation = Rᵀ
position = −t · R
```

The joint's `parent-point` equals the local bind translation exactly,
which confirms this reading.

- Bones point along their local **−X** axis. Tools whose bones point along
  +Y (such as Blender) need a fixed axis change. The importer uses
  `bone frame = bind · S`, with S a +90° rotation about Z.
- Use the skeleton's global binds directly for characters. For rigid
  compounds, build the globals from the joint chain.
- If a joint names an unknown part, or the joints form a cycle, the
  reference code hangs the part off the root. This does not happen on
  the retail disc.

## Hardpoints

`hardpoints/hardpoint` gives a named attachment frame (for example
`left_hand` = `f8474385` and `right_hand` = `1d4b6d69`), as `point` and a
w-first `orientation`. A hardpoint is in the space of the archetype it is
declared on: the top archetype for the root, or a part archetype for that
part. The two hand hardpoints were used to confirm the coordinate system
(right hand at +X, facing −Z).

## Collision references

See [Collision](collision.md#where-shapes-are-used).

- A simple archetype, and each part archetype, names its shape with
  `#f3f067ad/#051ac63e`, in its own space.
- A compound archetype names a model-space shape with `#01fcdabb/#051ac63e`.
  This shape often covers only part of the model, for example a gate's
  base.
