"""Turning ``archetype`` descriptors into a model description.

An archetype lists its meshes as LODs (the first is the most detailed). A
compound archetype also lists ``parts`` (the first is ``root``), each naming
another archetype, and ``joints`` that hang a child part off its parent:

    child local = T(parent-point + child-point) R(orientation)

A character's part archetypes carry an inverse bind matrix (``#e4b822af``),
and the character's own mesh is skinned to those parts through the mesh's
palette. ``hardpoints`` sit in their archetype's (part's) space.

All matrices here are 4x4 column-vector transforms in game space.
"""

from dataclasses import dataclass, field

import numpy as np

from .assets import hash_of
from .collision import H_COLLISION_ENTRY, H_COLLISION_NAME, H_COMPOUND_COLLISION
from .geometry import attrs, child_named, children_named
from .names import name_hash
from .xform import compose, inverse_bind_to_global, joint_local

H_NAME = name_hash("name")
H_MESHES = name_hash("meshes")
H_MESH = name_hash("mesh")
H_MESH_NAME = name_hash("mesh-name")
H_PARTS = name_hash("parts")
H_PART_NAME = name_hash("part-name")
H_ARCHETYPE_NAME = name_hash("archetype-name")
H_JOINTS = name_hash("joints")
H_JOINT = name_hash("joint")
H_JOINT_DATA = 0x002CBAC5
H_PARENT_PART = name_hash("parent-part")
H_CHILD_PART = name_hash("child-part")
H_PARENT_POINT = name_hash("parent-point")
H_CHILD_POINT = name_hash("child-point")
H_ORIENTATION = name_hash("orientation")
H_POINT = name_hash("point")
H_INVERSE_BIND = 0xE4B822AF
H_HARDPOINTS = name_hash("hardpoints")
H_HARDPOINT = name_hash("hardpoint")
ROOT = name_hash("root")


def _vector(element, name, size, default):
    node = child_named(element, name) if element is not None else None
    value = node.value if node is not None else None
    if isinstance(value, list) and len(value) >= size:
        return np.asarray(value[:size], np.float64)
    return np.asarray(default, np.float64)


def lod_meshes(archetype):
    """The meshes an archetype names, most detailed (LOD0) first."""
    holder = child_named(archetype, H_MESHES) if archetype is not None else None
    if holder is None:
        return []
    keys = (hash_of(attrs(mesh).get(H_MESH_NAME)) for mesh in children_named(holder, H_MESH))
    return [key for key in keys if key]


def lod0_mesh(archetype):
    """The most detailed mesh an archetype names (0 if it has none)."""
    meshes = lod_meshes(archetype)
    return meshes[0] if meshes else 0


def collision_shape(archetype, compound=False):
    """The collision shape an archetype names (0 if none).

    ``#f3f067ad`` sits on simple archetypes and parts (in their own space);
    ``#01fcdabb`` on compound archetypes (in the model's space).
    """
    if archetype is None:
        return 0
    node = child_named(archetype, H_COMPOUND_COLLISION if compound else H_COLLISION_ENTRY)
    return hash_of(attrs(node).get(H_COLLISION_NAME)) if node is not None else 0


@dataclass
class Part:
    name: int
    archetype: int
    parent: int                 # index into Model.parts, -1 for the root
    bind: np.ndarray            # global rest transform
    local: np.ndarray           # rest transform relative to the parent
    child_point: np.ndarray     # joint child-point (offset in the parent)
    mesh: int = 0               # rigid LOD0 mesh in the part's space
    lods: list = field(default_factory=list)  # every LOD mesh, LOD0 first
    collision: int = 0          # collision shape in the part's space


@dataclass
class Hardpoint:
    name: int
    part: int
    matrix: np.ndarray          # in the part's space


@dataclass
class Model:
    name: int
    parts: list
    skinned_mesh: int = 0       # the top archetype's own mesh (model space)
    skinned_lods: list = field(default_factory=list)  # its LODs, LOD0 first
    collision: int = 0          # compound collision shape (model space)
    character: bool = False
    hardpoints: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def is_compound(self):
        return len(self.parts) > 1

    def part_index(self):
        return {part.name: index for index, part in enumerate(self.parts)}


def _hardpoints(archetype, part_index):
    out = []
    holder = child_named(archetype, H_HARDPOINTS) if archetype is not None else None
    if holder is None:
        return out
    for hardpoint in children_named(holder, H_HARDPOINT):
        point = _vector(hardpoint, H_POINT, 3, (0, 0, 0))
        quat = _vector(hardpoint, H_ORIENTATION, 4, (1, 0, 0, 0))
        if not np.any(quat):
            quat = np.array([1.0, 0, 0, 0])
        out.append(Hardpoint(hash_of(attrs(hardpoint).get(H_NAME)), part_index,
                             compose(point, quat)))
    return out


def build_model(library, archetype_name):
    """A :class:`Model` for one archetype of an :class:`AssetLibrary`."""
    top = library.archetypes[archetype_name]
    own_mesh = lod0_mesh(top)
    parts_holder = child_named(top, H_PARTS)
    part_rows = []
    if parts_holder is not None:
        for part in children_named(parts_holder, name_hash("part")):
            a = attrs(part)
            part_rows.append((hash_of(a.get(H_PART_NAME)),
                              hash_of(a.get(H_ARCHETYPE_NAME))))
    if not part_rows:
        model = Model(archetype_name, [Part(ROOT, archetype_name, -1, np.eye(4),
                                            np.eye(4), np.zeros(3), own_mesh,
                                            lod_meshes(top), collision_shape(top))])
        model.hardpoints = _hardpoints(top, 0)
        return model

    index = {name: i for i, (name, _) in enumerate(part_rows)}
    parent = [-1] * len(part_rows)
    local = [np.eye(4) for _ in part_rows]
    child_point = [np.zeros(3) for _ in part_rows]
    warnings = []
    joints = child_named(top, H_JOINTS)
    for joint in (children_named(joints, H_JOINT) if joints is not None else []):
        a = attrs(joint)
        p = index.get(hash_of(a.get(H_PARENT_PART)))
        c = index.get(hash_of(a.get(H_CHILD_PART)))
        if p is None or c is None or c == 0:
            warnings.append("joint names an unknown part")
            continue
        data = child_named(joint, H_JOINT_DATA)
        parent_point = _vector(data, H_PARENT_POINT, 3, (0, 0, 0))
        cp = _vector(data, H_CHILD_POINT, 3, (0, 0, 0))
        quat = _vector(data, H_ORIENTATION, 4, (1, 0, 0, 0))
        if not np.any(quat):
            quat = np.array([1.0, 0, 0, 0])
        parent[c] = p
        local[c] = joint_local(parent_point, quat, cp)
        child_point[c] = cp

    # Break any cycle defensively: a part whose chain does not reach the
    # root hangs off the root.
    for i in range(len(parent)):
        seen, j = set(), i
        while j != -1 and j not in seen:
            seen.add(j)
            j = parent[j]
        if j != -1:
            warnings.append("joint cycle")
            parent[i] = 0 if i else -1

    inverse_binds = {}
    for i, (_, part_archetype) in enumerate(part_rows):
        element = library.archetypes.get(part_archetype)
        node = child_named(element, H_INVERSE_BIND) if element is not None else None
        if node is not None and isinstance(node.value, list) and len(node.value) == 12:
            inverse_binds[i] = inverse_bind_to_global(node.value)
    character = bool(inverse_binds)

    binds = [None] * len(part_rows)

    def bind_of(i):
        if binds[i] is None:
            if i in inverse_binds:
                binds[i] = inverse_binds[i]
            elif parent[i] == -1:
                binds[i] = local[i]
            else:
                binds[i] = bind_of(parent[i]) @ local[i]
        return binds[i]

    parts = []
    for i, (name, part_archetype) in enumerate(part_rows):
        bind = bind_of(i)
        if parent[i] == -1:
            rest_local = bind
        else:
            rest_local = np.linalg.inv(bind_of(parent[i])) @ bind
        element = library.archetypes.get(part_archetype)
        if element is None:
            warnings.append(f"part archetype #{part_archetype:08x} not found")
        parts.append(Part(name, part_archetype, parent[i], bind,
                          rest_local if character else local[i], child_point[i],
                          lod0_mesh(element), lod_meshes(element),
                          collision_shape(element)))

    model = Model(archetype_name, parts, skinned_mesh=own_mesh,
                  skinned_lods=lod_meshes(top),
                  collision=collision_shape(top, compound=True),
                  character=character, warnings=warnings)
    model.hardpoints = _hardpoints(top, 0)
    for i, (_, part_archetype) in enumerate(part_rows):
        model.hardpoints += _hardpoints(library.archetypes.get(part_archetype), i)
    return model


def part_archetype_names(library):
    """Archetypes used as parts of another archetype."""
    used = set()
    for archetype in library.archetypes.values():
        holder = child_named(archetype, H_PARTS)
        if holder is None:
            continue
        for part in children_named(holder, name_hash("part")):
            used.add(hash_of(attrs(part).get(H_ARCHETYPE_NAME)))
    return used


def top_level(library, names):
    """``names`` without the archetypes that are parts of other archetypes,
    keeping only those that show something."""
    used = part_archetype_names(library)
    out = []
    for name in names:
        if name in used or name not in library.archetypes:
            continue
        element = library.archetypes[name]
        if lod0_mesh(element) or child_named(element, H_PARTS) is not None:
            out.append(name)
    return list(dict.fromkeys(out))
