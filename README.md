# Brute Force Blender Importer

This Blender 5.2 add-on reads a Brute Force `data\*.tgz` bundle in place,
either straight from your Xbox disc image (`.iso`/`.xiso`) or from a loose
extracted copy, and imports its models, materials, textures, animations,
maps and (optionally) lower LODs and collision into the current scene. An
asset browser lists every model and map on the disc by type, so you can
import one at a time. It never extracts files from the disc image or the
archives.

![A bench prop imported with its textures](docs/images/prop.png)

## Install

1. Use Blender's extension builder to create the release ZIP in `dist`:

   ```powershell
   & 'D:\Blender Foundation\Blender 5.2\blender.exe' --command extension build `
     --source-dir 'bruteforce_blender' `
     --output-filepath 'dist\bruteforce_blender-0.4.0.zip'
   ```

   Keep future release ZIPs in `dist` as well, updating the versioned filename.
2. In Blender 5.2, open **Edit > Preferences > Get Extensions > Install from
   Disk** and select `dist\bruteforce_blender-0.4.0.zip`. Enable
   **Brute Force Asset Importer**.
3. Open **View3D > Sidebar > Brute Force** and pick your disc image in the
   path field at the top (or in the add-on preferences). The path is kept
   across restarts. Bare XDVDFS images (extract-xiso/xdvdfs output) and full
   redump images with a video partition are both recognized.

## The Brute Force panel

<img src="docs/images/adv_crop.png" align="right" width="260"
  alt="The Brute Force sidebar panel with the asset browser and Advanced Mode open">

- **Disc image** path, and **Import Disc Image Bundle...**: imports one whole
  bundle (for example `tutorial.tgz` or `m01_a.tgz`, picked from the
  **Bundle** list in the file browser's side panel) with a content family
  (everything, models, materials, animations or the map).
- **Asset Browser**: as soon as a disc image is chosen, its assets are
  indexed on a background thread (about 30 seconds for the whole disc; the
  panel shows progress). The index is saved in the add-on's user folder
  (`catalogs/`) and reused until the disc image changes; the refresh button
  rebuilds it. Filter the list by type (Characters, Weapons, Pickups,
  Props, Debris, Other models, Maps; counts are shown), by bundle, and by
  name with the list's search field. **Import <asset>** imports the
  selected model at the origin (characters with their animations) or the
  selected map.
- **Import LODs** / **Import Collision** toggles (the same settings as in the
  add-on preferences).
- **Advanced Mode** (off by default) adds: **Import Bundle (.tgz)...** for a
  loose bundle (its sibling `common.tgz` must hold the `.xsb` schemas), a
  **Browse: Disc Image / Bundle** switch to index that loose bundle instead,
  the **Names** file used by every import, and **Save Names File...**.

Add-on preferences (**Edit > Preferences > Add-ons > Brute Force Asset
Importer**): the disc image, **Import LODs** (off: only the most detailed
LOD), **Import Collision** (off), Advanced Mode, the loose bundle and names
file, and a button to clear the saved indexes. The settings are also
mirrored to `settings.json` in the add-on's user folder, so they survive a
restart even when preferences are not saved.

From a script, pass the bundle by name (the LOD and collision flags default
to the add-on preferences):

```python
bpy.ops.import_scene.bruteforce_iso(
    filepath=r"F:\Games\Brute Force (USA).xiso.iso", bundle_name="tutorial",
    import_lods=False, import_collision=True)
```

No game data, generated assets, or name-candidate files are included in this
add-on.

## What it imports

Everything is converted from the game's right-handed, Y-up space to Blender's
Z-up space ((x, y, z) -> (x, -z, y)), in metres. The bundle's own data is
loaded together with `common.tgz`, because levels and models refer to both.

![A grid of imported props, rocks and debris with their textures](docs/images/sheet2.jpg)

- **Models:** one collection per top-level archetype, laid out in a grid in
  `BF <bundle> models` (the collection's instance offset is set, so it can be
  instanced back at the origin). Only the most detailed LOD is imported
  unless **Import LODs** is on (see below).
  - A single-part archetype is one mesh object, with one material slot per
    geoset, custom split normals and the `UVMap` UV layer.
  - A multi-part archetype (a door, a turret, a vehicle) is an Armature with
    one bone per part, and each part's mesh is weighted to its bone.
  - A character is an Armature built from the parts' bind matrices, and its
    skinned mesh carries one vertex group per bone (up to three weights a
    vertex).
  - Hardpoints (for example `left_hand`/`right_hand`) are small arrow Empties
    parented to their bone.
- **Materials and textures:** Principled BSDF materials. `.tex` images are
  decoded (DXT1/3/5, swizzled and linear A8R8G8B8, X8R8G8B8, L8, A8 and the
  palettised normal maps) and packed into the `.blend`. The colour map drives
  Base Color; the normal map goes through a Normal Map node (green flipped
  from DirectX to OpenGL); the emissive map drives Emission; for alpha
  material types the alpha drives Alpha (dithered), and for specular types
  the colour map's alpha drives the specular level. Meshes name a
  `BF_GameMaterial` (surface physics); the render material is the one that
  follows it in the material library, which holds in every library on the
  disc.
- **Normal maps** need the game's own `default.xbe`, because their palette is
  in the executable: it is read from the disc image, or from beside the loose
  bundle's `data` folder. Without it, normal maps are skipped with a warning.
- **Animations:** one Action per motion (named `<model>|<motion>`, fake user,
  linear keys at 30 fps) on the armature of each character or animated model.
  The motion set is the one the character's object type names
  (`motion-archetype`), the one named after the archetype, or else the one
  whose bones match. The first motion is assigned; pick others in the Action
  editor.
- **Maps:** the level's terrain (one mesh per splat layer, a millimetre apart,
  with the blend weights in the `bf_blend` colour attribute driving the upper
  layers' alpha) and one collection instance per placed object
  (`game-object`, `character-object`, `inventory-object`, ...). Archetypes
  used only by the map are kept in an excluded `BF <bundle> library`
  collection.
- **LODs** (optional): each lower level of detail becomes its own mesh
  (`<model> LOD1`, ...; skinned and weighted like LOD0), in a `<model> LODs`
  collection that is disabled in viewports and renders, so the model and
  its instances on a map show LOD0. Enable the collection (Outliner filter:
  *Disable in Viewports*) to look at them. Objects carry `bruteforce_lod`.
- **Collision** (optional): the `.ipn` collision shapes as wireframe meshes
  that do not render, in a `<model> collision` collection: the shape of a
  simple model, the model-space shape of a multi-part model and each part's
  shape (weighted to its bone, so they follow animation). For a map, the
  terrain blocks and the invisible `blocker` walls go in
  `BF <level> collision`. Objects carry `bruteforce_kind` (`collision`,
  `terrain collision`, `blocker collision`) and `bruteforce_collision` (the
  shape's hash).
- **Names:** asset names are stored only as hashes. Characters, weapons and
  pickups get their in-game name from the string table ("Brutus"); other
  models are named by class and hash (`prop_15cfea1e`, `debris_…`).
- **Your own names** (Advanced Mode): rename models (their collection,
  object or any placed copy) and materials in Blender, then use **Save Names
  File** (Brute Force sidebar tab, or File > Export > Brute Force Names
  File). Set that file as the panel's **Names** file and the names come back
  on later imports and in the asset browser. The file is
  plain JSON you can also edit by hand:

  ```json
  { "#15cfea1e": "Big rock", "#0247aefb": "Pillar" }
  ```

  A string value is used as is and overrides the in-game name; a list value
  is a set of name candidates, as the recomp's `tools/assets.py names`
  writes them (only a candidate that hashes to the key is used). Saving
  merges into an existing file. The hashes are in each object's
  `bruteforce_archetype` / `bruteforce_model` and each material's
  `bruteforce_material` custom property.
- Problems (a missing texture, an undecodable batch) are listed in a
  `BF import warnings - <bundle>` text block instead of stopping the import.

Not imported: sounds, effects, scripts,
lights and cameras, and level entries that show no model (trigger volumes,
AI points, sound emitters). A few textures that characters in `common.tgz`
refer to live in the mission bundles, so importing `common.tgz` alone leaves
those untextured.

## Format notes

[`docs/formats/`](docs/formats/README.md) documents every file format the
importer reads, for other researchers: the disc image and bundles, the name
hash, binary schemas and descriptors, meshes, textures, materials,
skeletons, animation, levels and collision, with what is still unknown.
[`docs/HANDOFF.md`](docs/HANDOFF.md) is the development log: how each
finding was made and checked against the retail disc. The decoders are Blender-independent and live in
`bruteforce_blender/bfassets` (`geometry`, `textures`, `archetypes`,
`animation`, `level`, `collision`, `assets`, `catalog`).

## Validation

Unit tests (no game data needed: the decoders are tested on synthetic
payloads, and the disc-image tests build a tiny synthetic XDVDFS image) and
a Blender smoke test (registration, texture, material and mesh building):

```powershell
python -m unittest discover -s tests -v
& 'D:\Blender Foundation\Blender 5.2\blender.exe' --background --factory-startup --python tests\blender_smoke.py
```

Against your own disc image, a headless audit and a Blender end-to-end run
(both write reports, never game payloads, to the output folder; the
end-to-end run also saves one `.blend` per bundle):

```powershell
$iso = 'F:\GitHub\BruteForce\Brute Force (USA) (En,Fr,De,Es,It).xiso.iso'
$names = 'F:\GitHub\BruteForce\build\assets\name-candidates.json'
python -I tools\audit_iso.py $iso --out E:\tests\bruteforce `
  --reference F:\GitHub\BruteForce\game\disc --names $names
& 'D:\Blender Foundation\Blender 5.2\blender.exe' --background --factory-startup `
  --python tests\blender_iso_e2e.py -- --iso $iso --out E:\tests\bruteforce `
  --names $names
```

The end-to-end run uses the add-on from this checkout by default; pass
`--addon-dir` with a folder holding an unpacked release ZIP to test the
packaged build instead.

The audit indexes the disc, optionally compares it file by file (and every
bundle by SHA-256) with an extracted copy, and runs the recomp's M0 gate
from the image: 7 schemas, all 759 non-empty descriptors, and all 12,647
texture ranges. The end-to-end run imports six bundles (tutorial, m01_a,
e06, mp1, mp_common, common), checks that meshes are textured, armatures
play actions, every placement became an instance and that the result
survives a save and reload, and then imports a loose `tutorial.tgz`. It
also imports `tutorial` with LODs and collision, indexes the loose bundle,
and imports a prop, a character and the map from that index (the asset
browser's path).

The bundle, BXML, BXSD and disc-image readers are standard-library-only. The
payload decoders and the Blender-facing importer use NumPy (bundled with
Blender).

## License

The vendored bundle, BXML, BXSD, stream, and name-hash reader portions are
derived from the Brute Force recompilation project's MIT-licensed
`tools\bfassets` package; see [`LICENSES/BruteForce-Recomp-MIT.txt`](LICENSES/BruteForce-Recomp-MIT.txt).
The game itself and its assets are not included.
