import sys, json, struct, functools
sys.path.insert(0, r"H:/GitHub/BruteForce-Blender/bruteforce_blender")
from bfassets.bundle import iter_members
from bfassets.bxml import parse_document, StringId, EnumValue
from bfassets.bxsd import SchemaSet, parse_schema
from bfassets.names import name_hash, label
DATA = r"F:/GitHub/BruteForce/game/disc/data/"
NAMES_PATH = r"F:/GitHub/BruteForce/build/assets/name-candidates.json"

@functools.lru_cache(None)
def schemas():
    return SchemaSet([parse_schema(d) for _, d in iter_members(DATA+"common.tgz", suffixes=(".xsb",))])

@functools.lru_cache(None)
def names():
    raw = json.load(open(NAMES_PATH))
    out = {}
    for k, v in raw.items():
        c = v if isinstance(v, list) else v.split("|")
        out[int(k.lstrip("#"), 16)] = "|".join(c)
    sys.path.insert(0, r"H:/GitHub/BruteForce-Blender")
    from bruteforce_blender.descriptors import curated_names
    out.update(curated_names())
    return out

@functools.lru_cache(None)
def members(bundle):
    return dict(iter_members(DATA+bundle+".tgz", include_empty=True))

def doc(bundle, member):
    return parse_document(members(bundle)[member], schemas())

def L(h): return label(h, names())

def jv(v):
    if isinstance(v, StringId): return "$"+L(v.hash)
    if isinstance(v, EnumValue): return f"enum{v.index}"
    if isinstance(v, bytes): return v.hex()
    return v

def dump(el, depth=0, maxchild=None, out=None, maxdepth=99):
    out = out if out is not None else sys.stdout
    attrs = " ".join(f"{L(k)}={jv(v)!r}" for k, v in el.attributes)
    val = "" if el.value is None else f" = {jv(el.value)!r}"[:300]
    out.write("  "*depth + f"<{L(el.name)}> {attrs}{val}\n")
    if depth >= maxdepth: return
    kids = el.children if maxchild is None else el.children[:maxchild]
    for c in kids: dump(c, depth+1, maxchild, out, maxdepth)
    if maxchild is not None and len(el.children) > maxchild:
        out.write("  "*(depth+1) + f"... {len(el.children)-maxchild} more\n")
