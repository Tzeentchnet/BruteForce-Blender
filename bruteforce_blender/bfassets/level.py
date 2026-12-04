"""Reading ``levels-*.xmb``: placed objects and the terrain.

Placed entries carry ``#ff8051ee`` (their object-type name) and a
``transform`` (3x3 rotation rows then translation, row-vector convention)
or a ``position``. The ``terrain`` element names the terrain mesh, its size
in 16-cell blocks and its cell size in metres (``#e023cdc9``).
"""

from dataclasses import dataclass

import numpy as np

from .assets import hash_of
from .geometry import attrs, child_named
from .names import name_hash
from .xform import row_transform, translation

H_OBJECT_TYPE = 0xFF8051EE
H_TRANSFORM = name_hash("transform")
H_POSITION = name_hash("position")
H_TERRAIN = name_hash("terrain")
H_CELL = 0xE023CDC9


@dataclass
class Placement:
    kind: int          # element tag hash (game-object, character-object, ...)
    type_name: int     # object-type name hash
    name: int          # instance name hash (0 if none)
    matrix: np.ndarray  # game-space 4x4


@dataclass
class Terrain:
    width: int
    length: int
    cell: float
    mesh: int


def _walk(element):
    stack = [element]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def placements(document):
    out = []
    for node in _walk(document.root):
        a = attrs(node)
        type_name = hash_of(a.get(H_OBJECT_TYPE))
        if not type_name:
            continue
        transform = child_named(node, H_TRANSFORM)
        position = child_named(node, H_POSITION)
        if transform is not None and isinstance(transform.value, list) \
                and len(transform.value) == 12:
            matrix = row_transform(transform.value)
        elif position is not None and isinstance(position.value, list) \
                and len(position.value) >= 3:
            matrix = translation(position.value[:3])
        else:
            continue
        out.append(Placement(node.name, type_name, hash_of(a.get(name_hash("name"))),
                             matrix))
    return out


def terrain(document):
    for node in _walk(document.root):
        if node.name != H_TERRAIN:
            continue
        a = attrs(node)
        mesh = hash_of(a.get(name_hash("mesh-name")))
        width, length = a.get(name_hash("width")), a.get(name_hash("length"))
        cell = a.get(H_CELL)
        if mesh and isinstance(width, int) and isinstance(cell, float):
            return Terrain(width, length if isinstance(length, int) else width,
                           cell, mesh)
    return None


H_BLOCKS = name_hash("blocks")
H_BLOCKER = name_hash("blocker")
H_COLLISION_NAME = 0x051AC63E


@dataclass
class CollisionPlacement:
    kind: str           # "terrain" (a terrain block) or "blocker" (invisible wall)
    shape: int          # collision shape name hash
    matrix: np.ndarray  # game-space 4x4


def collision_placements(document):
    """Collision shapes a level places itself: terrain blocks (in level
    space) and blockers (by their transform)."""
    out = []
    for node in _walk(document.root):
        if node.name == H_BLOCKS:
            shape = hash_of(attrs(node).get(H_COLLISION_NAME))
            if shape:
                out.append(CollisionPlacement("terrain", shape, np.eye(4)))
        elif node.name == H_BLOCKER:
            shape = hash_of(attrs(node).get(H_COLLISION_NAME))
            transform = child_named(node, H_TRANSFORM)
            if shape and transform is not None and isinstance(transform.value, list) \
                    and len(transform.value) == 12:
                out.append(CollisionPlacement("blocker", shape,
                                              row_transform(transform.value)))
    return out
