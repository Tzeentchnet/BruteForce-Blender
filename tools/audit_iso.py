"""Audit the importer's format layer against a Brute Force Xbox disc image.

Runs without Blender. For the disc image it:

* indexes the XDVDFS tree and checks every extent;
* optionally cross-checks paths, sizes and data/*.tgz SHA-256 hashes against
  an extracted copy of the disc (``--reference``);
* decodes every BXSD schema and every non-empty BXML descriptor of every
  data/*.tgz bundle, streamed from the image (the recomp's M0 gate);
* reports, per bundle, what the importer would create (materials, proxies by
  family), material texture-slot resolution, texture-range checks, and
  level-transform shape statistics.

Outputs ``iso_audit.json`` and ``iso_audit.md`` in ``--out``. Reports hold
counts, names-as-hashes and statistics only, never game data payloads.

    python -I tools/audit_iso.py ISO --out E:/tests/bruteforce \
        [--reference F:/GitHub/BruteForce/game/disc] [--names name-candidates.json]
"""

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bruteforce_blender.bfassets import FormatError  # noqa: E402
from bruteforce_blender.bfassets.bundle import iter_members  # noqa: E402
from bruteforce_blender.bfassets.names import name_hash  # noqa: E402
from bruteforce_blender.bfassets.sources import (  # noqa: E402
    ALL_CATEGORIES, IsoBundleSource, decode_source, iso_bundles,
    load_schema_set,
)
from bruteforce_blender.bfassets.xiso import XisoImage  # noqa: E402
from bruteforce_blender import descriptors as D  # noqa: E402

M0_SCHEMAS = 7
M0_DESCRIPTORS = 759
M0_TEXTURE_RANGES = 12647


def _sha256_stream(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


def audit_image(image, reference):
    files = image.files()
    result = {
        "image_bytes": image.image_size,
        "partition_base": image.base,
        "entries": len(image.entries()),
        "files": len(files),
        "file_bytes": sum(entry.size for entry in files),
        "top_level": [entry.path for entry in image.listdir("")],
    }
    if reference:
        reference = Path(reference)
        on_disk = {}
        for folder, _, names in os.walk(reference):
            for name in names:
                path = Path(folder) / name
                on_disk[path.relative_to(reference).as_posix().casefold()] = path
        in_image = {entry.path.casefold(): entry for entry in files}
        mismatched = sorted(
            key for key in in_image.keys() & on_disk.keys()
            if in_image[key].size != on_disk[key].stat().st_size
        )
        hashed = hash_mismatch = 0
        for key, entry in sorted(in_image.items()):
            if key.startswith("data/") and key.endswith(".tgz") \
                    and key.count("/") == 1 and key in on_disk:
                with image.open(entry.path) as stream:
                    iso_hash = _sha256_stream(stream)
                with open(on_disk[key], "rb") as handle:
                    disk_hash = _sha256_stream(handle)
                hashed += 1
                hash_mismatch += iso_hash != disk_hash
        result["reference"] = {
            "path": str(reference),
            "only_in_image": sorted(in_image.keys() - on_disk.keys()),
            "only_in_reference": sorted(on_disk.keys() - in_image.keys()),
            "size_mismatches": mismatched,
            "bundles_hashed": hashed,
            "bundle_hash_mismatches": hash_mismatch,
        }
    return result


def _transform_stats(matrices):
    """Shape of 12-float level transforms: is the leading 3x3 a rotation?"""
    if not matrices:
        return {"count": 0}
    rotations = orthonormal = reflections = 0
    for values in matrices:
        rows = [values[0:3], values[3:6], values[6:9]]
        error = max(
            abs(sum(a * b for a, b in zip(rows[i], rows[j])) - (i == j))
            for i in range(3) for j in range(3)
        )
        det = (rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
               - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
               + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0]))
        if error < 1e-3:
            orthonormal += 1
            rotations += abs(det - 1) < 1e-3
            reflections += abs(det + 1) < 1e-3
    translations = [values[9:12] for values in matrices]
    return {
        "count": len(matrices),
        "orthonormal_3x3": orthonormal,
        "proper_rotations_det_plus_1": rotations,
        "reflections_det_minus_1": reflections,
        "translation_min": [min(t[i] for t in translations) for i in range(3)],
        "translation_max": [max(t[i] for t in translations) for i in range(3)],
    }


def _legacy_proxy_counts(document, categories, names):
    """What the 0.1.0 importer selected, for before/after comparison."""
    legacy = {
        "MODELS": {"mesh", "archetype", "object-type"},
        "ANIMATIONS": {"motion-sequence", "channel"},
        "MAPS": {"level", "terrain", "object-instance", "group", "spawn-point",
                 "save-point", "path-object", "connection"},
    }
    return {family: len(D.elements_tagged(document, tags, names))
            for family, tags in legacy.items() if family in categories}


def audit_bundle(source, schemas, names):
    started = time.perf_counter()
    decoded = decode_source(source, requested=None, schemas=schemas)
    member_ext = Counter()
    empty_members = 0
    with XisoImage(source.iso_path) as image, image.open(source.member_path) as stream:
        for member_name, data in iter_members(stream, include_empty=True):
            member_ext[Path(member_name).suffix.lower() or "(none)"] += 1
            empty_members += not data

    supported = [(m, d, c) for m, d, c in decoded.documents if c & ALL_CATEGORIES]
    proxies, legacy = Counter(), Counter()
    materials = 0
    texture_names = set()
    slot_refs = Counter()
    unresolved_examples = []
    placed_tags = Counter()
    transforms = []
    named = Counter()
    for _, document, categories in supported:
        if "TEXTURES" in categories:
            for node in D.texture_entries(document, names):
                value = D.field(node, "name")
                if value is not None:
                    texture_names.add(D.value_label(value, names))
    for member_name, document, categories in supported:
        legacy.update(_legacy_proxy_counts(document, categories, names))
        if "MATERIALS" in categories and "WORLD_MATERIALS" not in categories:
            for material in D.material_elements(document, names):
                materials += 1
                refs = D.material_texture_refs(material, names)
                if not refs:
                    slot_refs["materials_without_texture_slots"] += 1
                for _, texture in refs:
                    if texture in texture_names:
                        slot_refs["resolved_in_bundle"] += 1
                    else:
                        slot_refs["unresolved_in_bundle"] += 1
                        if len(unresolved_examples) < 5:
                            unresolved_examples.append(texture)
                if D.preview_texture(refs, texture_names):
                    slot_refs["materials_with_previewable_slot"] += 1
        for family, selector in (("MODELS", D.model_elements),
                                 ("ANIMATIONS", D.animation_elements),
                                 ("MAPS", D.map_elements)):
            if family not in categories:
                continue
            for index, element in enumerate(selector(document, names), 1):
                proxies[family] += 1
                shown = D.display_name(element, names, "X", index)
                named["resolved" if not shown.startswith("X_") else "hash_or_ordinal"] += 1
                if family == "MAPS":
                    placed_tags[D.tag(element, names)] += 1
        if "MAPS" in categories:
            transform_hash = name_hash("transform")
            for node in D.walk(document.root):
                if node.name == transform_hash and isinstance(node.value, list) \
                        and len(node.value) == 12 \
                        and all(math.isfinite(v) for v in node.value):
                    transforms.append(node.value)

    checked, range_issues = D.validate_texture_ranges(
        [document for _, document, _ in supported], names
    )
    return {
        "bundle": source.name,
        "members_by_extension": dict(sorted(member_ext.items())),
        "empty_members": empty_members,
        "descriptors_decoded": len(decoded.documents),
        "descriptors_in_importer_families": len(supported),
        "descriptor_failures": decoded.skipped,
        "materials": materials,
        "texture_entries": len(texture_names),
        "material_texture_slots": dict(slot_refs),
        "unresolved_slot_examples": unresolved_examples,
        "proxies": dict(proxies),
        "legacy_0_1_0_proxies": dict(legacy),
        "proxy_names": dict(named),
        "map_proxy_tags": dict(placed_tags.most_common(12)),
        "texture_ranges_checked": checked,
        "texture_range_issues": range_issues,
        "transforms": _transform_stats(transforms),
        "seconds": round(time.perf_counter() - started, 2),
    }


def _sum(rows, key):
    total = Counter()
    for row in rows:
        value = row[key]
        if isinstance(value, dict):
            total.update({k: v for k, v in value.items() if isinstance(v, int)})
        else:
            total["value"] += value
    return dict(total) if any(k != "value" for k in total) else total["value"]


def write_markdown(report, path):
    image, totals = report["image"], report["totals"]
    lines = [
        "# Brute Force ISO audit",
        "",
        f"- Image: `{report['iso']}` ({image['image_bytes']:,} bytes, "
        f"partition base {image['partition_base']:#x})",
        f"- XDVDFS: {image['entries']} entries, {image['files']} files, "
        f"{len(report['bundles'])} `data/*.tgz` bundles",
    ]
    ref = image.get("reference")
    if ref:
        lines.append(
            f"- Reference `{ref['path']}`: {len(ref['only_in_image'])} only in image, "
            f"{len(ref['only_in_reference'])} only in reference, "
            f"{len(ref['size_mismatches'])} size mismatches, "
            f"{ref['bundles_hashed']} bundles SHA-256 compared, "
            f"{ref['bundle_hash_mismatches']} mismatches"
        )
    lines += [
        "",
        "## M0 gate (schemas and descriptors decoded from the image)",
        "",
        "| Check | Expected | Actual | Result |",
        "| --- | ---: | ---: | --- |",
    ]
    for name, expected, actual in (
        ("BXSD schemas", M0_SCHEMAS, report["schemas"]),
        ("Non-empty BXML descriptors", M0_DESCRIPTORS, totals["descriptors_decoded"]),
        ("Descriptor failures", 0, totals["descriptor_failures"]),
        ("Texture ranges in bounds and 128-aligned", M0_TEXTURE_RANGES,
         totals["texture_ranges_checked"] - totals["texture_range_issue_count"]),
    ):
        lines.append(f"| {name} | {expected:,} | {actual:,} | "
                     f"{'PASS' if expected == actual else 'FAIL'} |")
    slots = totals["material_texture_slots"]
    lines += [
        "",
        "## What the importer creates",
        "",
        f"- Materials: {totals['materials']:,}; texture slots resolved in their own "
        f"bundle: {slots.get('resolved_in_bundle', 0):,}, unresolved: "
        f"{slots.get('unresolved_in_bundle', 0):,}; materials with a previewable "
        f"slot: {slots.get('materials_with_previewable_slot', 0):,}",
        f"- Proxies (0.2.0): {totals['proxies']}",
        f"- Proxies (0.1.0 selectors, for comparison): {totals['legacy_0_1_0_proxies']}",
        f"- Proxy names resolved: {totals['proxy_names']}",
        "",
        "## Level transform shape (evidence only; not applied by the importer)",
        "",
        f"```\n{json.dumps(report['transforms'], indent=1)}\n```",
        "",
        "## Per bundle",
        "",
        "| Bundle | Descriptors | Materials | Models | Animations | Maps "
        "| 0.1.0 anim | 0.1.0 maps | Tex ranges | Issues | s |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report["bundles"]:
        p, lp = row["proxies"], row["legacy_0_1_0_proxies"]
        issues = len(row["descriptor_failures"]) + len(row["texture_range_issues"])
        lines.append(
            f"| {row['bundle']} | {row['descriptors_decoded']} | {row['materials']} "
            f"| {p.get('MODELS', 0)} | {p.get('ANIMATIONS', 0)} | {p.get('MAPS', 0)} "
            f"| {lp.get('ANIMATIONS', 0)} | {lp.get('MAPS', 0)} "
            f"| {row['texture_ranges_checked']} | {issues} | {row['seconds']} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("iso", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference", type=Path,
                        help="extracted copy of the disc to cross-check against")
    parser.add_argument("--names", type=Path, help="name-candidates.json")
    parser.add_argument("--bundles", nargs="*", help="limit to these bundles")
    args = parser.parse_args(argv)

    started = time.perf_counter()
    args.out.mkdir(parents=True, exist_ok=True)
    names = D.load_names_file(args.names) if args.names else D.curated_names()
    with XisoImage(args.iso) as image:
        image_report = audit_image(image, args.reference)
    bundles = iso_bundles(args.iso)
    if args.bundles:
        wanted = {name.lower().removesuffix(".tgz") for name in args.bundles}
        bundles = [b for b in bundles if b.lower().removesuffix(".tgz") in wanted]
    schemas, schema_count = load_schema_set(IsoBundleSource(args.iso, "common.tgz"))

    rows = []
    for bundle in bundles:
        try:
            row = audit_bundle(IsoBundleSource(args.iso, bundle), schemas, names)
        except (OSError, FormatError) as error:
            row = {"bundle": bundle, "error": str(error)}
        rows.append(row)
        print(f"{bundle:18} {row.get('descriptors_decoded', 'ERR')!s:>4} descriptors "
              f"{row.get('proxies', row.get('error'))}", flush=True)

    good = [row for row in rows if "error" not in row]
    all_transforms = Counter()
    for row in good:
        all_transforms.update({k: v for k, v in row["transforms"].items()
                               if isinstance(v, int)})
    totals = {
        key: _sum(good, key) for key in (
            "descriptors_decoded", "descriptors_in_importer_families", "materials",
            "material_texture_slots", "proxies", "legacy_0_1_0_proxies",
            "proxy_names", "texture_ranges_checked", "empty_members",
        )
    }
    totals["descriptor_failures"] = sum(len(r["descriptor_failures"]) for r in good)
    totals["texture_range_issue_count"] = sum(len(r["texture_range_issues"]) for r in good)
    totals["bundle_errors"] = len(rows) - len(good)
    report = {
        "iso": str(args.iso),
        "names_file": str(args.names) if args.names else None,
        "names_known": len(names),
        "image": image_report,
        "schemas": schema_count,
        "totals": totals,
        "transforms": dict(all_transforms),
        "bundles": rows,
        "seconds": round(time.perf_counter() - started, 1),
    }
    (args.out / "iso_audit.json").write_text(json.dumps(report, indent=1),
                                             encoding="utf-8")
    write_markdown(report, args.out / "iso_audit.md")
    full_run = not args.bundles
    gate = (totals["bundle_errors"] == 0 and totals["descriptor_failures"] == 0
            and totals["texture_range_issue_count"] == 0 and schema_count == M0_SCHEMAS
            and (not full_run or (totals["descriptors_decoded"] == M0_DESCRIPTORS
                                  and totals["texture_ranges_checked"] == M0_TEXTURE_RANGES)))
    if ref := image_report.get("reference"):
        gate = gate and not (ref["only_in_image"] or ref["only_in_reference"]
                             or ref["size_mismatches"] or ref["bundle_hash_mismatches"])
    print(f"{'PASS' if gate else 'FAIL'}: report in {args.out} ({report['seconds']} s)")
    return 0 if gate else 1


if __name__ == "__main__":
    sys.exit(main())
