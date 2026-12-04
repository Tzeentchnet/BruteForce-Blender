# Animation (`animations-*.xmb` + `.chnl`)

Reference code: [`animation.py`](../../bruteforce_blender/bfassets/animation.py),
[`assets.py`](../../bruteforce_blender/bfassets/assets.py) (`_add_animations`).
Research script: [`tools/research/anim.py`](../../tools/research/anim.py).

## Descriptor tree

```
animation-library
  #f1b71e33                          channels; data-file = "animations-….chnl"
    channel
      #1b8535f0
        name                         channel name hash
        data-type                    value kind (table below)
        frame-type                   uniform or keyed
        offset, size                 byte range in the .chnl
        num-frames
        #f63f0f49                    frame interval in seconds (uniform channels)
        compressed
  #1517d698                          motion sets
    archetype-set  name=<set>        one set per skeleton
      archetype  name=<motion>  duration  root-height     one motion
        target  type=#1e2160b3  name=<part name>  data-channel=<channel>
        target  …
```

(The `#1b8535f0` group child holds the attributes of `channel`,
`archetype-set`, `archetype` and `target`. Check the element itself as
well.)

## Channels

| `frame-type` | Layout |
|---|---|
| `#f8b95953` uniform | `num-frames` values, `#f63f0f49` seconds apart (1/30 s if missing) |
| `#00ad833c` keyed | `num-frames` × (f32 time in seconds, value) |

| `data-type` | Value | Bytes |
|---|---|---|
| `#06677bcb` | rotation: 3 × S16 / 32767 = (x, y, z), w = +√(1 − x² − y² − z²) | 6 |
| `#f36d8810` | position: F32 × 3 | 12 |
| `#06901441` | position F32 × 3, then a rotation as above | 18 |
| `#007162cc` | event: (time, hash) | — |
| `#fed99c09` | scalar | — |

w is always positive, so the rotation track may flip hemisphere from one
frame to the next. Flip signs to keep consecutive quaternions continuous
before interpolating. Event and scalar channels are not used by the
importer.

## Applying a motion

A motion's `target` elements of type `#1e2160b3` each bind one part (bone)
to a channel. A part can have a rotation channel and a position channel.
In that case, merge them on the union of their key times.

Channel values are **absolute local transforms** of the part, not offsets
from the rest pose:

```
local(part, t) = T(translation) · R(q(t))
translation    = position(t) + child-point    if the part has a position channel
               = rest local translation        otherwise
```

For characters, the child-point is zero, and the rest translation is the
joint's `parent-point`. Usually only the root has a position channel.

Rigid compounds' position channels start at 0, so the child-point has to
be added back (see
[Archetypes: joints](archetypes.md#rigid-compound-joints)).

This reading (absolute, w-first) was chosen by forward kinematics.
Walk strides, crouching and aiming look right, and it scored far better
than the delta and xyzw alternatives.

To express a pose relative to the rest pose (as Blender's pose bones
expect), use `basis = S⁻¹ · rest_local⁻¹ · anim_local · S`. Here S is the
bone-axis change from [Archetypes](archetypes.md#character-skeletons).

## Finding a model's motion set

In order of preference:

1. **Through the object type.** A character's object type has a
   plain-text `motion-archetype = "ms_x"` attribute. The member
   `characters/ms_x.xmb` is a `motion-sequence` document whose `name` is
   the `archetype-set` to use.
2. **By name.** Rigid compounds' sets are named after the archetype
   itself.
3. **By bones.** As a fallback, look for a set whose targets name at least
   90% of the model's parts. For example, set `#09af546b` matches archetype
   `#15cfea1e` in mp_common/dm with 42 of 42 bones.
