"""Collision shapes from the ``.ipn`` payload of a ``#104db1cd`` library.

Each ``#f3f067ad`` entry of the library names a shape and its byte offset in
the ``.ipn``. A shape is::

    +0   32-byte header (centre, extents, bounding radius, a key)
    +32  u32 size of the shape, then 12 zero bytes
    +48  polytope records, back to back, until the vertex pool
         pool: float4 (x, y, z, 0) vertices in the shape's own space
         then a bounding-volume tree over the polytopes (not needed here)

A polytope record is ``u32 vertex_offset`` (from the record to the pool),
``u32 tree_offset`` (type 5 only: its own triangle tree, after the pool),
``u32 flags`` (low byte 4 = convex hull, 5 = triangle soup) and
``u32 triangle_count``, then that many 16-byte triangles: a u32 key and
three u32 whose low 16 bits are vertex indices into the pool (the high bits
are edge links). Checked over every shape on the retail disc (17,416).

Archetypes name their shape with ``#f3f067ad``/``#01fcdabb`` → ``#051ac63e``;
levels name shapes for terrain ``blocks`` and invisible ``blocker`` walls.
"""

from dataclasses import dataclass
import struct

import numpy as np

from . import FormatError

H_COLLISION_LIBRARY = 0x104DB1CD
H_COLLISION_ENTRY = 0xF3F067AD
H_COMPOUND_COLLISION = 0x01FCDABB
H_COLLISION_NAME = 0x051AC63E
H_OFFSET = 0xE9E44859

HULL, SOUP = 4, 5
MAX_TRIANGLES = 65536


@dataclass
class Shape:
    vertices: np.ndarray   # (n, 3) float32, game space
    faces: np.ndarray      # (m, 3) int32
    hulls: int             # convex polytopes
    soups: int             # triangle-soup polytopes


def decode_shape(data, offset):
    """The triangles of the shape at ``offset`` in an ``.ipn`` payload."""
    if offset < 0 or offset + 48 > len(data):
        raise FormatError(f"collision shape at {offset} is out of range")
    record = offset + 48
    pool = None
    faces, hulls, soups = [], 0, 0
    while pool is None or record < pool:
        if record + 16 > len(data):
            raise FormatError(f"collision shape at {offset}: polytope overruns the payload")
        vertex_offset, _, flags, count = struct.unpack_from("<4I", data, record)
        kind = flags & 0xFF
        if kind not in (HULL, SOUP) or not 0 < count <= MAX_TRIANGLES \
                or vertex_offset % 16:
            raise FormatError(
                f"collision shape at {offset}: unknown polytope {flags:#x} at {record}")
        start = record + vertex_offset
        if pool is not None and start != pool:
            raise FormatError(f"collision shape at {offset}: polytopes use several pools")
        pool = start
        end = record + 16 + 16 * count
        if end > pool:
            raise FormatError(f"collision shape at {offset}: triangles overlap the vertices")
        words = np.frombuffer(data, "<u4", 4 * count, record + 16).reshape(count, 4)
        faces.append((words[:, 1:] & 0xFFFF).astype(np.int32))
        hulls += kind == HULL
        soups += kind == SOUP
        record = end
    faces = np.concatenate(faces)
    count = int(faces.max()) + 1
    if pool + 16 * count > len(data):
        raise FormatError(f"collision shape at {offset}: vertices overrun the payload")
    vertices = np.frombuffer(data, "<f4", 4 * count, pool).reshape(count, 4)[:, :3]
    if not np.isfinite(vertices).all():
        raise FormatError(f"collision shape at {offset}: non-finite vertices")
    return Shape(vertices.copy(), faces, hulls, soups)
