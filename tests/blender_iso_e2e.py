"""End-to-end Blender test of disc-image imports against real game data.

Run inside Blender (background). Arguments follow ``--``::

    blender --background --factory-startup --python tests/blender_iso_e2e.py -- \
        --iso GAME.iso --out E:/tests/bruteforce [--addon-dir DIR] \
        [--names name-candidates.json] [--bundles tutorial m01_a ...] [--no-save]

For each bundle it runs ``import_scene.bruteforce_iso`` in a fresh scene and
checks what it built against the operator's own counts: textured meshes,
armatures with actions, the terrain and one collection instance per placed
object. It saves ``blend/<bundle>.blend`` and re-opens it. It also checks the
operator's bundle list, its error paths, a loose ``.tgz`` import, the asset
catalog (browser) imports, and LOD/collision import. Writes
``blender_e2e.json``; exits non-zero on any failure.
"""

import argparse
import json
from pathlib import Path
import sys
import time
import traceback

import bpy


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--addon-dir", type=Path,
                        default=Path(__file__).resolve().parents[1])
    parser.add_argument("--names", type=Path)
    parser.add_argument("--bundles", nargs="*",
                        default=["tutorial", "m01_a", "e06", "mp1", "mp_common",
                                 "common"])
    parser.add_argument("--no-save", action="store_true")
    return parser.parse_args(argv)


ARGS = parse_args()
sys.path.insert(0, str(ARGS.addon_dir))
import bruteforce_blender  # noqa: E402
from bruteforce_blender.bfassets.xiso import XisoImage  # noqa: E402
from bruteforce_blender.bfassets import catalog as cat  # noqa: E402
from bruteforce_blender import brute_import  # noqa: E402


class Check:
    def __init__(self):
        self.failures = []

    def __call__(self, condition, message):
        if not condition:
            self.failures.append(message)
            print(f"  FAIL {message}", flush=True)
        return condition


def ensure_registered():
    if not hasattr(bpy.types, "IMPORT_SCENE_OT_bruteforce_iso"):
        bruteforce_blender.register()


def fresh_scene():
    bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True)
    ensure_registered()


def scene_counts(stem):
    root = bpy.data.collections.get(f"Brute Force - {stem}")
    objects = root.all_objects if root else []
    meshes = [o for o in objects if o.type == "MESH"]
    return {
        "collection": root is not None,
        "recorded": dict(root["bruteforce_counts"]) if root else {},
        "mesh_objects": len(meshes),
        "textured_meshes": sum(
            any(n.type == "TEX_IMAGE" and n.image
                for m in o.data.materials if m and m.node_tree
                for n in m.node_tree.nodes) for o in meshes),
        "armatures": sum(o.type == "ARMATURE" for o in objects),
        "animated_armatures": sum(o.type == "ARMATURE" and o.animation_data is not None
                                  and o.animation_data.action is not None
                                  for o in objects),
        "instances": sum(o.instance_type == "COLLECTION" for o in objects),
        "terrain_layers": sum(o.get("bruteforce_kind") == "terrain" for o in objects),
        "packed_images": sum(i.packed_file is not None for i in bpy.data.images),
        "actions": len(bpy.data.actions),
        "proxy_empties": sum(o.type == "EMPTY" and "bruteforce_descriptor" in o
                             for o in objects),
        "descriptor_texts": sum(t.name.startswith("BF ") and "warnings" not in t.name
                                for t in bpy.data.texts),
    }


def test_bundle(bundle, check):
    fresh_scene()
    started = time.perf_counter()
    status = bpy.ops.import_scene.bruteforce_iso(
        filepath=str(ARGS.iso), bundle_name=bundle, category="ALL",
        names_path=str(ARGS.names) if ARGS.names else "",
    )
    seconds = time.perf_counter() - started
    stem = Path(bundle).stem
    counts = scene_counts(stem)
    row = {"bundle": bundle, "status": sorted(status), "import_seconds": round(seconds, 2),
           **counts}
    check(status == {"FINISHED"}, f"{bundle}: operator returned {status}")
    if not check(counts["collection"], f"{bundle}: no root collection"):
        return row
    recorded = counts["recorded"]
    check(counts["proxy_empties"] == 0, f"{bundle}: descriptor proxies are back")
    check(counts["descriptor_texts"] == 0, f"{bundle}: descriptor text dumps are back")
    check(recorded.get("models", 0) > 0, f"{bundle}: no models")
    check(counts["textured_meshes"] > 0, f"{bundle}: no textured meshes")
    check(counts["packed_images"] == recorded.get("images"),
          f"{bundle}: {counts['packed_images']} packed images != {recorded.get('images')}")
    check(counts["armatures"] >= recorded.get("armatures", 0),
          f"{bundle}: armatures {counts['armatures']} < {recorded.get('armatures')}")
    check(counts["actions"] == recorded.get("actions"),
          f"{bundle}: actions {counts['actions']} != {recorded.get('actions')}")
    if recorded.get("actions"):
        check(counts["animated_armatures"] > 0, f"{bundle}: no armature plays an action")
    check(counts["instances"] == recorded.get("placements"),
          f"{bundle}: instances {counts['instances']} != {recorded.get('placements')}")
    check(counts["terrain_layers"] == recorded.get("terrain_layers"),
          f"{bundle}: terrain layers differ")
    warnings = bpy.data.texts.get(f"BF import warnings - {stem}")
    row["warnings"] = warnings.as_string().splitlines() if warnings else []

    if not ARGS.no_save:
        target = ARGS.out / "blend" / f"{stem}.blend"
        target.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        bpy.ops.wm.save_as_mainfile(filepath=str(target), compress=True)
        row["save_seconds"] = round(time.perf_counter() - started, 2)
        row["blend_bytes"] = target.stat().st_size
        row["blend"] = str(target)
        bpy.ops.wm.open_mainfile(filepath=str(target))
        ensure_registered()
        reopened = scene_counts(stem)
        check(reopened == counts, f"{bundle}: reopened file differs: {reopened}")
    print(f"  {bundle}: {seconds:.1f}s {recorded}", flush=True)
    return row


def test_bundle_list(check):
    from bruteforce_blender import _iso_bundle_items

    class Fake:
        filepath = str(ARGS.iso)
    items = _iso_bundle_items(Fake(), bpy.context)
    names = [item[0] for item in items]
    check("tutorial.tgz" in names and "common.tgz" in names,
          f"bundle list misses expected bundles: {names[:5]}")
    Fake.filepath = str(ARGS.out / "missing.iso")
    check([item[0] for item in _iso_bundle_items(Fake(), bpy.context)] == ["NONE"],
          "bundle list for a missing file is not the placeholder")
    return len(names)


def test_error_paths(check):
    fresh_scene()
    results = {}
    for label, kwargs in (
        ("missing bundle", {"filepath": str(ARGS.iso), "bundle_name": "zz_none"}),
        ("not a disc image", {"filepath": str(ARGS.names or __file__),
                              "bundle_name": "tutorial"}),
        ("no bundle chosen", {"filepath": str(ARGS.out / "missing.iso")}),
    ):
        try:
            status = bpy.ops.import_scene.bruteforce_iso(**kwargs)
            results[label] = sorted(status)
            check(status == {"CANCELLED"}, f"{label}: returned {status}")
        except RuntimeError as error:  # bpy.ops raises for reported errors
            results[label] = f"reported: {str(error).strip().splitlines()[-1]}"
    check(not bpy.data.collections, "an error path left a collection behind")
    return results


def test_loose_bundle(check):
    """A loose tutorial.tgz with common.tgz beside it (no default.xbe)."""
    fixture = ARGS.out / "loose_fixture"
    fixture.mkdir(parents=True, exist_ok=True)
    with XisoImage(ARGS.iso) as image:
        for name in ("tutorial.tgz", "common.tgz"):
            target = fixture / name
            if not target.is_file():
                target.write_bytes(image.read_bytes(f"data/{name}"))
    fresh_scene()
    status = bpy.ops.import_scene.bruteforce_bundle(
        filepath=str(fixture / "tutorial.tgz"), category="MODELS",
        names_path=str(ARGS.names) if ARGS.names else "",
    )
    counts = scene_counts("tutorial")
    check(status == {"FINISHED"}, f"loose tutorial.tgz import returned {status}")
    check(counts["textured_meshes"] > 0, "loose import has no textured meshes")
    check(counts["instances"] == 0, "MODELS-only import placed map objects")
    warnings = bpy.data.texts.get("BF import warnings - tutorial")
    check(warnings is not None and "default.xbe" in warnings.as_string(),
          "missing default.xbe is not reported")
    return counts


def test_names_roundtrip(check):
    """Rename imported things, save a names file, re-import with it."""
    names_file = ARGS.out / "names_roundtrip.json"
    names_file.unlink(missing_ok=True)
    fresh_scene()
    bpy.ops.import_scene.bruteforce_iso(filepath=str(ARGS.iso), bundle_name="tutorial",
                                        category="ALL")
    props = sorted((c for c in bpy.data.collections
                    if c.name.startswith("prop_") and "bruteforce_archetype" in c),
                   key=lambda c: c.name)
    placed = [o for o in bpy.data.objects if "bruteforce_model" in o
              and o.instance_collection in props]
    if not check(len(props) >= 2 and placed, "tutorial has no unnamed props to rename"):
        return {}
    top = next(o for o in props[0].objects if "bruteforce_archetype" in o)
    top.name = "Test rock"                       # rename the model's object
    instance = placed[-1]
    instance_model = instance["bruteforce_model"]
    instance.name = "Test pillar"                # rename one placed copy
    if instance_model == props[0]["bruteforce_archetype"]:
        instance_model = None                    # same model: object rename wins
    mat = next(m for m in bpy.data.materials if "bruteforce_material" in m)
    mat_hash = mat["bruteforce_material"]
    mat.name = "Test material"
    status = bpy.ops.export_scene.bruteforce_names(filepath=str(names_file))
    check(status == {"FINISHED"}, f"saving names returned {status}")
    saved = json.loads(names_file.read_text(encoding="utf-8"))
    check(saved.get(props[0]["bruteforce_archetype"]) == "Test rock",
          f"renamed model not saved: {saved}")
    check(saved.get(mat_hash) == "Test material", f"renamed material not saved: {saved}")

    fresh_scene()
    status = bpy.ops.import_scene.bruteforce_iso(
        filepath=str(ARGS.iso), bundle_name="tutorial", category="ALL",
        names_path=str(names_file))
    check(status == {"FINISHED"}, f"re-import with names returned {status}")
    rock = bpy.data.collections.get("Test rock")
    check(rock is not None and "Test rock" in bpy.data.objects,
          "re-import did not name the model 'Test rock'")
    check("Test material" in bpy.data.materials, "re-import did not name the material")
    if instance_model:
        pillars = [o for o in bpy.data.objects
                   if o.get("bruteforce_model") == instance_model]
        check(pillars and all(o.name.startswith("Test pillar") for o in pillars),
              "placed copies were not named after the renamed instance")
    return {"saved": len(saved)}


def _kinds():
    objects = bpy.data.objects
    return {
        "lod_objects": sum("bruteforce_lod" in o for o in objects),
        "lods_hidden": all(c.hide_viewport and c.hide_render for c in bpy.data.collections
                           if c.get("bruteforce_kind") == "LODs"),
        "collision_objects": sum(str(o.get("bruteforce_kind", "")).endswith("collision")
                                 for o in objects),
        "collision_rendered": sum(not o.hide_render for o in objects
                                  if str(o.get("bruteforce_kind", "")).endswith("collision")),
        "armatures": sum(o.type == "ARMATURE" for o in objects),
        "actions": len(bpy.data.actions),
    }


def test_options(check):
    """LODs and collision through the disc-image operator."""
    fresh_scene()
    status = bpy.ops.import_scene.bruteforce_iso(
        filepath=str(ARGS.iso), bundle_name="tutorial", category="ALL",
        import_lods=True, import_collision=True)
    check(status == {"FINISHED"}, f"tutorial with LODs/collision returned {status}")
    kinds = _kinds()
    recorded = dict(bpy.data.collections["Brute Force - tutorial"]["bruteforce_counts"])
    check(kinds["lod_objects"] == recorded.get("lod_meshes", -1) > 0,
          f"LOD objects {kinds['lod_objects']} != {recorded.get('lod_meshes')}")
    check(kinds["lods_hidden"], "a LODs collection is shown in viewports or renders")
    check(kinds["collision_objects"] > 0 and recorded.get("collision_shapes", 0) > 0,
          "no collision imported")
    check(kinds["collision_rendered"] == 0, "collision shapes would render")
    fresh_scene()
    bpy.ops.import_scene.bruteforce_iso(filepath=str(ARGS.iso), bundle_name="tutorial",
                                        category="MODELS")
    plain = _kinds()
    check(plain["lod_objects"] == 0 and plain["collision_objects"] == 0,
          "LODs or collision imported without being asked for")
    return {"with_options": kinds, "recorded": recorded, "default": plain}


def test_catalog(check):
    """Index the loose tutorial bundle, then import its rows from the bundle
    and from the disc image (the browser's import path)."""
    bundle = ARGS.out / "loose_fixture" / "tutorial.tgz"
    started = time.perf_counter()
    catalog = cat.build_catalog(bundle)
    seconds = round(time.perf_counter() - started, 2)
    rows = catalog["bundles"][0]["assets"]
    categories = {row["category"] for row in rows}
    check(catalog["kind"] == "bundle" and len(catalog["bundles"]) == 1,
          f"bundle catalog shape: {catalog['kind']}")
    check({"PROP", "MAP"} <= categories, f"tutorial catalog categories: {categories}")
    cache = ARGS.out / "catalog_cache"
    cat.save_catalog(cache, bundle, catalog)
    check(cat.load_cached(cache, bundle) == catalog, "saved catalog does not load back")
    out = {"seconds": seconds, "rows": len(rows), "categories": sorted(categories)}

    character = next((row for row in rows if row["category"] == "CHARACTER"
                      and row["animated"]), None)
    the_map = next(row for row in rows if row["kind"] == "map")
    prop = next(row for row in rows if row["category"] == "PROP")
    options = brute_import.ImportOptions(lods=True, collision=True)
    for label, path, row in (("prop from bundle", bundle, prop),
                             ("character from disc", ARGS.iso, character),
                             ("map from disc", ARGS.iso, the_map)):
        if not check(row is not None, f"tutorial catalog has no row for {label}"):
            continue
        fresh_scene()
        try:
            result = brute_import.import_catalog_asset(bpy.context, str(path), "tutorial.tgz",
                                                       row, options=options)
        except Exception:  # noqa: BLE001 - reported as a failure
            check(False, f"{label}: {traceback.format_exc()}")
            continue
        kinds = _kinds()
        out[label] = {"models": result["models"], "placements": result["placements"],
                      **kinds}
        check(result["models"] >= 1, f"{label}: no model imported")
        if row["kind"] == "map":
            check(result["placements"] > 0 and result["terrain_layers"] > 0,
                  f"{label}: map has no terrain or placements")
            check(any(o.get("bruteforce_kind") == "terrain collision"
                      for o in bpy.data.objects), f"{label}: no terrain collision")
        elif row["category"] == "CHARACTER":
            check(kinds["actions"] > 0 and kinds["armatures"] == 1,
                  f"{label}: character not animated: {kinds}")
        check(kinds["collision_objects"] > 0, f"{label}: no collision")
    return out


def main():
    ARGS.out.mkdir(parents=True, exist_ok=True)
    check = Check()
    report = {"blender": bpy.app.version_string, "addon_dir": str(ARGS.addon_dir),
              "addon_version": list(bruteforce_blender.bl_info["version"]),
              "iso": str(ARGS.iso), "bundles": []}
    ensure_registered()
    try:
        report["bundle_list_entries"] = test_bundle_list(check)
        report["error_paths"] = test_error_paths(check)
        for bundle in ARGS.bundles:
            try:
                report["bundles"].append(test_bundle(bundle, check))
            except Exception:  # keep testing the other bundles
                check(False, f"{bundle}: {traceback.format_exc()}")
        report["loose_bundle"] = test_loose_bundle(check)
        report["names_roundtrip"] = test_names_roundtrip(check)
        report["options"] = test_options(check)
        report["catalog"] = test_catalog(check)
    except Exception:
        check(False, traceback.format_exc())
    report["failures"] = check.failures
    report["passed"] = not check.failures
    (ARGS.out / "blender_e2e.json").write_text(json.dumps(report, indent=1),
                                               encoding="utf-8")
    print(f"{'PASS' if report['passed'] else 'FAIL'}: "
          f"{len(check.failures)} failure(s); report in {ARGS.out}", flush=True)
    sys.exit(0 if report["passed"] else 1)


main()
