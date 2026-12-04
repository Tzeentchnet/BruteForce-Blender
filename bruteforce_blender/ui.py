"""Blender UI: preferences, the Brute Force sidebar panel, its asset browser
and the import operators.

The disc image (and, in Advanced Mode, a loose bundle) is kept in the
add-on preferences and mirrored to ``settings.json`` in the add-on's user
folder, so it survives a restart even when preferences are not saved. Picking
one builds a catalog of its assets on a worker thread; the catalog is saved
as JSON in the same folder and reused until the file changes.
"""

import json
import os
from pathlib import Path
import threading

import bpy
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, IntProperty, PointerProperty,
    StringProperty,
)
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup, UIList

from .bfassets import FormatError
from .bfassets import catalog as cat
from .bfassets.sources import iso_bundles
from .brute_import import (
    ImportOptions, clear_cache, collect_renames, import_bundle, import_catalog_asset,
    import_iso_bundle,
)
from .descriptors import curated_names, load_names_file, save_names_file

ADDON_ID = __package__

_CATEGORY_ITEMS = (
    ("ALL", "Everything", "Models, materials, animations and the map"),
    ("MODELS", "Models", "The bundle's models with their materials"),
    ("MATERIALS", "Materials", "Every material of the bundle, with its textures"),
    ("ANIMATIONS", "Animations", "Characters and animated models with their motions"),
    ("MAPS", "Maps", "Terrain and placed objects of the bundle's level"),
)
_NAMES_DESCRIPTION = (
    "Optional JSON names file: {\"#hash\": \"Name\"} entries name assets "
    "(and override in-game names); lists are name candidates, as "
    "tools/assets.py names writes them"
)
_CATEGORY_ICONS = {
    "CHARACTER": "ARMATURE_DATA", "WEAPON": "SHADERFX", "PICKUP": "FUND",
    "PROP": "MESH_CUBE", "DEBRIS": "MOD_EXPLODE", "OTHER": "OBJECT_DATAMODE",
    "MAP": "WORLD",
}
_SETTINGS = ("disc_image", "bundle_path", "browse_source", "advanced_mode",
             "import_lods", "import_collision", "names_path")


# -- user folder and settings mirror ---------------------------------------------

def user_dir():
    """The add-on's own folder for settings and catalogs."""
    try:
        return Path(bpy.utils.extension_path_user(ADDON_ID, path="", create=True))
    except (ValueError, TypeError, AttributeError, OSError):
        return Path(bpy.utils.user_resource("CONFIG", path="bruteforce_blender",
                                            create=True))


def catalog_dir():
    return user_dir() / "catalogs"


def _settings_file():
    return user_dir() / "settings.json"


def prefs(context=None):
    addon = (context or bpy.context).preferences.addons.get(ADDON_ID)
    return addon.preferences if addon is not None else None


_RESTORING = [False]


def _save_settings(p):
    if _RESTORING[0]:
        return
    try:
        target = _settings_file()
        target.write_text(json.dumps({key: getattr(p, key) for key in _SETTINGS},
                                     indent=1), encoding="utf-8")
    except OSError:
        pass
    try:
        bpy.context.preferences.is_dirty = True  # saved with auto-save preferences
    except (AttributeError, TypeError):
        pass


def restore_settings():
    """Apply ``settings.json`` to the preferences (it is always the newest)."""
    p = prefs()
    if p is None:
        return
    try:
        saved = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _save_settings(p)  # first run: mirror what the preferences hold
        return
    if not isinstance(saved, dict):
        return
    _RESTORING[0] = True
    try:
        for key in _SETTINGS:
            value = saved.get(key)
            if value is not None and value != getattr(p, key):
                try:
                    setattr(p, key, value)
                except (TypeError, ValueError):
                    pass
    finally:
        _RESTORING[0] = False


def _on_setting(self, context):
    _save_settings(self)


def _on_source(self, context):
    _save_settings(self)
    if not _RESTORING[0]:
        browse_source_changed()


def _on_names(self, context):
    _save_settings(self)
    populate_browser()


class BruteForcePreferences(AddonPreferences):
    bl_idname = ADDON_ID

    disc_image: StringProperty(
        name="Disc image",
        description=("Your Brute Force Xbox disc image (.iso/.xiso). Kept across "
                     "restarts; its assets are indexed for the asset browser"),
        subtype="FILE_PATH", update=_on_source,
    )
    bundle_path: StringProperty(
        name="Bundle",
        description=("A loose Brute Force .tgz bundle (common.tgz must be beside it), "
                     "for the asset browser in Advanced Mode"),
        subtype="FILE_PATH", update=_on_source,
    )
    browse_source: EnumProperty(
        name="Browse",
        description="What the asset browser lists",
        items=(("DISC", "Disc Image", "Assets of every bundle on the disc image"),
               ("BUNDLE", "Bundle", "Assets of the loose bundle")),
        default="DISC", update=_on_source,
    )
    advanced_mode: BoolProperty(
        name="Advanced Mode",
        description="Show loose-bundle import, names files and other advanced tools",
        default=False, update=_on_source,
    )
    import_lods: BoolProperty(
        name="Import LODs",
        description=("Also import the lower levels of detail (by default only the "
                     "most detailed one). They go in a viewport-disabled 'LODs' "
                     "collection of each model"),
        default=False, update=_on_setting,
    )
    import_collision: BoolProperty(
        name="Import Collision",
        description=("Also import collision shapes as wireframe meshes (models, "
                     "terrain blocks and invisible walls), excluded from renders"),
        default=False, update=_on_setting,
    )
    names_path: StringProperty(
        name="Names file",
        description=_NAMES_DESCRIPTION, subtype="FILE_PATH", update=_on_names,
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "disc_image")
        column = layout.column(heading="Import")
        column.prop(self, "import_lods")
        column.prop(self, "import_collision")
        layout.prop(self, "advanced_mode")
        if self.advanced_mode:
            layout.prop(self, "bundle_path")
            layout.prop(self, "names_path")
        row = layout.row()
        row.label(text=f"Index cache: {catalog_dir()}")
        row.operator(BRUTEFORCE_OT_clear_index.bl_idname, text="", icon="TRASH")


def import_options(context=None):
    p = prefs(context)
    if p is None:
        return ImportOptions()
    return ImportOptions(lods=p.import_lods, collision=p.import_collision)


def browse_path(context=None):
    """The file the asset browser lists: the disc image, or (Advanced Mode,
    'Bundle') the loose bundle."""
    p = prefs(context)
    if p is None:
        return ""
    if p.advanced_mode and p.browse_source == "BUNDLE":
        path = p.bundle_path
    else:
        path = p.disc_image
    return bpy.path.abspath(path) if path else ""


def _names_for_labels():
    p = prefs()
    if p is not None and p.names_path:
        try:
            return load_names_file(bpy.path.abspath(p.names_path))
        except (OSError, ValueError):
            pass
    return curated_names()


# -- catalog (index) state ----------------------------------------------------------

class _IndexState:
    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.cancel = None       # threading.Event of the running build
        self.path = ""           # what the running build (or the catalog) is of
        self.catalog = None      # the loaded catalog dict
        self.progress = None     # (done, total, bundle) while building
        self.error = ""
        self.finished = None     # (path, catalog or None, error) from the worker


STATE = _IndexState()


def _redraw():
    wm = getattr(bpy.context, "window_manager", None)
    for window in (wm.windows if wm else []):
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _worker(path, cancel):
    def progress(done, total, bundle):
        with STATE.lock:
            STATE.progress = (done, total, bundle)
    try:
        catalog = cat.build_catalog(path, progress, cancel.is_set)
        error = ""
        if catalog is not None:
            cat.save_catalog(catalog_dir(), path, catalog)
    except (OSError, FormatError, ValueError) as exc:
        catalog, error = None, str(exc)
    with STATE.lock:
        if not cancel.is_set():
            STATE.finished = (path, catalog, error)


def _poll_index():
    """Timer: report progress and pick up a finished build."""
    with STATE.lock:
        finished, STATE.finished = STATE.finished, None
    if finished is not None:
        path, catalog, error = finished
        if path == STATE.path:
            STATE.catalog, STATE.error, STATE.progress = catalog, error, None
            STATE.thread = None
            populate_browser()
        _redraw()
    running = STATE.thread is not None and STATE.thread.is_alive()
    if running:
        _redraw()
        return 0.25
    STATE.thread = None
    return None


def start_index(path, force=False, wait=False):
    """Load the saved catalog of ``path`` or build it (on a worker thread
    unless ``wait``)."""
    if STATE.cancel is not None:
        STATE.cancel.set()
    STATE.path, STATE.catalog, STATE.error, STATE.progress = path, None, "", None
    STATE.thread = None
    if not path:
        populate_browser()
        return
    if not os.path.isfile(path):
        STATE.error = "file not found"
        populate_browser()
        return
    if not force:
        catalog = cat.load_cached(catalog_dir(), path)
        if catalog is not None:
            STATE.catalog = catalog
            populate_browser()
            return
    STATE.cancel = threading.Event()
    if wait or bpy.app.background:
        _worker(path, STATE.cancel)
        _poll_index()
        return
    STATE.progress = (0, 0, "")
    STATE.thread = threading.Thread(target=_worker, args=(path, STATE.cancel),
                                    name="bruteforce-index", daemon=True)
    STATE.thread.start()
    populate_browser()
    if not bpy.app.timers.is_registered(_poll_index):
        bpy.app.timers.register(_poll_index, first_interval=0.25, persistent=True)


def browse_source_changed():
    path = browse_path()
    if path != STATE.path or (STATE.catalog is None and STATE.thread is None):
        # Without a UI (scripts, tests) catalogs are only built on request.
        if bpy.app.background and path and \
                cat.load_cached(catalog_dir(), path) is None:
            STATE.path, STATE.catalog, STATE.error = path, None, ""
            populate_browser()
            return
        start_index(path)


# -- the browser's list ----------------------------------------------------------

class BruteForceCatalogItem(PropertyGroup):
    # ``name`` (the label) comes with PropertyGroup.
    bundle: StringProperty()
    kind: StringProperty()        # "model" or "map"
    category: StringProperty()
    key: StringProperty()         # "#hash" of a model, member path of a map
    detail: StringProperty()      # class / in-game info shown as a tooltip-ish column
    animated: BoolProperty()


_ENUM_CACHE = {"categories": [], "bundles": []}


def _category_items(self, context):
    counts = {}
    for item in getattr(self, "items", []):
        counts[item.category] = counts.get(item.category, 0) + 1
    items = [("ALL", f"All ({sum(counts.values())})", "Every asset")]
    for i, (key, label, description) in enumerate(cat.CATEGORIES, 1):
        items.append((key, f"{label} ({counts.get(key, 0)})", description,
                      _CATEGORY_ICONS[key], i))
    items[0] = items[0] + ("NONE", 0)
    _ENUM_CACHE["categories"] = items
    return items


def _bundle_items(self, context):
    names = []
    catalog = STATE.catalog
    for entry in (catalog or {}).get("bundles", []):
        if entry.get("assets"):
            names.append(entry["bundle"])
    items = [("ALL", "All bundles", "Assets of every bundle")]
    items += [(name, Path(name).stem, f"Assets of {name}") for name in names]
    _ENUM_CACHE["bundles"] = items
    return items


def _on_filter(self, context):
    _redraw()


class BruteForceBrowser(PropertyGroup):
    items: CollectionProperty(type=BruteForceCatalogItem)
    active: IntProperty(name="Asset", default=0)
    category: EnumProperty(name="Type", description="Show one asset type",
                           items=_category_items, update=_on_filter)
    bundle: EnumProperty(name="Bundle", description="Show one bundle's assets",
                         items=_bundle_items, update=_on_filter)


def browser(context=None):
    wm = (context or bpy.context).window_manager
    return getattr(wm, "bruteforce_browser", None)


def populate_browser():
    """Fill the browser list from the loaded catalog."""
    b = browser()
    if b is None:
        return
    b.items.clear()
    catalog = STATE.catalog
    if catalog is None:
        return
    names = _names_for_labels()
    for entry in catalog.get("bundles", []):
        bundle = entry["bundle"]
        for asset in entry.get("assets", []):
            item = b.items.add()
            item.bundle = bundle
            item.kind = asset["kind"]
            item.category = asset["category"]
            item.animated = bool(asset.get("animated"))
            if asset["kind"] == "map":
                item.key = asset["member"]
                item.name = f"{asset.get('display') or Path(bundle).stem} map"
                item.detail = "map"
            else:
                key = int(asset["hash"])
                item.key = f"#{key:08x}"
                item.name = names.get(key) or asset.get("display") or \
                    f"{asset.get('class') or 'model'}_{key:08x}"
                item.detail = asset.get("class") or "model"
    if b.active >= len(b.items):
        b.active = 0


def catalog_asset(item):
    """The catalog row (dict) of a browser item."""
    if item.kind == "map":
        return {"kind": "map", "member": item.key,
                "display": item.name[:-4] if item.name.endswith(" map") else item.name}
    return {"kind": "model", "hash": int(item.key.lstrip("#"), 16)}


class BRUTEFORCE_UL_assets(UIList):
    bl_idname = "BRUTEFORCE_UL_assets"

    def draw_item(self, context, layout, data, item, icon, active_data, active_property,
                  index=0, flt_flag=0):
        row = layout.row(align=True)
        row.label(text=item.name, icon=_CATEGORY_ICONS.get(item.category, "OBJECT_DATAMODE"))
        if item.animated:
            row.label(text="", icon="ACTION")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=Path(item.bundle).stem)

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        category, bundle = data.category, data.bundle
        needle = self.filter_name.lower()
        flags = []
        for item in items:
            shown = ((category == "ALL" or item.category == category)
                     and (bundle == "ALL" or item.bundle == bundle)
                     and (not needle or needle in item.name.lower()
                          or needle in item.key.lower()))
            flags.append(self.bitflag_filter_item if shown != self.use_filter_invert else 0)
        order = []
        if self.use_filter_sort_alpha:
            order = bpy.types.UI_UL_list.sort_items_by_name(items, "name")
        return flags, order


# -- operators -------------------------------------------------------------------

def _lods_prop():
    return BoolProperty(name="Import LODs", description="Also import lower levels of "
                        "detail (default: the add-on preference)", options={"SKIP_SAVE"})


def _collision_prop():
    return BoolProperty(name="Import Collision", description="Also import collision "
                        "shapes (default: the add-on preference)", options={"SKIP_SAVE"})


def _operator_options(operator, context):
    options = import_options(context)
    if operator.properties.is_property_set("import_lods"):
        options.lods = operator.import_lods
    if operator.properties.is_property_set("import_collision"):
        options.collision = operator.import_collision
    return options


def _draw_options(operator, layout, context):
    options = import_options(context)
    if not operator.properties.is_property_set("import_lods"):
        operator.import_lods = options.lods
    if not operator.properties.is_property_set("import_collision"):
        operator.import_collision = options.collision
    layout.prop(operator, "import_lods")
    layout.prop(operator, "import_collision")


def _report_result(operator, result):
    extra = ""
    if result.get("lod_meshes"):
        extra += f", {result['lod_meshes']} LOD meshes"
    if result.get("collision_shapes"):
        extra += f", {result['collision_shapes']} collision shapes"
    operator.report({"INFO"}, (
        f"{result['bundle']}: {result['models']} models, "
        f"{result['materials']} materials, {result['images']} images, "
        f"{result['actions']} actions, {result['placements']} placed objects, "
        f"{result['terrain_layers']} terrain layers{extra}"
    ))
    warning_count = len(result["warnings"])
    if warning_count:
        operator.report(
            {"WARNING"},
            f"{warning_count} issue(s); see the generated BF import warnings text",
        )


def _names_path(operator_path, context):
    if operator_path:
        return bpy.path.abspath(operator_path)
    p = prefs(context)
    return bpy.path.abspath(p.names_path) if p is not None and p.names_path else ""


# Blender requires enum item strings to stay referenced from Python, so the
# listing for the most recently inspected disc image is kept here.
_ISO_ITEMS_CACHE = {"key": None, "items": []}
_NO_BUNDLE = ("NONE", "(select a Brute Force disc image)", "")


def _iso_bundle_items(self, context):
    path = bpy.path.abspath(self.filepath) if self.filepath else ""
    try:
        stat = os.stat(path) if path else None
    except OSError:
        stat = None
    if stat is None or not os.path.isfile(path):
        _ISO_ITEMS_CACHE.update(key=None, items=[_NO_BUNDLE])
        return _ISO_ITEMS_CACHE["items"]
    key = (os.path.normcase(path), stat.st_size, stat.st_mtime_ns)
    if _ISO_ITEMS_CACHE["key"] != key:
        try:
            bundles = iso_bundles(path)
            items = [(name, name, f"data/{name} on the disc") for name in bundles]
            if not items:
                items = [("NONE", "(no data/*.tgz bundles on this disc)", "")]
        except (OSError, FormatError) as error:
            items = [("NONE", "(not a readable Xbox disc image)", str(error))]
        _ISO_ITEMS_CACHE.update(key=key, items=items)
    return _ISO_ITEMS_CACHE["items"]


class IMPORT_SCENE_OT_bruteforce_bundle(Operator):
    """Import a whole loose Brute Force .tgz bundle (common.tgz must be beside it)"""

    bl_idname = "import_scene.bruteforce_bundle"
    bl_label = "Import Brute Force Bundle"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(
        name="Bundle",
        description="Select a Brute Force .tgz bundle; common.tgz must be beside it",
        subtype="FILE_PATH",
    )
    filter_glob: StringProperty(default="*.tgz", options={"HIDDEN"})
    category: EnumProperty(name="Content", description="Which content to import",
                           items=_CATEGORY_ITEMS, default="ALL")
    names_path: StringProperty(name="Names file (optional)",
                               description=_NAMES_DESCRIPTION, subtype="FILE_PATH")
    import_lods: _lods_prop()
    import_collision: _collision_prop()

    def invoke(self, context, event):
        p = prefs(context)
        if p is not None and not self.filepath and p.bundle_path:
            self.filepath = p.bundle_path
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "category")
        layout.prop(self, "names_path")
        _draw_options(self, layout, context)

    def execute(self, context):
        try:
            result = import_bundle(context, bpy.path.abspath(self.filepath), self.category,
                                   _names_path(self.names_path, context),
                                   _operator_options(self, context))
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        p = prefs(context)
        if self.options.is_invoke and p is not None and p.bundle_path != self.filepath:
            p.bundle_path = self.filepath  # remembered and indexed
        _report_result(self, result)
        return {"FINISHED"}


class IMPORT_SCENE_OT_bruteforce_iso(Operator):
    """Import one whole data bundle directly from a Brute Force Xbox disc image"""

    bl_idname = "import_scene.bruteforce_iso"
    bl_label = "Import Brute Force Disc Image"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(name="Disc image",
                             description="Select a Brute Force Xbox .iso/.xiso disc image",
                             subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.iso;*.xiso", options={"HIDDEN"})
    bundle: EnumProperty(name="Bundle",
                         description="Which data/*.tgz bundle on the disc to import",
                         items=_iso_bundle_items)
    bundle_name: StringProperty(
        name="Bundle name",
        description=("Bundle to import when run from a script, e.g. 'tutorial' or "
                     "'m01_a.tgz'; overrides the list"),
        options={"HIDDEN", "SKIP_SAVE"},
    )
    category: EnumProperty(name="Content", description="Which content to import",
                           items=_CATEGORY_ITEMS, default="ALL")
    names_path: StringProperty(name="Names file (optional)",
                               description=_NAMES_DESCRIPTION, subtype="FILE_PATH")
    import_lods: _lods_prop()
    import_collision: _collision_prop()

    def invoke(self, context, event):
        p = prefs(context)
        if p is not None and not self.filepath and p.disc_image:
            self.filepath = p.disc_image
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "bundle")
        layout.prop(self, "category")
        p = prefs(context)
        if p is not None and p.advanced_mode:
            layout.prop(self, "names_path")
        _draw_options(self, layout, context)
        layout.label(text="Nothing is extracted from the disc image.")

    def execute(self, context):
        bundle = self.bundle_name or self.bundle
        if not bundle or bundle == "NONE":
            self.report({"ERROR"}, "Choose a bundle from the disc image")
            return {"CANCELLED"}
        try:
            result = import_iso_bundle(context, bpy.path.abspath(self.filepath), bundle,
                                       self.category, _names_path(self.names_path, context),
                                       _operator_options(self, context))
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        p = prefs(context)
        if self.options.is_invoke and p is not None and p.disc_image != self.filepath:
            p.disc_image = self.filepath  # remembered and indexed
        _report_result(self, result)
        return {"FINISHED"}


class IMPORT_SCENE_OT_bruteforce_asset(Operator):
    """Import the asset selected in the Brute Force asset browser"""

    bl_idname = "import_scene.bruteforce_asset"
    bl_label = "Import Selected Asset"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(name="Index", description="Browser row (-1: the selected one)",
                       default=-1, options={"HIDDEN", "SKIP_SAVE"})
    import_lods: _lods_prop()
    import_collision: _collision_prop()

    @classmethod
    def poll(cls, context):
        b = browser(context)
        return b is not None and len(b.items) > 0 and STATE.catalog is not None

    def execute(self, context):
        b = browser(context)
        index = b.active if self.index < 0 else self.index
        if not 0 <= index < len(b.items):
            self.report({"ERROR"}, "Select an asset in the list first")
            return {"CANCELLED"}
        item = b.items[index]
        path = STATE.path
        try:
            result = import_catalog_asset(context, path, item.bundle, catalog_asset(item),
                                          _names_path("", context),
                                          _operator_options(self, context))
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _report_result(self, result)
        return {"FINISHED"}


class BRUTEFORCE_OT_rebuild_index(Operator):
    """Index the assets of the disc image (or bundle) again"""

    bl_idname = "bruteforce.rebuild_index"
    bl_label = "Rebuild Asset Index"
    bl_options = {"REGISTER"}

    wait: BoolProperty(name="Wait", description="Build on this thread (for scripts)",
                       default=False, options={"HIDDEN", "SKIP_SAVE"})
    force: BoolProperty(name="Force", description="Ignore a saved index",
                        default=True, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        path = browse_path(context)
        if not path:
            self.report({"ERROR"}, "Choose a Brute Force disc image first")
            return {"CANCELLED"}
        start_index(path, force=self.force, wait=self.wait)
        if STATE.error:
            self.report({"ERROR"}, f"Could not index {Path(path).name}: {STATE.error}")
            return {"CANCELLED"}
        return {"FINISHED"}


class BRUTEFORCE_OT_clear_index(Operator):
    """Delete the saved asset indexes (they are rebuilt when needed)"""

    bl_idname = "bruteforce.clear_index"
    bl_label = "Clear Saved Asset Indexes"
    bl_options = {"REGISTER"}

    def execute(self, context):
        removed = 0
        for path in catalog_dir().glob("catalog-*.json"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        self.report({"INFO"}, f"Removed {removed} saved index(es)")
        return {"FINISHED"}


def _last_names_file():
    for collection in reversed(bpy.data.collections):
        path = collection.get("bruteforce_names_file")
        if isinstance(path, str) and path:
            return path
    return ""


class EXPORT_SCENE_OT_bruteforce_names(Operator):
    """Save the names you gave imported models and materials to a names
    file, so later imports use them"""

    bl_idname = "export_scene.bruteforce_names"
    bl_label = "Save Brute Force Names File"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="Names file",
                             description="JSON names file to create or update",
                             subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        if not self.filepath:
            p = prefs(context)
            self.filepath = (_last_names_file() or (p.names_path if p else "")
                             or "bruteforce-names.json")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        path = bpy.path.abspath(self.filepath)
        if not path.lower().endswith(".json"):
            path += ".json"
        renames = collect_renames()
        if not renames:
            self.report({"WARNING"}, "No renamed Brute Force models or materials "
                        "in this file: rename some first")
            return {"CANCELLED"}
        try:
            total = save_names_file(path, renames)
        except (OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Saved {len(renames)} name(s) to {path} "
                    f"({total} in the file)")
        p = prefs(context)
        if self.options.is_invoke and p is not None and not p.names_path:
            p.names_path = path  # later imports use it
        return {"FINISHED"}


# -- panel -----------------------------------------------------------------------

class VIEW3D_PT_bruteforce_importer(Panel):
    bl_label = "Brute Force Assets"
    bl_idname = "VIEW3D_PT_bruteforce_importer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Brute Force"

    def draw(self, context):
        layout = self.layout
        p = prefs(context)
        if p is None:
            layout.label(text="Enable the add-on to use it.", icon="ERROR")
            return
        layout.prop(p, "disc_image", text="")
        layout.operator(IMPORT_SCENE_OT_bruteforce_iso.bl_idname, icon="DISC",
                        text="Import Disc Image Bundle...")

        box = layout.box()
        header = box.row()
        header.label(text="Asset Browser", icon="PACKAGE")
        header.operator(BRUTEFORCE_OT_rebuild_index.bl_idname, text="", icon="FILE_REFRESH")
        self._draw_status(box)
        b = browser(context)
        if b is not None and STATE.catalog is not None:
            filters = box.column(align=True)
            filters.prop(b, "category", text="")
            filters.prop(b, "bundle", text="", icon="PACKAGE")
            box.template_list(BRUTEFORCE_UL_assets.bl_idname, "", b, "items", b, "active",
                              rows=8)
            row = box.row(align=True)
            row.prop(p, "import_lods", toggle=True)
            row.prop(p, "import_collision", toggle=True)
            selected = b.items[b.active].name if 0 <= b.active < len(b.items) else ""
            box.operator(IMPORT_SCENE_OT_bruteforce_asset.bl_idname, icon="IMPORT",
                         text=f"Import {selected}" if selected else "Import Selected")

        layout.prop(p, "advanced_mode")
        if p.advanced_mode:
            column = layout.column()
            row = column.row(align=True)
            row.label(text="Browse:")
            row.prop(p, "browse_source", expand=True)
            column.prop(p, "bundle_path", text="Bundle")
            column.operator(IMPORT_SCENE_OT_bruteforce_bundle.bl_idname, icon="IMPORT",
                            text="Import Bundle (.tgz)...")
            column.prop(p, "names_path", text="Names")
            column.operator(EXPORT_SCENE_OT_bruteforce_names.bl_idname, icon="SORTALPHA",
                            text="Save Names File...")
            help_box = column.box()
            help_box.scale_y = 0.7
            for line in ("Loose .tgz: common.tgz must be beside it.",
                         "Normal maps need default.xbe (read from",
                         "the disc, or beside the data folder).",
                         "Rename models, then Save Names File;",
                         "later imports use the Names file."):
                help_box.label(text=line)

    @staticmethod
    def _draw_status(layout):
        if STATE.progress is not None:
            done, total, bundle = STATE.progress
            text = f"Indexing {Path(bundle).stem}... {done}/{total}" if total \
                else "Indexing..."
            if hasattr(layout, "progress") and total:
                layout.progress(factor=done / total, type="BAR", text=text)
            else:
                layout.label(text=text, icon="TIME")
        elif STATE.error:
            layout.label(text=f"Cannot index: {STATE.error}"[:80], icon="ERROR")
        elif STATE.catalog is None:
            layout.label(text="Choose your disc image above.", icon="INFO")
        else:
            bundles = STATE.catalog.get("bundles", [])
            count = sum(len(entry.get("assets", [])) for entry in bundles)
            failed = sum(1 for entry in bundles if entry.get("error"))
            text = f"{count} assets in {len(bundles)} bundle(s)"
            layout.label(text=text + (f", {failed} unreadable" if failed else ""))


def _menu_import(self, context):
    self.layout.operator(IMPORT_SCENE_OT_bruteforce_iso.bl_idname,
                         text="Brute Force Disc Image (.iso)")
    p = prefs(context)
    if p is not None and p.advanced_mode:
        self.layout.operator(IMPORT_SCENE_OT_bruteforce_bundle.bl_idname,
                             text="Brute Force Bundle (.tgz)")


def _menu_export(self, context):
    p = prefs(context)
    if p is not None and p.advanced_mode:
        self.layout.operator(EXPORT_SCENE_OT_bruteforce_names.bl_idname,
                             text="Brute Force Names File (.json)")


# -- registration -----------------------------------------------------------------

@bpy.app.handlers.persistent
def _on_load_post(*_args):
    # A loaded file brings its own window manager: refill the browser.
    populate_browser()


def _startup():
    restore_settings()
    browse_source_changed()
    return None


_CLASSES = (
    BruteForcePreferences,
    BruteForceCatalogItem,
    BruteForceBrowser,
    BRUTEFORCE_UL_assets,
    IMPORT_SCENE_OT_bruteforce_bundle,
    IMPORT_SCENE_OT_bruteforce_iso,
    IMPORT_SCENE_OT_bruteforce_asset,
    BRUTEFORCE_OT_rebuild_index,
    BRUTEFORCE_OT_clear_index,
    EXPORT_SCENE_OT_bruteforce_names,
    VIEW3D_PT_bruteforce_importer,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.bruteforce_browser = PointerProperty(type=BruteForceBrowser)
    bpy.types.TOPBAR_MT_file_import.append(_menu_import)
    bpy.types.TOPBAR_MT_file_export.append(_menu_export)
    bpy.app.handlers.load_post.append(_on_load_post)
    # Preferences are not reachable while registering: restore just after.
    bpy.app.timers.register(_startup, first_interval=0.1, persistent=True)


def unregister():
    if STATE.cancel is not None:
        STATE.cancel.set()
    if bpy.app.timers.is_registered(_poll_index):
        bpy.app.timers.unregister(_poll_index)
    if bpy.app.timers.is_registered(_startup):
        bpy.app.timers.unregister(_startup)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    bpy.types.TOPBAR_MT_file_export.remove(_menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_import)
    del bpy.types.WindowManager.bruteforce_browser
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    clear_cache()
    STATE.__init__()
