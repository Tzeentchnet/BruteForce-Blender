# Materials (`materials-*.xmb`)

Reference code: [`assets.py`](../../bruteforce_blender/bfassets/assets.py)
(material indexing and pairing),
[`brute_import.py`](../../bruteforce_blender/brute_import.py)
(`_build_material`: how the slots are used).

## Descriptor tree

```
material-library
  material  name=<material>  type=<material type>
    #060d1a30
      textures
        texture  param-id=<slot>  texture-name=<texture>  address-u, address-v
      #f39d8b9b
        constant  param-id=<parameter>  value, value, …
```

`address-u` and `address-v` are wrap modes. `anisotropic` also occurs.

## Game and render materials

Meshes do **not** name the material that is drawn. A geoset's
`material-name` points to a material of type `#eb58ab52` =
`BF_GameMaterial`. This holds the surface physics and has no textures
(the game's factory for it, at code `0x9FF20`, creates a 0x18-byte
object).

In every material library on the disc (61 of them), materials alternate
strictly: a game material, then a render material, and so on. The render
material that **immediately follows** a game material is the one that is
drawn. No other link between the two was found: they share no hash, and
the names differ by more than a short suffix. The pairing is purely by
position, and with it every character on the disc is textured correctly.

## Material types

The type hash selects the shader. Type names were recovered from
`default.xbe` by hashing its strings and brute-forcing names of the form
`BF_<letters>_rtMaterial`:

| Type hash | Name | Letters |
|---|---|---|
| `#eb58ab52` | `BF_GameMaterial` | game half, no textures (189 entries) |
| `#0eb77796` | `BF_C_rtMaterial` | C |
| `#e938eea6` | `BF_CS_rtMaterial` | C S |
| `#eae6073b` | `BF_CSB_rtMaterial` | C S B |
| `#1df292a1` | `BF_CES_rtMaterial` | C E S |
| `#0e7658e4` | `BF_CESB_rtMaterial` | C E S B |
| `#02dca948` | `BF_CA_rtMaterial` | C A |
| `#f6e8f81b` | `BF_CAN_rtMaterial` | C A N |
| `#1c5f7aab` | `BF_CAS_rtMaterial` | C A S |
| `#f539fe8c` | `BF_AE_rtMaterial` | A E |
| `#0ec4edf0` | `BF_DetailTextureBlend` | terrain detail blending |
| `#0f8904b9` | `BF_OceanMaterialBase` | water |
| `#0112da6f` | `BF_PowerupMaterial` | pickups |
| `#f124a774` | ? | liquid pools (two scrolling layers) |
| `#06591b8a` | ? | the large sea plane in e05/e40 |

Letters: **C** colour, **A** alpha, **S** specular, **E** emissive, **B**
bump, **N** normal.

## Texture slots (`param-id`)

| Slot | Usual format | Meaning |
|---|---|---|
| `color` | DXT | Base colour. Its alpha means **opacity** for `A` types and a **gloss mask** for `S` types. |
| `normalmap` | P8 | Tangent-space normal map ([palette](textures.md#normal-maps-p8-and-the-executable-palette)) |
| `alpha` | A8 | Separate opacity map |
| `emissive` | DXT | Glow |
| `detail` | DXT | Detail texture (terrain) |
| `texture-0`, `texture-1` | DXT3 | The two layers of liquid materials (`#f124a774`, `BF_OceanMaterialBase`) |
| unnamed hashes | various | `#06591b8a` has six: a 256² surface, wave and foam masks, and 128×1 ramps |

Treating the colour alpha as opacity on `S` types makes characters
partly see-through, so check the type letters before using it.

## Constants (`param-id`)

`ambient`, `color`, `specular`, `shininess` and `blend-mode` occur on most
render materials. Liquid materials add `texture-scale` and small
scroll-speed values. Each `constant` element repeats a `value` attribute
once per component. The importer uses only `color`, and only when a
material has no colour texture.
