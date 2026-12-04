"""A durable index (catalog) of what a disc image or bundle can import.

Building it reads every bundle's descriptors once (no payloads: about half a
second a bundle, ``common`` read once) and lists, per bundle, its top-level
models with their object class, in-game name and whether they animate, and
its maps. The catalog is saved as JSON beside the add-on's user data and
reused while the source file keeps its size and modification time.

Blender-independent, so it can run on a worker thread.
"""

import hashlib
import json
import os
from pathlib import Path

from . import FormatError
from . import animation as anim
from . import archetypes as arch
from .assets import AssetLibrary
from .sources import SCHEMA_BUNDLE, FileBundleSource, IsoBundleSource, iso_bundles, \
    load_schema_set

CATALOG_VERSION = 1

# (identifier, label, description) for the category filter.
CATEGORIES = (
    ("CHARACTER", "Characters", "Animated characters and creatures"),
    ("WEAPON", "Weapons", "Weapon models"),
    ("PICKUP", "Pickups", "Ammunition, health and other pickups"),
    ("PROP", "Props", "Static props, scenery and vehicles"),
    ("DEBRIS", "Debris", "Breakable debris bodies"),
    ("OTHER", "Other models", "Effects, lights, decals and unclassified models"),
    ("MAP", "Maps", "Levels: terrain and placed objects"),
)
_CLASS_CATEGORY = {"character": "CHARACTER", "weapon": "WEAPON", "pickup": "PICKUP",
                   "prop": "PROP", "debris": "DEBRIS"}


def source_kind(path):
    """``"bundle"`` for a ``.tgz``, else ``"disc"``."""
    return "bundle" if str(path).lower().endswith(".tgz") else "disc"


def source_key(path):
    """What identifies one version of a source file."""
    path = os.path.abspath(str(path))
    stat = os.stat(path)
    return {"path": os.path.normcase(path), "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns}


def _sources(path):
    """``(common source, [(bundle name, source factory)])`` for a path."""
    if source_kind(path) == "bundle":
        bundle = FileBundleSource(path)
        common = None if bundle.path.name.lower() == SCHEMA_BUNDLE \
            else FileBundleSource(bundle.schema_path)
        return common, [(bundle.name, lambda: bundle)]
    names = iso_bundles(path)
    if SCHEMA_BUNDLE not in (name.lower() for name in names):
        raise FormatError(f"{path}: no data/{SCHEMA_BUNDLE} on this disc")
    common = IsoBundleSource(path, SCHEMA_BUNDLE)
    return common, [(name, (lambda name=name: IsoBundleSource(path, name)))
                    for name in sorted(names, key=str.lower)]


def model_category(library, archetype_name, model):
    if model.character:
        return "CHARACTER"
    return _CLASS_CATEGORY.get(library.archetype_class(archetype_name), "OTHER")


def bundle_assets(library):
    """Catalog rows for the primary bundle loaded into ``library``."""
    rows = []
    for name in arch.top_level(library, library.own_archetypes):
        model = arch.build_model(library, name)
        animated = model.is_compound and bool(
            anim.motion_sets_for(library, name, [part.name for part in model.parts]))
        rows.append({
            "kind": "model", "hash": name,
            "category": model_category(library, name, model),
            "class": library.archetype_class(name) or ("character" if model.character
                                                       else None),
            "display": library.archetype_display_name(name),
            "animated": animated,
        })
    for member_name, _ in library.levels:
        stem = Path(member_name).stem
        rows.append({"kind": "map", "member": member_name, "category": "MAP",
                     "display": stem[len("levels-"):] if stem.startswith("levels-") else stem})
    return rows


def build_catalog(path, progress=None, cancelled=None):
    """Index every bundle of a disc image, or one loose ``.tgz``.

    ``progress(done, total, bundle)`` is called before each bundle;
    ``cancelled()`` returning true stops early (the result is then None).
    A bundle that fails to read is listed with its ``error``.
    """
    key = source_key(path)
    common, bundles = _sources(path)
    schemas, _ = load_schema_set(common if common is not None else bundles[0][1]())
    base = AssetLibrary(index_only=True)
    if common is not None:
        base.add_source(common, schemas, primary=False)
    out = []
    for done, (bundle_name, make_source) in enumerate(bundles):
        if cancelled is not None and cancelled():
            return None
        if progress is not None:
            progress(done, len(bundles), bundle_name)
        entry = {"bundle": bundle_name}
        try:
            library = base.derived()
            library.add_source(make_source(), schemas, primary=True)
            entry["assets"] = bundle_assets(library)
        except (OSError, FormatError, ValueError) as error:
            entry["error"] = str(error)
            entry["assets"] = []
        out.append(entry)
    if progress is not None:
        progress(len(bundles), len(bundles), "")
    return {"version": CATALOG_VERSION, "kind": source_kind(path), "source": key,
            "bundles": out}


def cache_file(cache_dir, path):
    digest = hashlib.sha1(os.path.normcase(os.path.abspath(str(path))).encode("utf-8"))
    return Path(cache_dir) / f"catalog-{digest.hexdigest()[:16]}.json"


def load_cached(cache_dir, path):
    """The saved catalog of ``path`` if it still matches the file, else None."""
    try:
        target = cache_file(cache_dir, path)
        catalog = json.loads(target.read_text(encoding="utf-8"))
        if catalog.get("version") == CATALOG_VERSION and catalog.get("source") == source_key(path):
            return catalog
    except (OSError, ValueError, AttributeError):
        pass
    return None


def save_catalog(cache_dir, path, catalog):
    target = cache_file(cache_dir, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(catalog, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, target)
    return target
