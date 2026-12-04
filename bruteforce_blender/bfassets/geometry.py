"""Decoding mesh batches from ``objects-*.ivd`` payloads.

A ``mesh`` element of a ``mesh-library`` holds ``geosets`` (one per material);
each geoset holds ``batch`` elements that name a range of the library's
``.ivd`` file. A batch's indices are either raw ``u16`` values or an NV2A push
buffer, and they are relative to the batch's vertex base. Vertex layouts come
from the game's executable (table at VA ``0x3E2300``) and are keyed by the
batch's ``vertex-type``.

Everything here works in the game's own space (right-handed, Y up, D3D UVs
with v = 0 at the top). Converting to Blender is the caller's job.
"""

from dataclasses import dataclass, field

import numpy as np

from . import FormatError
from .names import name_hash

# Element and attribute names (hashes are of the game's own names, or of
# placeholders where the name is still unknown).
H_GEOSETS = name_hash("geosets")
H_GEOSET = name_hash("geoset")
H_BATCH = name_hash("batch")
H_MATERIAL_NAME = name_hash("material-name")
H_VERTEX_TYPE = name_hash("vertex-type")
H_NUM_INDICES = name_hash("num-indices")
H_NUM_VERTICES = name_hash("num-vertices")
H_PRIMITIVE = 0x1A7EEC9F
H_INDEX_OFFSET = 0xFBB881DA
H_VERTEX_OFFSET = 0x0CDFFA25
H_PALETTE_INDEX = 0x0BDC6E74  # which mesh palette a skinned batch uses (-1 = rigid)
H_SKIN_FLAG = H_PALETTE_INDEX
H_WEIGHT_COUNT = 0xE80DAE68
H_PALETTE = 0xF1330520
H_PALETTE_LIST = 0xE95785CB

PRIM_STRIP = 0x1D62E437
PRIM_LIST = 0x0E7AB726

VT_TANGENT = 0xE90647A9   # pos, normal, uv, tangent quaternion
VT_PLAIN = 0x1FE75072     # pos, normal, uv
VT_SKINNED = 0x13D18CFC   # pos, normal, uv, weights, bone slots
VT_EXTRA = 0xE7FD942A     # pos, normal, uv, ubyte4, second normal
VT_TERRAIN = 0xEF44F398   # packed grid position, normal, uv, uv2, ...
VT_REJECTED = 0x0ADE1CE7  # the game rejects it too

STRIDES = {VT_TANGENT: 32, VT_PLAIN: 24, VT_SKINNED: 32, VT_EXTRA: 32,
           VT_TERRAIN: 32}

# NV2A push-buffer methods.
_NV_ARRAY_ELEMENT16 = 0x1800
_NV_ARRAY_ELEMENT32 = 0x1808


def attrs(element):
    """An element's attributes as ``{hash: value}`` (the last one wins)."""
    return dict(element.attributes)


def children_named(element, name_hash_value):
    return [child for child in element.children if child.name == name_hash_value]


def child_named(element, name_hash_value):
    for child in element.children:
        if child.name == name_hash_value:
            return child
    return None


def _walk(element):
    yield element
    for child in element.children:
        yield from _walk(child)


# -- indices -------------------------------------------------------------------

def batch_indices(ivd, offset, packed_count):
    """The batch's index list. ``packed_count`` is the raw ``num-indices``."""
    count = packed_count & 0xFFFF
    push_bytes = (packed_count >> 16) & 0xFFFF
    if not push_bytes:
        if offset < 0 or offset + 2 * count > len(ivd):
            raise FormatError("index range passes the end of the .ivd")
        return np.frombuffer(ivd, "<u2", count, offset).astype(np.int64)
    if offset < 0 or offset + push_bytes > len(ivd):
        raise FormatError("push buffer passes the end of the .ivd")
    words = np.frombuffer(ivd, "<u4", push_bytes // 4, offset)
    parts = []
    i = 0
    while i < len(words):
        header = int(words[i])
        i += 1
        length = (header >> 18) & 0x7FF
        method = header & 0x1FFC
        data = words[i:i + length]
        i += length
        if method == _NV_ARRAY_ELEMENT16:
            parts.append(data.view("<u2").astype(np.int64))
        elif method == _NV_ARRAY_ELEMENT32:
            parts.append(data.astype(np.int64))
    indices = np.concatenate(parts) if parts else np.zeros(0, np.int64)
    if len(indices) < count:
        raise FormatError(f"push buffer holds {len(indices)} of {count} indices")
    return indices[:count]


def triangles(indices, strip):
    """``(n, 3)`` triangles. Strips drop degenerates and alternate winding."""
    if not strip:
        usable = len(indices) // 3 * 3
        return indices[:usable].reshape(-1, 3)
    if len(indices) < 3:
        return np.zeros((0, 3), np.int64)
    a, b, c = indices[:-2], indices[1:-1], indices[2:]
    odd = (np.arange(len(a)) & 1).astype(bool)
    first = np.where(odd, b, a)
    second = np.where(odd, a, b)
    tris = np.stack([first, second, c], axis=1)
    keep = (a != b) & (b != c) & (a != c)
    return tris[keep]


# -- vertices ------------------------------------------------------------------

def unpack_normals(packed):
    """NORMPACKED3: x 11 bits, y 11 bits, z 10 bits (signed, LSB first)."""
    u = packed.astype(np.int64)
    x = ((u & 0x7FF) ^ 0x400) - 0x400
    y = (((u >> 11) & 0x7FF) ^ 0x400) - 0x400
    z = (((u >> 22) & 0x3FF) ^ 0x200) - 0x200
    n = np.stack([x / 1023.0, y / 1023.0, z / 511.0], axis=1)
    length = np.linalg.norm(n, axis=1, keepdims=True)
    return (n / np.maximum(length, 1e-9)).astype(np.float32)


def terrain_positions(shorts, width_blocks, cell):
    """Grid positions of terrain vertices from their two packed shorts."""
    s0 = shorts[:, 0].astype(np.int64)
    s1 = shorts[:, 1].astype(np.int64)
    m = 8 * width_blocks + 1
    a0 = np.abs(s0)
    x = np.where(s0 < 0, -1, 1) * (a0 % m) * cell
    z = np.where(s1 < 0, -1, 1) * (a0 // m) * cell
    y = np.abs(s1) / 16.0
    return np.stack([x, y, z], axis=1).astype(np.float32)


@dataclass
class Batch:
    positions: np.ndarray      # (n, 3) float32
    normals: np.ndarray        # (n, 3) float32
    uvs: np.ndarray            # (n, 2) float32, D3D convention
    faces: np.ndarray          # (m, 3) int64, local to this batch
    uv2: np.ndarray | None = None
    bones: np.ndarray | None = None    # (n, 4) palette slots
    weights: np.ndarray | None = None  # (n, 4) float32
    palette: int = 0                   # index into the mesh's palettes
    blend: np.ndarray | None = None    # (n, 2) float32 terrain bytes 30/31


def decode_batch(ivd, batch, terrain=None):
    """Decode one ``batch`` element. ``terrain`` = ``(width_blocks, cell)``."""
    a = attrs(batch)
    vertex_type = a.get(H_VERTEX_TYPE)
    vertex_type = getattr(vertex_type, "hash", vertex_type)
    stride = STRIDES.get(vertex_type)
    if stride is None:
        raise FormatError(f"unsupported vertex type #{vertex_type or 0:08x}")
    primitive = getattr(a.get(H_PRIMITIVE), "hash", None)
    indices = batch_indices(ivd, int(a[H_INDEX_OFFSET]), int(a[H_NUM_INDICES]))
    base = int(a[H_VERTEX_OFFSET])
    count = int(indices.max()) + 1 if len(indices) else 0
    if base < 0 or base + count * stride > len(ivd):
        raise FormatError("vertex range passes the end of the .ivd")
    raw = np.frombuffer(ivd, np.uint8, count * stride, base).reshape(count, stride)
    faces = triangles(indices, primitive != PRIM_LIST)

    packed_normals = raw[:, 12:16] if vertex_type != VT_TERRAIN else raw[:, 4:8]
    normals = unpack_normals(packed_normals.copy().view("<u4")[:, 0])
    if vertex_type == VT_TERRAIN:
        if terrain is None:
            raise FormatError("terrain vertices outside a terrain")
        shorts = raw[:, 0:4].copy().view("<i2")
        floats = raw[:, 8:24].copy().view("<f4")
        return Batch(
            positions=terrain_positions(shorts, *terrain), normals=normals,
            uvs=floats[:, 0:2].copy(), uv2=floats[:, 2:4].copy(), faces=faces,
            blend=raw[:, 30:32].astype(np.float32) / 255.0,
        )

    floats = raw[:, 0:24].copy().view("<f4")
    result = Batch(positions=floats[:, 0:3].copy(), normals=normals,
                   uvs=floats[:, 4:6].copy(), faces=faces)
    if vertex_type == VT_SKINNED:
        used = max(1, min(4, int(a.get(H_WEIGHT_COUNT) or 1)))
        weights = raw[:, 24:28].astype(np.float32) / 255.0
        bones = ((raw[:, 28:32].astype(np.int64) - 1) // 5)
        weights[:, used:] = 0.0
        if used == 1:
            weights[:, 0] = 1.0
        total = weights.sum(axis=1, keepdims=True)
        weights = np.where(total > 0, weights / np.maximum(total, 1e-9), weights)
        result.bones = bones
        result.weights = weights
        result.palette = max(0, int(a.get(H_PALETTE_INDEX) or 0))
    return result


# -- meshes ----------------------------------------------------------------

@dataclass
class MeshData:
    """One mesh's batches merged; ``face_material`` indexes ``materials``."""

    name: int
    positions: np.ndarray
    normals: np.ndarray
    uvs: np.ndarray
    faces: np.ndarray
    face_material: np.ndarray
    materials: list = field(default_factory=list)   # material-name hashes
    bones: np.ndarray | None = None     # (n, 4) part indices, -1 = none
    weights: np.ndarray | None = None   # (n, 4)
    uv2: np.ndarray | None = None
    blend: np.ndarray | None = None
    skipped: int = 0                    # batches that could not be decoded

    @property
    def skinned(self):
        return self.bones is not None


def mesh_palettes(mesh):
    """The skinned mesh's palettes, in order: each maps slot -> index into the
    archetype's parts. A mesh can have several (the NV2A holds a limited
    number of bone matrices); a batch's ``#0bdc6e74`` picks one."""
    out = []
    for holder in children_named(mesh, H_PALETTE):
        values = child_named(holder, H_PALETTE_LIST)
        value = values.value if values is not None else None
        if value is None:
            out.append([])
            continue
        out.append([int(v) for v in (value if isinstance(value, list) else [value])])
    return out


def mesh_palette(mesh):
    """The mesh's first palette, or None."""
    palettes = mesh_palettes(mesh)
    return palettes[0] if palettes else None


def geoset_material(geoset):
    value = attrs(geoset).get(H_MATERIAL_NAME)
    return getattr(value, "hash", 0) or 0


def _merge(name, pieces, materials, palettes, skipped):
    positions, normals, uvs, faces, face_mat = [], [], [], [], []
    uv2, blend, bones, weights = [], [], [], []
    any_skin = any(batch.bones is not None for batch, _ in pieces)
    offset = 0
    for batch, material_index in pieces:
        n = len(batch.positions)
        positions.append(batch.positions)
        normals.append(batch.normals)
        uvs.append(batch.uvs)
        faces.append(batch.faces + offset)
        face_mat.append(np.full(len(batch.faces), material_index, np.int32))
        if batch.uv2 is not None:
            uv2.append(batch.uv2)
            blend.append(batch.blend)
        if any_skin:
            if batch.bones is None:
                b = np.full((n, 4), -1, np.int64)
                w = np.zeros((n, 4), np.float32)
                b[:, 0] = 0  # rigid batch in a skinned mesh: the root part
                w[:, 0] = 1.0
            else:
                b = batch.bones.copy()
                if palettes:
                    palette = palettes[batch.palette] if batch.palette < len(palettes) else []
                    table = np.asarray(palette, np.int64)
                    if len(table):
                        valid = (b >= 0) & (b < len(table))
                        b = np.where(valid, table[np.clip(b, 0, len(table) - 1)], -1)
                    else:
                        b = np.full_like(b, -1)
                w = batch.weights
                b = np.where(w > 0, b, -1)
            bones.append(b)
            weights.append(w)
        offset += n

    def cat(items, shape):
        return np.concatenate(items) if items else np.zeros(shape, np.float32)

    data = MeshData(
        name=name, positions=cat(positions, (0, 3)), normals=cat(normals, (0, 3)),
        uvs=cat(uvs, (0, 2)),
        faces=np.concatenate(faces) if faces else np.zeros((0, 3), np.int64),
        face_material=np.concatenate(face_mat) if face_mat else np.zeros(0, np.int32),
        materials=materials, skipped=skipped,
    )
    if len(uv2) == len(pieces) and uv2:
        data.uv2 = np.concatenate(uv2)
        data.blend = np.concatenate(blend)
    if any_skin:
        data.bones = np.concatenate(bones)
        data.weights = np.concatenate(weights)
    return data


def decode_mesh(mesh, ivd, terrain=None):
    """All of a ``mesh`` element's geosets merged into one :class:`MeshData`."""
    name = getattr(attrs(mesh).get(name_hash("name")), "hash", 0) or 0
    materials, pieces = [], []
    skipped = 0
    for geoset in (node for node in _walk(mesh) if node.name == H_GEOSET):
        material = geoset_material(geoset)
        if material not in materials:
            materials.append(material)
        index = materials.index(material)
        for batch in (node for node in _walk(geoset) if node.name == H_BATCH):
            try:
                pieces.append((decode_batch(ivd, batch, terrain), index))
            except (FormatError, KeyError, ValueError):
                skipped += 1
    return _merge(name, pieces, materials, mesh_palettes(mesh), skipped)


def decode_geosets(mesh, ivd, terrain=None):
    """One :class:`MeshData` per geoset (terrain splat layers)."""
    out = []
    for geoset in (node for node in _walk(mesh) if node.name == H_GEOSET):
        material = geoset_material(geoset)
        pieces, skipped = [], 0
        for batch in (node for node in _walk(geoset) if node.name == H_BATCH):
            try:
                pieces.append((decode_batch(ivd, batch, terrain), 0))
            except (FormatError, KeyError, ValueError):
                skipped += 1
        out.append(_merge(0, pieces, [material], None, skipped))
    return out
