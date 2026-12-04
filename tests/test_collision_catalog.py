"""Collision shapes, LOD lists and catalog rows, on synthetic data."""

import struct
import tempfile
import unittest

import numpy as np

from bruteforce_blender.bfassets import FormatError
from bruteforce_blender.bfassets import archetypes as arch
from bruteforce_blender.bfassets import catalog as cat
from bruteforce_blender.bfassets import collision as col
from bruteforce_blender.bfassets import level as lvl
from bruteforce_blender.bfassets.assets import AssetLibrary
from bruteforce_blender.bfassets.bxml import Element, StringId
from bruteforce_blender.bfassets.names import name_hash


def sid(text):
    return StringId(name_hash(text))


def polytope(kind, triangles, vertex_offset, tree_offset=0):
    out = struct.pack("<4I", vertex_offset, tree_offset, 0x0400 | kind, len(triangles))
    for i, (a, b, c) in enumerate(triangles):
        # Edge links live in the high 16 bits; they must be ignored.
        out += struct.pack("<4I", 0x23000000 | i, 0x7FFC0000 | a, 0x00050000 | b, c)
    return out


def shape_bytes(polytopes, vertices, tail=b"\0" * 32):
    """A shape: header, polytopes sharing one pool, the pool, a tree."""
    records = b""
    sizes = [16 + 16 * len(tris) for _, tris in polytopes]
    pool = 48 + sum(sizes)
    position = 48
    for (kind, tris), size in zip(polytopes, sizes):
        records += polytope(kind, tris, pool - position, 64 if kind == col.SOUP else 0)
        position += size
    body = records + b"".join(struct.pack("<4f", *v, 0.0) for v in vertices) + tail
    header = struct.pack("<8f", *([0.0] * 8)) + struct.pack("<4I", 16 + len(body), 0, 0, 0)
    return header + body


TETRA = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]


class CollisionTests(unittest.TestCase):
    def test_single_hull(self):
        data = b"\xaa" * 32 + shape_bytes(
            [(col.HULL, [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)])], TETRA)
        shape = col.decode_shape(data, 32)
        self.assertEqual(shape.faces.tolist()[0], [0, 1, 2])
        self.assertEqual(shape.vertices.shape, (4, 3))
        self.assertEqual(shape.vertices[3].tolist(), [0, 0, 1])
        self.assertEqual((shape.hulls, shape.soups), (1, 0))

    def test_polytopes_share_one_pool(self):
        data = shape_bytes([(col.HULL, [(0, 1, 2)]), (col.SOUP, [(1, 2, 3), (0, 2, 3)])],
                           TETRA)
        shape = col.decode_shape(data, 0)
        self.assertEqual(len(shape.faces), 3)
        self.assertEqual((shape.hulls, shape.soups), (1, 1))

    def test_rejects_unknown_records_and_ranges(self):
        data = bytearray(shape_bytes([(col.HULL, [(0, 1, 2)])], TETRA))
        data[56] = 9  # polytope kind
        with self.assertRaises(FormatError):
            col.decode_shape(bytes(data), 0)
        with self.assertRaises(FormatError):
            col.decode_shape(b"\0" * 20, 0)
        short = shape_bytes([(col.HULL, [(0, 1, 7)])], TETRA, tail=b"")
        with self.assertRaises(FormatError):
            col.decode_shape(short, 0)


class ArchetypeTests(unittest.TestCase):
    def test_lods_and_collision_names(self):
        archetype = Element(name_hash("archetype"), attributes=[(name_hash("name"), sid("a"))],
                            children=[
            Element(name_hash("meshes"), children=[
                Element(name_hash("mesh"), attributes=[(name_hash("mesh-name"), sid("a-lod0"))]),
                Element(name_hash("mesh"), attributes=[(name_hash("mesh-name"), sid("a-lod1"))]),
            ]),
            Element(col.H_COLLISION_ENTRY, attributes=[(col.H_COLLISION_NAME, sid("a-col"))]),
        ])
        library = AssetLibrary()
        library.archetypes[name_hash("a")] = archetype
        model = arch.build_model(library, name_hash("a"))
        self.assertEqual(model.parts[0].lods, [name_hash("a-lod0"), name_hash("a-lod1")])
        self.assertEqual(model.parts[0].mesh, name_hash("a-lod0"))
        self.assertEqual(model.parts[0].collision, name_hash("a-col"))
        self.assertEqual(arch.collision_shape(archetype, compound=True), 0)

    def test_level_collision_placements(self):
        transform = Element(name_hash("transform"),
                            value=[1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0, 5.0, 6.0, 7.0])
        root = Element(name_hash("level"), children=[
            Element(name_hash("blocks"), attributes=[(col.H_COLLISION_NAME, sid("b"))]),
            Element(0x12020DBB, children=[
                Element(name_hash("blocker"), attributes=[(col.H_COLLISION_NAME, sid("w"))],
                        children=[transform])]),
        ])
        placed = lvl.collision_placements(type("Doc", (), {"root": root})())
        self.assertEqual([(p.kind, p.shape) for p in placed],
                         [("terrain", name_hash("b")), ("blocker", name_hash("w"))])
        self.assertTrue(np.allclose(placed[1].matrix[:3, 3], [5, 6, 7]))


class CatalogTests(unittest.TestCase):
    def test_rows_and_cache(self):
        library = AssetLibrary()
        library.archetypes[name_hash("rock")] = Element(name_hash("archetype"), children=[
            Element(name_hash("meshes"), children=[
                Element(name_hash("mesh"), attributes=[(name_hash("mesh-name"), sid("m"))])])])
        library.own_archetypes.append(name_hash("rock"))
        library.objecttypes[name_hash("rock_type")] = {
            "archetype": name_hash("rock"), "motion": None, "display": 0, "class": "prop"}
        library.levels.append(("x/levels-x.xmb", None))
        rows = cat.bundle_assets(library)
        self.assertEqual(rows[0]["category"], "PROP")
        self.assertEqual(rows[0]["hash"], name_hash("rock"))
        self.assertFalse(rows[0]["animated"])
        self.assertEqual(rows[1], {"kind": "map", "member": "x/levels-x.xmb",
                                   "category": "MAP", "display": "x"})

        with tempfile.TemporaryDirectory() as folder:
            source = f"{folder}/game.iso"
            with open(source, "wb") as handle:
                handle.write(b"x")
            catalog = {"version": cat.CATALOG_VERSION, "kind": "disc",
                       "source": cat.source_key(source), "bundles": []}
            cat.save_catalog(f"{folder}/cache", source, catalog)
            self.assertEqual(cat.load_cached(f"{folder}/cache", source), catalog)
            with open(source, "ab") as handle:  # the file changed: stale
                handle.write(b"y")
            self.assertIsNone(cat.load_cached(f"{folder}/cache", source))

    def test_derived_library_keeps_the_base(self):
        base = AssetLibrary(index_only=True)
        base.archetypes[1] = "common"
        base.own_archetypes.append(1)
        copy = base.derived()
        copy.archetypes[2] = "bundle"
        self.assertEqual(set(base.archetypes), {1})
        self.assertEqual(copy.own_archetypes, [])
        self.assertTrue(copy.index_only)


if __name__ == "__main__":
    unittest.main()
