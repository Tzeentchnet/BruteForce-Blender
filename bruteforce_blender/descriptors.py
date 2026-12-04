"""Blender-independent interpretation of decoded descriptor trees.

Selects the elements the importer turns into datablocks, labels them, and
checks what can be checked. Element shapes follow the decoded retail data
(see the recomp's docs/ASSETFORMATS.md, "Layer 5"):

* texture libraries hold ``optimized-texture`` entries whose name, format,
  size and ``.tex`` range sit on a ``#1b8535f0`` group child;
* a material's texture slots are ``texture`` elements carrying ``param-id``
  and ``texture-name`` *attributes*;
* a level places entries (``game-object``, ``world-point``, triggers, ...)
  that have a ``transform`` or ``position`` child;
* an animation library groups ``channel`` payload ranges under per-archetype
  entries, and motion sets are ``motion-sequence`` roots.
"""

from dataclasses import asdict, is_dataclass
import json
from pathlib import Path

from .bfassets.bxml import EnumValue, StringId
from .bfassets.names import label, name_hash

try:  # NumPy ships with Blender; headless tools may run without it.
    import numpy as np
except ModuleNotFoundError:  # pragma: no cover - exercised only without NumPy
    np = None


_KNOWN_NAMES = """
acg daxns bfns xsi
animation-library archetype archetype-library archetype-name archetype-ref
animated-texture ambient angle animation-libraries animations
axis background-color base base-archetype block block-index blocks bone
build-number camera-archetype character-archetype characters child-hardpoint
child-part child-point child-rotation channel collision collision-type
color compressed connection constant data-channel data-file data-libraries
data-size data-type default-motion debris-effect decal-archetype duration
du dv effect-archetype end-distance event-channel far-plane float-array format
frame frame-number frame-texture frame-textures frame-type frames geoset group
ground-offset hardpoint hardpoint-name hardpoints height hit-sound image
in-time index-buffer indoor inventory is-indoor is-open is-soft length library-name
light-archetype lod-number lod-switch loop material material-constant
material-library material-ref material-libraries max max-height mesh mesh-library
mesh-name mesh-ref min min-height motion motion-archetype motion-sequence motion-type
name next-motion object-instance object-type objecttypes offset optimized-texture
orientation out-time overlay parent parent-hardpoint parent-part param-id part
part-name path-object physical plane platform-archetype point position projectile-mesh
reference rotation root-bone save-point size sky slide sound-libraries spawn-trigger
start-distance static-effects target terrain texture texture-libraries texture-name
texture-offset texture-library textures top bottom transform transition trigger
type u0 u1 v0 v1 value vertex-buffer vertex-type width world-materials x-offset
z-offset num-frames level-file archetype-set
batch geosets meshes parts joints joint num-indices num-vertices normalmap
detail emissive specular shininess address-u address-v anisotropic left_hand
right_hand BF_GameMaterial BF_C_rtMaterial BF_CS_rtMaterial BF_CSB_rtMaterial
BF_CES_rtMaterial BF_CESB_rtMaterial BF_CA_rtMaterial BF_CAN_rtMaterial
BF_CAS_rtMaterial BF_AE_rtMaterial BF_DetailTextureBlend BF_OceanMaterialBase
BF_PowerupMaterial
io_statuec io_statued io_tablet io_mushroom_lod0 e13_lava e40_lava campfire
"""

TEXTURE_TAGS = frozenset({"texture", "optimized-texture"})
MODEL_TAGS = frozenset({"mesh", "archetype", "object-type"})
ANIMATION_TAGS = frozenset({"motion-sequence", "archetype"})
PLACEMENT_CHILDREN = frozenset({"transform", "position"})
MAP_EXTRA_TAGS = frozenset({"terrain"})
BASE_COLOR_PARAMS = ("color", "diffuse", "base", "albedo")


# -- names ------------------------------------------------------------------

def curated_names():
    return {name_hash(word): word for word in _KNOWN_NAMES.split()}


def parse_hash_key(key):
    """``"#1f1ff7c1"``, ``"1f1ff7c1"`` or ``"0x1f1ff7c1"`` as an int."""
    if not isinstance(key, str):
        raise ValueError(f"invalid name hash {key!r}")
    text = key.strip().lstrip("#")
    try:
        value = int(text, 16)
    except ValueError as error:
        raise ValueError(f"invalid name hash {key!r}") from error
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"invalid name hash {key!r}")
    return value


def load_names_file(path):
    """Curated names plus a JSON names file.

    The file maps hashes to names, two ways:

    * a **list** (or a ``"a|b"`` string) is a set of name *candidates*, as
      the recomp's ``tools/assets.py names`` writes: only a candidate that
      really hashes to the key is used, and only if it is the only one;
    * a plain **string** is a *label* you chose (``"#1f1ff7c1": "Big rock"``).
      It is used as is and overrides every other name, including the in-game
      string-table name. A string that hashes to its key is simply a name.
    """
    names = curated_names()
    if not path:
        return names
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("names file must contain a JSON object")
    for key, entry in raw.items():
        value = parse_hash_key(key)
        if isinstance(entry, str) and "|" not in entry:
            text = entry.strip()
            if text:
                names[value] = text
            continue
        if isinstance(entry, str):
            choices = entry.split("|")
        elif isinstance(entry, list):
            choices = entry
        else:
            continue
        choices = [item for item in choices if isinstance(item, str) and item]
        # Only accept a candidate that really hashes to the key.
        choices = [item for item in choices if _hashes_to(item, value)]
        if len(choices) == 1:
            names.setdefault(value, choices[0])
    return names


def save_names_file(path, labels):
    """Merge ``{hash: label}`` into a JSON names file (created if missing).

    Existing entries are kept unless ``labels`` renames them. Returns the
    number of entries written.
    """
    path = Path(path)
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("names file must contain a JSON object")
    keyed = {parse_hash_key(key): key for key in data}
    for value, text in labels.items():
        key = keyed.get(value, f"#{value:08x}")
        data[key] = text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return len(data)


def _hashes_to(candidate, value):
    try:
        return name_hash(candidate) == value
    except UnicodeEncodeError:
        return False


# -- tree helpers -------------------------------------------------------------

def walk(element):
    yield element
    for child in element.children:
        yield from walk(child)


def tag(element, names):
    return label(element.name, names)


def field(element, name):
    """A named child value or attribute, searching depth-first if not direct."""
    target = name_hash(name)
    for child in element.children:
        if child.name == target and child.value is not None:
            return child.value
    for key, value in element.attributes:
        if key == target:
            return value
    for child in element.children:
        value = field(child, name)
        if value is not None:
            return value
    return None


def value_label(value, names):
    if isinstance(value, StringId):
        return label(value.hash, names)
    if isinstance(value, str):
        return value
    return None


def display_name(element, names, prefix, ordinal):
    value = field(element, "name")
    if isinstance(value, StringId):
        detail = label(value.hash, names)
        return f"{prefix}_{detail[1:]}" if detail.startswith("#") else detail
    if isinstance(value, str) and value.strip():
        return value.strip()
    return f"{prefix}_{ordinal:04d}"


def _json_value(value, names):
    if isinstance(value, StringId):
        return {"stringid": label(value.hash, names)}
    if isinstance(value, EnumValue):
        return {"enum": value.index}
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    if isinstance(value, tuple):
        return list(value)
    if is_dataclass(value):
        return asdict(value)
    return value


def element_to_dict(element, names):
    result = {"name": label(element.name, names)}
    if element.marker is not None:
        result["marker"] = element.marker
    if element.attributes:
        result["attributes"] = {
            label(key, names): _json_value(value, names)
            for key, value in element.attributes
        }
    if element.value is not None:
        result["value"] = _json_value(element.value, names)
    if element.children:
        result["children"] = [element_to_dict(child, names)
                              for child in element.children]
    return result


def metadata_json(element, names):
    return json.dumps(element_to_dict(element, names), ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False)


def document_payload(member_name, document, names):
    return {
        "source": member_name,
        "version": f"{document.version >> 8}.{document.version & 0xFF}",
        "namespaces": [
            [label(prefix, names), label(uri, names)]
            for prefix, uri in document.namespaces
        ],
        "root": element_to_dict(document.root, names),
    }


# -- element selection --------------------------------------------------------

def elements_tagged(document, wanted, names):
    return [node for node in walk(document.root) if tag(node, names) in wanted]


def _outermost(root, predicate):
    """Matching elements, not descending into a match."""
    found = []
    stack = [root]
    while stack:
        node = stack.pop()
        if predicate(node):
            found.append(node)
            continue
        stack.extend(reversed(node.children))
    return found


def texture_entries(document, names):
    return elements_tagged(document, TEXTURE_TAGS, names)


def model_elements(document, names):
    return elements_tagged(document, MODEL_TAGS, names)


def animation_elements(document, names):
    """Motion sets and per-archetype animation entries (not every channel)."""
    return _outermost(document.root,
                      lambda node: tag(node, names) in ANIMATION_TAGS)


def map_elements(document, names):
    """Terrain and every placed entry: the outermost elements with a
    ``transform`` or ``position`` child. Nested points stay in their owner's
    metadata."""
    placement = {name_hash(name) for name in PLACEMENT_CHILDREN}

    def is_placed(node):
        if node is document.root:
            return False
        return (tag(node, names) in MAP_EXTRA_TAGS
                or any(child.name in placement for child in node.children))

    return _outermost(document.root, is_placed)


def material_elements(document, names):
    return elements_tagged(document, {"material"}, names)


def material_texture_refs(material, names):
    """``(param_id, texture_name)`` label pairs for a material's texture slots."""
    param_hash = name_hash("param-id")
    texture_hash = name_hash("texture-name")
    refs = []
    for node in walk(material):
        texture_name = None
        param = None
        for key, value in node.attributes:
            if key == texture_hash:
                texture_name = value_label(value, names)
            elif key == param_hash:
                param = value_label(value, names)
        if texture_name is None and node.name == texture_hash:
            texture_name = value_label(node.value, names)  # element form
        if texture_name:
            refs.append((param, texture_name))
    return refs


def preview_texture(refs, available):
    """The slot to show as a generic Base Color preview, if any resolves.

    Prefers a slot whose param-id reads like a colour; otherwise the first
    slot that resolves. The real slot semantics are not decoded.
    """
    resolved = [(param, name) for param, name in refs if name in available]
    for param, name in resolved:
        if param and param.lower() in BASE_COLOR_PARAMS:
            return name
    return resolved[0][1] if resolved else None


# -- checks -------------------------------------------------------------------

def validate_texture_ranges(documents, names):
    """Bounds and 128-byte alignment of texture ``.tex`` ranges.

    Returns ``(checked, issues)``.
    """
    issues = []
    checked = 0
    for document in documents:
        declared_size = field(document.root, "data-size")
        if not isinstance(declared_size, int):
            continue
        ranges = [(field(node, "offset"), field(node, "size"))
                  for node in texture_entries(document, names)]
        ranges = [(offset, size) for offset, size in ranges
                  if isinstance(offset, int) and isinstance(size, int)]
        if not ranges:
            continue
        checked += len(ranges)
        if np is not None:
            values = np.asarray(ranges, dtype=np.int64)
            offsets, sizes = values[:, 0], values[:, 1]
            bad = int(np.count_nonzero(
                (offsets < 0) | (sizes < 0)
                | (offsets + sizes > declared_size) | (offsets % 128 != 0)
            ))
        else:
            bad = sum(1 for offset, size in ranges
                      if offset < 0 or size < 0
                      or offset + size > declared_size or offset % 128)
        if bad:
            issues.append(
                f"{bad} texture range(s) fail bounds/alignment checks "
                f"against declared data-size {declared_size}"
            )
    return checked, issues
