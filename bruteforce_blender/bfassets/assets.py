"""An index of the decoded resources of one bundle plus ``common.tgz``.

The game resolves names across the libraries a level lists, which are always
``common`` and the level's own bundle. :class:`AssetLibrary` loads both (the
bundle second, so its entries win) and indexes meshes, archetypes, materials,
textures, object types, animation channels and motion sets by name hash,
together with the binary payloads (``.ivd``, ``.tex``, ``.chnl``) they point
into. It is Blender-independent.
"""

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import numpy as np

from . import FormatError
from .collision import H_COLLISION_LIBRARY, H_OFFSET
from .bxml import EnumValue, StringId, parse_document
from .geometry import attrs, child_named, children_named
from .names import name_hash

H_NAME = name_hash("name")
H_GROUP = 0x1B8535F0
H_DATA_FILE = name_hash("data-file")

H_MESH_LIBRARY = name_hash("mesh-library")
H_MESH = name_hash("mesh")
H_ARCHETYPE_LIBRARY = name_hash("archetype-library")
H_ARCHETYPE = name_hash("archetype")
H_MATERIAL_LIBRARY = name_hash("material-library")
H_MATERIAL = name_hash("material")
H_TEXTURE_LIBRARY = name_hash("texture-library")
H_OPTIMIZED_TEXTURE = name_hash("optimized-texture")
H_ANIMATED_TEXTURE = name_hash("animated-texture")
H_FRAMES = name_hash("frames")
H_FRAME = name_hash("frame")
H_FRAME_NUMBER = name_hash("frame-number")
H_FRAME_TEXTURES = name_hash("frame-textures")
H_FRAME_TEXTURE = name_hash("frame-texture")
H_FRAME_INDEX = 0x1EF06846   # index into frame-textures
H_ANIMATION_LIBRARY = name_hash("animation-library")
H_CHANNELS = 0xF1B71E33
H_CHANNEL = name_hash("channel")
H_SETS = 0x1517D698
H_ARCHETYPE_SET = name_hash("archetype-set")
H_TARGET = name_hash("target")
H_MOTION_SEQUENCE = name_hash("motion-sequence")
H_OBJECTTYPE_ENTRY = 0xE275FB80
H_BASE = name_hash("base")
H_MESH_NAME = name_hash("mesh-name")
H_MOTION_ARCHETYPE = name_hash("motion-archetype")
H_TYPE = name_hash("type")
H_ID = name_hash("id")
H_VALUE = name_hash("value")
H_STRING_DICTIONARY = name_hash("string-dictionary")
# Object types name their display text (a string-table id) with
# ``stringtable-name``; characters use the unnamed ``#1dd3a49d`` instead.
H_DISPLAY_NAMES = (name_hash("stringtable-name"), 0x1DD3A49D)
STRING_TABLE = "string-table-en.xmb"
H_OBJECT_TYPE = name_hash("object-type")
# ``object-type`` enum indices (found by comparing what each class holds).
OBJECT_CLASSES = {0: "debris", 2: "prop", 3: "character", 4: "light",
                  12: "camera", 17: "effect", 19: "pickup", 20: "weapon",
                  30: "decal"}

# ``BF_GameMaterial``: the game-side half of a material (surface physics).
# Meshes name it; in every material library each one is immediately followed
# by the render material (textures and constants) the game draws it with.
GAME_MATERIAL = 0xEB58AB52

RELEVANT_PREFIXES = ("objects-", "objecttypes-", "materials-", "textures-",
                     "animations-", "levels-")
PAYLOAD_SUFFIXES = (".ivd", ".tex", ".chnl", ".ipn")
# What a catalog (index) pass reads: descriptors only, no payloads, and no
# materials or textures.
INDEX_SKIPPED_PREFIXES = ("materials-", "textures-")


def hash_of(value):
    """The hash of a stringid value (0 if it is not one)."""
    return value.hash if isinstance(value, StringId) else 0


def group_attrs(element):
    """Attributes of an element's ``#1b8535f0`` group child (or its own)."""
    group = child_named(element, H_GROUP)
    return attrs(group) if group is not None else attrs(element)


def _walk(element):
    stack = [element]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def is_relevant(member_name):
    path = PurePosixPath(member_name.lower())
    if path.suffix in PAYLOAD_SUFFIXES:
        return path.name.startswith(RELEVANT_PREFIXES)
    if path.suffix != ".xmb":
        return False
    if path.name.startswith("world-materials"):
        return False
    if path.name == STRING_TABLE:
        return True
    if path.parent.name == "characters" and path.name.startswith("ms_"):
        return True
    return path.name.startswith(RELEVANT_PREFIXES)


def is_index_relevant(member_name):
    """``is_relevant`` for a catalog pass: descriptors without payloads."""
    name = member_name.lower().rsplit("/", 1)[-1]
    return (name.endswith(".xmb") and not name.startswith(INDEX_SKIPPED_PREFIXES)
            and is_relevant(member_name))


@dataclass
class TextureEntry:
    name: int
    format: int
    width: int
    height: int
    offset: int
    size: int
    data: bytes  # the whole .tex payload it points into

    def level0(self):
        return self.data[self.offset:self.offset + self.size]


@dataclass
class Motion:
    set_name: int
    name: int
    duration: float
    targets: list  # (part name hash, channel name hash)


@dataclass
class AssetLibrary:
    meshes: dict = field(default_factory=dict)       # hash -> (element, ivd)
    archetypes: dict = field(default_factory=dict)   # hash -> element
    materials: dict = field(default_factory=dict)    # hash -> element
    render_materials: dict = field(default_factory=dict)  # game -> render hash
    textures: dict = field(default_factory=dict)     # hash -> TextureEntry
    objecttypes: dict = field(default_factory=dict)  # type hash -> info dict
    channels: dict = field(default_factory=dict)     # hash -> (attrs, chnl)
    collisions: dict = field(default_factory=dict)   # shape hash -> (offset, ipn)
    motion_sets: dict = field(default_factory=dict)  # set hash -> [Motion]
    motion_sequences: dict = field(default_factory=dict)  # "ms_x" -> set hash
    levels: list = field(default_factory=list)       # (member, Document)
    strings: dict = field(default_factory=dict)      # string id hash -> text
    own_archetypes: list = field(default_factory=list)   # primary bundle's
    own_materials: list = field(default_factory=list)
    own_motion_sets: list = field(default_factory=list)
    skipped: list = field(default_factory=list)      # "member: reason"
    index_only: bool = False  # descriptors only (see is_index_relevant)
    _display_by_archetype: dict = field(default=None, repr=False)
    _class_by_archetype: dict = field(default=None, repr=False)

    # -- loading -----------------------------------------------------------

    def add_source(self, source, schemas, primary):
        relevant = is_index_relevant if self.index_only else is_relevant
        members = {}
        for member_name, data in source.members():
            if relevant(member_name):
                members[member_name] = data
        for member_name in sorted(members):
            if not member_name.lower().endswith(".xmb"):
                continue
            try:
                document = parse_document(members[member_name], schemas)
            except FormatError as error:
                self.skipped.append(f"{member_name}: {error}")
                continue
            self._add_document(member_name, document, members, primary)

    def _payload(self, member_name, library, members):
        file_name = None
        for key, value in group_attrs(library).items():
            if key == H_DATA_FILE:
                file_name = value
        if not isinstance(file_name, str):
            for key, value in library.attributes:
                if key == H_DATA_FILE:
                    file_name = value
        if not isinstance(file_name, str):
            return None
        directory = member_name.rsplit("/", 1)[0]
        return members.get(f"{directory}/{file_name}")

    def _add_document(self, member_name, document, members, primary):
        root = document.root
        base = member_name.rsplit("/", 1)[-1].lower()
        if root.name == H_STRING_DICTIONARY:
            self._add_strings(root)
            return
        if root.name == H_MOTION_SEQUENCE:
            stem = base[:-4]
            self.motion_sequences[stem] = hash_of(attrs(root).get(H_NAME))
            return
        if base.startswith("levels-"):
            if primary:
                self.levels.append((member_name, document))
            return
        if base.startswith("objecttypes-"):
            self._add_objecttypes(root)
            return
        for library in _walk(root):
            if library.name == H_MESH_LIBRARY:
                if self.index_only:
                    continue
                ivd = self._payload(member_name, library, members)
                if ivd is None:
                    self.skipped.append(f"{member_name}: missing .ivd payload")
                    continue
                for mesh in children_named(library, H_MESH):
                    key = hash_of(attrs(mesh).get(H_NAME))
                    if key:
                        self.meshes[key] = (mesh, ivd)
            elif library.name == H_ARCHETYPE_LIBRARY:
                for archetype in children_named(library, H_ARCHETYPE):
                    key = hash_of(attrs(archetype).get(H_NAME))
                    if key:
                        self.archetypes[key] = archetype
                        if primary:
                            self.own_archetypes.append(key)
            elif library.name == H_MATERIAL_LIBRARY:
                pending_game = 0
                for material in children_named(library, H_MATERIAL):
                    a = attrs(material)
                    key = hash_of(a.get(H_NAME))
                    if not key:
                        continue
                    self.materials[key] = material
                    if hash_of(a.get(H_TYPE)) == GAME_MATERIAL:
                        pending_game = key
                        continue
                    if pending_game:
                        self.render_materials[pending_game] = key
                        pending_game = 0
                    if primary:
                        self.own_materials.append(key)
            elif library.name == H_COLLISION_LIBRARY and not self.index_only:
                ipn = self._payload(member_name, library, members)
                if ipn is None:
                    self.skipped.append(f"{member_name}: missing .ipn payload")
                    continue
                for entry in library.children:
                    a = attrs(entry)
                    key, offset = hash_of(a.get(H_NAME)), a.get(H_OFFSET)
                    if key and isinstance(offset, int):
                        self.collisions[key] = (offset, ipn)
            elif library.name == H_TEXTURE_LIBRARY:
                self._add_textures(member_name, library, members)
            elif library.name == H_ANIMATION_LIBRARY:
                self._add_animations(member_name, library, members, primary)

    def _add_textures(self, member_name, library, members):
        tex = self._payload(member_name, library, members)
        if tex is None:
            self.skipped.append(f"{member_name}: missing .tex payload")
            return
        for entry in children_named(library, H_OPTIMIZED_TEXTURE):
            a = group_attrs(entry)
            values = {name: a.get(name_hash(name)) for name in
                      ("format", "width", "height", "offset", "size")}
            key = hash_of(a.get(H_NAME))
            if not key or not all(isinstance(v, int) for v in values.values()):
                continue
            if values["offset"] < 0 or values["offset"] + values["size"] > len(tex):
                self.skipped.append(f"{member_name}: texture #{key:08x} out of range")
                continue
            self.textures[key] = TextureEntry(name=key, data=tex, **values)
        # An animated texture (flipbook) names its frames' textures; materials
        # use its name, so it stands for its first frame.
        for entry in children_named(library, H_ANIMATED_TEXTURE):
            key = hash_of(group_attrs(entry).get(H_NAME))
            holder = child_named(entry, H_FRAME_TEXTURES)
            names = [hash_of(group_attrs(frame).get(H_NAME))
                     for frame in children_named(holder, H_FRAME_TEXTURE)] if holder else []
            frames = child_named(entry, H_FRAMES)
            first = 0
            for frame in (children_named(frames, H_FRAME) if frames is not None else []):
                a = group_attrs(frame)
                if a.get(H_FRAME_NUMBER) == 0 and isinstance(a.get(H_FRAME_INDEX), int):
                    first = a[H_FRAME_INDEX]
                    break
            if key and 0 <= first < len(names) and names[first] in self.textures:
                self.textures[key] = self.textures[names[first]]

    def _add_animations(self, member_name, library, members, primary):
        holder = child_named(library, H_CHANNELS)
        if holder is not None and not self.index_only:
            chnl = self._payload(member_name, holder, members)
            if chnl is None:
                self.skipped.append(f"{member_name}: missing .chnl payload")
            else:
                for channel in children_named(holder, H_CHANNEL):
                    a = group_attrs(channel)
                    key = hash_of(a.get(H_NAME))
                    if key:
                        self.channels[key] = (a, chnl)
        sets = child_named(library, H_SETS)
        if sets is None:
            return
        for motion_set in children_named(sets, H_ARCHETYPE_SET):
            set_name = hash_of(group_attrs(motion_set).get(H_NAME))
            motions = []
            for motion in children_named(motion_set, H_ARCHETYPE):
                a = group_attrs(motion)
                targets = []
                for target in children_named(motion, H_TARGET):
                    t = group_attrs(target)
                    targets.append((hash_of(t.get(name_hash("type"))),
                                    hash_of(t.get(H_NAME)),
                                    hash_of(t.get(name_hash("data-channel")))))
                motions.append(Motion(set_name, hash_of(a.get(H_NAME)),
                                      float(a.get(name_hash("duration")) or 0.0),
                                      targets))
            self.motion_sets[set_name] = motions
            if primary:
                self.own_motion_sets.append(set_name)

    def _add_strings(self, root):
        for entry in root.children:
            a = attrs(entry)
            key, text = hash_of(a.get(H_ID)), a.get(H_VALUE)
            if key and isinstance(text, str):
                self.strings[key] = text

    def _add_objecttypes(self, root):
        for entry in _walk(root):
            if entry.name != H_OBJECTTYPE_ENTRY:
                continue
            type_name = 0
            mesh_name = 0
            motion = None
            display = 0
            kind = None
            for key, value in entry.attributes:
                if key == H_MOTION_ARCHETYPE and isinstance(value, str):
                    motion = value.lower()
            for node in _walk(entry):
                if node is not entry and node.name == H_OBJECTTYPE_ENTRY:
                    continue
                if node.name != H_BASE:
                    continue
                a = attrs(node)
                if not type_name and hash_of(a.get(H_NAME)):
                    type_name = hash_of(a.get(H_NAME))
                if not mesh_name and hash_of(a.get(H_MESH_NAME)):
                    mesh_name = hash_of(a.get(H_MESH_NAME))
                for key in H_DISPLAY_NAMES:
                    if not display and hash_of(a.get(key)):
                        display = hash_of(a.get(key))
                if kind is None and isinstance(a.get(H_OBJECT_TYPE), EnumValue):
                    kind = OBJECT_CLASSES.get(a[H_OBJECT_TYPE].index)
            if not mesh_name:
                # Some entries carry mesh-name themselves, not on a base.
                mesh_name = hash_of(attrs(entry).get(H_MESH_NAME))
            if not display:
                a = attrs(entry)
                for key in H_DISPLAY_NAMES:
                    if not display and hash_of(a.get(key)):
                        display = hash_of(a.get(key))
            if type_name:
                self.objecttypes[type_name] = {"archetype": mesh_name or type_name,
                                               "motion": motion,
                                               "display": display,
                                               "class": kind}

    def derived(self):
        """A copy to load a further (primary) bundle into, so a catalog pass
        reads ``common`` once. Containers are copied; elements are shared."""
        copy = AssetLibrary(index_only=self.index_only)
        for name, value in self.__dict__.items():
            if name.startswith("own_") or name in ("levels", "skipped")                     or name.startswith("_"):
                continue
            if isinstance(value, (dict, list)):
                setattr(copy, name, type(value)(value))
        return copy

    # -- lookups -------------------------------------------------------------

    def archetype_for_type(self, type_name):
        """The archetype an object type shows, or None."""
        info = self.objecttypes.get(type_name)
        candidates = [info["archetype"]] if info else []
        candidates.append(type_name)
        for candidate in candidates:
            if candidate in self.archetypes:
                return candidate
        return None

    def type_display_name(self, type_name):
        """The English in-game name of an object type, or None."""
        info = self.objecttypes.get(type_name)
        if not info or not info["display"]:
            return None
        return clean_display_text(self.strings.get(info["display"]))

    def archetype_display_name(self, archetype_name):
        """The in-game name of the object type(s) that show an archetype.

        The bundle's own object types win over ``common``'s (they are indexed
        later). If no object type shows it, or none has a name, None.
        """
        if self._display_by_archetype is None:
            names = {}
            for type_name, info in self.objecttypes.items():
                text = self.type_display_name(type_name)
                if text:
                    names[info["archetype"]] = text
            self._display_by_archetype = names
        return self._display_by_archetype.get(archetype_name)

    def archetype_class(self, archetype_name):
        """"prop", "debris", "pickup", … for the object type showing it."""
        if self._class_by_archetype is None:
            classes = {}
            for info in self.objecttypes.values():
                if info["class"]:
                    classes[info["archetype"]] = info["class"]
            self._class_by_archetype = classes
        return self._class_by_archetype.get(archetype_name)

    def motion_set_for_type(self, type_name):
        info = self.objecttypes.get(type_name)
        if not info or not info["motion"]:
            return None
        return self.motion_sequences.get(info["motion"])


# String-table entries the developers left unfilled.
PLACEHOLDER_TEXTS = frozenset({"no nice name"})


def clean_display_text(text):
    """String-table text as a one-line name: no ``^c1``/``^f(`` codes."""
    if not isinstance(text, str):
        return None
    text = re.sub(r"\^(?:c\d|f\(\d|\))", "", text)
    text = " ".join(text.split())
    if text.lower() in PLACEHOLDER_TEXTS:
        return None
    return text[:60] or None


def load_library(primary_source, common_source, schemas, index_only=False):
    """Index ``common`` first, then the bundle itself (its entries win)."""
    library = AssetLibrary(index_only=index_only)
    if common_source is not None:
        library.add_source(common_source, schemas, primary=False)
    library.add_source(primary_source, schemas, primary=True)
    return library


def texture_has_alpha(rgba):
    return bool(np.any(rgba[..., 3] < 0.99))
