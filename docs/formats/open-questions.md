# Open questions

These parts of the formats are not yet understood, or are understood only
well enough to import a still model. Contributions are welcome. Each item
links to the place where it is described.

## Descriptors

- The **mark token** (`0x9`) attaches a number to the next element. Its
  meaning is unknown. ([Binary XML](binary-xml.md#tokens))
- The leading LEB128 value in BXSD schemas is not interpreted.
- Most element and attribute names are known, but many `#xxxxxxxx` hashes
  remain unnamed. Asset names (archetypes, meshes, textures) are almost
  all unrecovered. ([Name hashes](name-hash.md#recovering-names))

## Geometry

- Vertex type `#e7fd942a` (8 batches) has a U8×4 at +24 and a second
  packed normal at +28. Their meaning is unknown.
  ([Meshes](meshes.md#vertex-layouts))
- Vertex type `#0ade1ce7` (1 batch): the game rejects it too.
- Terrain vertex fields: the normalized S16×3 at +24, and bytes 30 and
  31. Byte 31 is probably the layer blend alpha and byte 30 probably
  shading, but neither is confirmed.
  ([Meshes](meshes.md#terrain-vertices-ef44f398))

## Textures and materials

- Negative texture format codes (−12, ...) are probably cube maps and are
  not decoded. ([Textures](textures.md#formats))
- The normal-map green channel convention has not been checked against
  an in-game capture.
- Shader constants (`ambient`, `specular`, `shininess`, `blend-mode`,
  scroll speeds) are read but mostly not interpreted.
  ([Materials](materials.md#constants-param-id))
- Material types `#f124a774` (liquid pools) and `#06591b8a` (sea plane):
  names unknown. Most of `#06591b8a`'s six texture slots are unnamed.
- Animated textures: the import uses only the first frame.

## Animation

- Event (`#007162cc`) and scalar (`#fed99c09`) channels are not decoded.
- The `compressed` flag on channels and the motions' `root-height` are
  not used.

## Levels and collision

- Lights, cameras, the sky and non-model entries (triggers, AI points,
  detector volumes) are not imported.
- `object-type` enum indices other than those in
  [Levels](levels.md#object-types) are unnamed.
- The collision shape header's exact fields, the triangle keys, the edge
  links in the vertex words, the bounding-volume tree and `physics-id`.
  ([Collision](collision.md))
