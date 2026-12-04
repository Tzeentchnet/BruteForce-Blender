"""Unit tests for the payload decoders, on synthetic data (no game files)."""

import struct
from types import SimpleNamespace
import unittest

import numpy as np

from bruteforce_blender.bfassets import animation as anim
from bruteforce_blender.bfassets import archetypes as arch
from bruteforce_blender.bfassets import geometry as geo
from bruteforce_blender.bfassets import xform
from bruteforce_blender.bfassets.assets import GAME_MATERIAL, AssetLibrary
from bruteforce_blender.bfassets.bxml import Element, StringId
from bruteforce_blender.bfassets.names import name_hash


def sid(text):
    return StringId(name_hash(text))


def pack_normal(x, y, z):
    return ((round(x * 1023) & 0x7FF) | ((round(y * 1023) & 0x7FF) << 11)
            | ((round(z * 511) & 0x3FF) << 22))


class IndexTests(unittest.TestCase):
    def test_strip_alternates_winding_and_drops_degenerates(self):
        tris = geo.triangles(np.array([0, 1, 2, 3, 3, 4, 5]), strip=True)
        self.assertEqual(tris.tolist(), [[0, 1, 2], [2, 1, 3], [3, 4, 5]])

    def test_list(self):
        tris = geo.triangles(np.array([0, 1, 2, 2, 1, 3, 9]), strip=False)
        self.assertEqual(tris.tolist(), [[0, 1, 2], [2, 1, 3]])

    def test_raw_u16_indices(self):
        ivd = struct.pack("<4H", 7, 1, 2, 3)
        self.assertEqual(geo.batch_indices(ivd, 2, 3).tolist(), [1, 2, 3])

    def test_push_buffer_indices(self):
        words = [(1 << 18) | 0x17FC, 5,                 # BEGIN
                 (2 << 18) | 0x1800,                     # two dwords, u16 pairs
                 0x00010000, 0x00030002,
                 (1 << 18) | 0x1808, 4,                  # one u32 index
                 (1 << 18) | 0x17FC, 0]                  # END
        ivd = struct.pack(f"<{len(words)}I", *words)
        packed = (len(ivd) << 16) | 5
        self.assertEqual(geo.batch_indices(ivd, 0, packed).tolist(), [0, 1, 2, 3, 4])


class VertexTests(unittest.TestCase):
    def test_normpacked3(self):
        packed = np.array([pack_normal(1, 0, 0), pack_normal(0, 0, -1)], np.uint32)
        np.testing.assert_allclose(geo.unpack_normals(packed),
                                   [[1, 0, 0], [0, 0, -1]], atol=1e-3)

    def test_terrain_positions(self):
        # width 8 -> m = 8 * 8 + 1 = 65; cell 2 m; |s1| / 16 = height.
        s0 = -(5 + 65 * 3)
        shorts = np.array([[s0, -320], [66, 16]], np.int16)
        np.testing.assert_allclose(geo.terrain_positions(shorts, 8, 2.0),
                                   [[-10, 20, -6], [2, 1, 2]])

    def test_decode_plain_list_batch(self):
        verts = b"".join(struct.pack("<3fI2f", x, y, 0.0, pack_normal(0, 1, 0), x, y)
                         for x, y in ((0, 0), (1, 0), (0, 1)))
        ivd = struct.pack("<3H", 0, 1, 2) + b"\0\0" + verts
        batch = Element(geo.H_BATCH, attributes=[
            (geo.H_PRIMITIVE, StringId(geo.PRIM_LIST)),
            (geo.H_NUM_INDICES, 3), (geo.H_INDEX_OFFSET, 0),
            (geo.H_VERTEX_TYPE, StringId(geo.VT_PLAIN)), (geo.H_NUM_VERTICES, 3),
            (geo.H_VERTEX_OFFSET, 8), (geo.H_SKIN_FLAG, -1), (geo.H_WEIGHT_COUNT, 0),
        ])
        data = geo.decode_batch(ivd, batch)
        self.assertEqual(data.faces.tolist(), [[0, 1, 2]])
        np.testing.assert_allclose(data.positions[1], [1, 0, 0])
        np.testing.assert_allclose(data.uvs[2], [0, 1])
        np.testing.assert_allclose(data.normals[0], [0, 1, 0], atol=1e-3)

    def test_skinned_bone_slots_and_weights(self):
        vertex = struct.pack("<3fI2f", 0, 0, 0, 0, 0, 0) + bytes([128, 127, 0, 0, 1, 6, 1, 1])
        ivd = struct.pack("<3H", 0, 0, 0) + b"\0\0" + vertex
        batch = Element(geo.H_BATCH, attributes=[
            (geo.H_PRIMITIVE, StringId(geo.PRIM_LIST)), (geo.H_NUM_INDICES, 3),
            (geo.H_INDEX_OFFSET, 0), (geo.H_VERTEX_TYPE, StringId(geo.VT_SKINNED)),
            (geo.H_VERTEX_OFFSET, 8), (geo.H_WEIGHT_COUNT, 2),
        ])
        data = geo.decode_batch(ivd, batch)
        self.assertEqual(data.bones[0, :2].tolist(), [0, 1])  # byte = 5 * slot + 1
        np.testing.assert_allclose(data.weights[0], [128 / 255, 127 / 255, 0, 0], atol=1e-6)

    def test_each_batch_uses_its_own_palette(self):
        # Slot 1 (byte 6) maps through palette 0 -> part 20, palette 1 -> part 40.
        vertex = struct.pack("<3fI2f", 0, 0, 0, 0, 0, 0) + bytes([255, 0, 0, 0, 6, 1, 1, 1])
        ivd = struct.pack("<3H", 0, 0, 0) + b"\0\0" + vertex

        def batch(index):
            return Element(geo.H_BATCH, attributes=[
                (geo.H_PRIMITIVE, StringId(geo.PRIM_LIST)), (geo.H_NUM_INDICES, 3),
                (geo.H_INDEX_OFFSET, 0), (geo.H_VERTEX_TYPE, StringId(geo.VT_SKINNED)),
                (geo.H_VERTEX_OFFSET, 8), (geo.H_WEIGHT_COUNT, 1),
                (geo.H_PALETTE_INDEX, index),
            ])

        def palette(parts):
            return Element(geo.H_PALETTE, children=[
                Element(geo.H_PALETTE_LIST, value=parts)])

        geoset = Element(geo.H_GEOSET, children=[batch(0), batch(1)])
        mesh = Element(name_hash("mesh"), children=[
            palette([10, 20]), palette([30, 40]),
            Element(geo.H_GEOSETS, children=[geoset])])
        data = geo.decode_mesh(mesh, ivd)
        self.assertEqual(data.bones[:, 0].tolist(), [20, 40])


class TransformTests(unittest.TestCase):
    def test_game_to_blender_is_y_up_to_z_up(self):
        np.testing.assert_allclose(xform.points_to_blender(np.array([[1, 2, 3]])),
                                   [[1, -3, 2]])
        m = xform.to_blender(xform.translation((1, 2, 3)))
        np.testing.assert_allclose(m[:3, 3], [1, -3, 2])

    def test_quaternion_round_trip(self):
        q = np.array([0.8, 0.2, -0.4, 0.4])
        q /= np.linalg.norm(q)
        np.testing.assert_allclose(xform.matrix_to_quat(xform.quat_to_matrix(q)), q,
                                   atol=1e-9)

    def test_row_transform(self):
        rows = [0, 0, -1, 0, 1, 0, 1, 0, 0, 5, 6, 7]  # 90 degrees about Y
        m = xform.row_transform(rows)
        np.testing.assert_allclose(m @ [1, 0, 0, 1], [5, 6, 6, 1], atol=1e-12)

    def test_inverse_bind_matrix(self):
        rotation = xform.quat_to_matrix([np.cos(0.3), 0, np.sin(0.3), 0])
        bind = np.eye(4)
        bind[:3, :3], bind[:3, 3] = rotation, (1, 2, 3)
        inverse = np.linalg.inv(bind)
        # Stored as the inverse's rotation rows, then its translation.
        stored = np.vstack([inverse[:3, :3], inverse[:3, 3]]).ravel()
        np.testing.assert_allclose(xform.inverse_bind_to_global(stored), bind, atol=1e-12)

    def test_bone_axes_point_bone_y_along_minus_x(self):
        np.testing.assert_allclose(xform.BONE_AXES[:3, :3] @ [0, 1, 0], [-1, 0, 0])


class AnimationTests(unittest.TestCase):
    def test_uniform_quaternion_channel(self):
        raw = struct.pack("<3h", 0, 0, 0) + struct.pack("<3h", 32767, 0, 0)
        attrs = {name_hash("data-type"): StringId(anim.DATA_QUAT),
                 name_hash("frame-type"): StringId(anim.FRAME_UNIFORM),
                 name_hash("num-frames"): 2, name_hash("offset"): 0,
                 anim.H_INTERVAL: 0.5}
        track = anim.decode_channel(attrs, raw)
        np.testing.assert_allclose(track.times, [0, 0.5])
        np.testing.assert_allclose(track.quats, [[1, 0, 0, 0], [0, 1, 0, 0]], atol=1e-9)

    def test_keyed_position_channel(self):
        raw = struct.pack("<4f", 0.25, 1, 2, 3) + struct.pack("<4f", 1.0, 4, 5, 6)
        attrs = {name_hash("data-type"): StringId(anim.DATA_POSITION),
                 name_hash("frame-type"): StringId(anim.FRAME_KEYED),
                 name_hash("num-frames"): 2, name_hash("offset"): 0}
        track = anim.decode_channel(attrs, raw)
        np.testing.assert_allclose(track.times, [0.25, 1.0])
        np.testing.assert_allclose(track.positions, [[1, 2, 3], [4, 5, 6]])

    def test_joint_child_point_is_an_offset_in_the_parent(self):
        quarter = (np.cos(np.pi / 4), 0, np.sin(np.pi / 4), 0)
        local = xform.joint_local((1.0, 0, 0), quarter, (0, 2.0, 0))
        np.testing.assert_allclose(local[:3, 3], [1, 2, 0], atol=1e-9)
        np.testing.assert_allclose(local[:3, :3], xform.quat_to_matrix(quarter), atol=1e-9)

    def test_rigid_part_rest_pose_with_zero_position_channel(self):
        rest = xform.joint_local((0, 0, 0), (1, 0, 0, 0), (0.5, 3.0, -1.0))
        track = anim.Track(np.array([0.0]), quats=np.array([[1.0, 0, 0, 0]]),
                           positions=np.zeros((1, 3)))
        _, quats, locations = anim.pose_keys(rest, (0.5, 3.0, -1.0), track)
        np.testing.assert_allclose(np.abs(quats[0]), [1, 0, 0, 0], atol=1e-9)
        np.testing.assert_allclose(locations[0], [0, 0, 0], atol=1e-9)

    def test_rest_pose_gives_identity_basis(self):
        rest = xform.joint_local((0.1, 0.2, 0.0), (np.cos(0.4), 0, 0, np.sin(0.4)), (0, 0, 0))
        track = anim.Track(np.array([0.0]), quats=xform.matrix_to_quat(rest[:3, :3])[None])
        _, quats, locations = anim.pose_keys(rest, np.zeros(3), track)
        np.testing.assert_allclose(np.abs(quats[0]), [1, 0, 0, 0], atol=1e-9)
        np.testing.assert_allclose(locations[0], [0, 0, 0], atol=1e-9)


class LibraryTests(unittest.TestCase):
    def test_game_material_pairs_with_the_next_render_material(self):
        def material(name, kind):
            return Element(name_hash("material"), attributes=[
                (name_hash("name"), sid(name)), (name_hash("type"), StringId(kind))])
        library = Element(name_hash("material-library"), children=[
            material("game_a", GAME_MATERIAL), material("render_a", 0xE938EEA6),
            material("game_b", GAME_MATERIAL), material("render_b", 0x0EB77796),
        ])
        lib = AssetLibrary()
        lib._add_document("x/materials-x.xmb", SimpleNamespace(root=Element(1, children=[library])),
                          {}, primary=True)
        self.assertEqual(lib.render_materials,
                         {name_hash("game_a"): name_hash("render_a"),
                          name_hash("game_b"): name_hash("render_b")})
        self.assertEqual(lib.own_materials, [name_hash("render_a"), name_hash("render_b")])

    def test_compound_archetype_joint_chain(self):
        def vec(name, values):
            return Element(name_hash(name), value=list(values))
        top = Element(name_hash("archetype"), attributes=[(name_hash("name"), sid("door"))],
                      children=[
            Element(arch.H_PARTS, children=[
                Element(name_hash("part"), attributes=[(arch.H_PART_NAME, sid("root")),
                                                        (arch.H_ARCHETYPE_NAME, sid("frame"))]),
                Element(name_hash("part"), attributes=[(arch.H_PART_NAME, sid("leaf")),
                                                        (arch.H_ARCHETYPE_NAME, sid("panel"))]),
            ]),
            Element(arch.H_JOINTS, children=[
                Element(arch.H_JOINT, attributes=[(arch.H_PARENT_PART, sid("root")),
                                                  (arch.H_CHILD_PART, sid("leaf"))],
                        children=[Element(arch.H_JOINT_DATA, children=[
                            vec("parent-point", (1, 2, 3)), vec("child-point", (0, 0, 0)),
                            vec("orientation", (1, 0, 0, 0))])]),
            ]),
        ])
        lib = AssetLibrary()
        lib.archetypes = {name_hash("door"): top,
                          name_hash("frame"): Element(name_hash("archetype")),
                          name_hash("panel"): Element(name_hash("archetype"))}
        model = arch.build_model(lib, name_hash("door"))
        self.assertTrue(model.is_compound)
        self.assertFalse(model.character)
        self.assertEqual([p.parent for p in model.parts], [-1, 0])
        np.testing.assert_allclose(model.parts[1].bind[:3, 3], [1, 2, 3])

    def test_objecttype_mesh_name_on_the_entry_itself(self):
        import bruteforce_blender.bfassets.assets as assets
        entry = Element(assets.H_OBJECTTYPE_ENTRY,
                        attributes=[(assets.H_MESH_NAME, sid("crate_model"))],
                        children=[Element(assets.H_BASE,
                                          attributes=[(name_hash("name"), sid("crate"))])])
        lib = AssetLibrary()
        lib.archetypes = {name_hash("crate_model"): Element(name_hash("archetype"))}
        lib._add_objecttypes(Element(1, children=[entry]))
        self.assertEqual(lib.archetype_for_type(name_hash("crate")), name_hash("crate_model"))

    def test_animated_texture_stands_for_its_first_frame(self):
        import bruteforce_blender.bfassets.assets as assets

        def group(**values):
            return Element(assets.H_GROUP, attributes=[(name_hash(k.replace("_", "-")), v)
                                                       for k, v in values.items()])

        def optimized(name, offset):
            return Element(assets.H_OPTIMIZED_TEXTURE, children=[group(
                name=sid(name), format=0, width=1, height=1, offset=offset, size=4)])

        def frame(number, index):
            return Element(assets.H_FRAME, children=[Element(assets.H_GROUP, attributes=[
                (assets.H_FRAME_INDEX, index), (assets.H_FRAME_NUMBER, number)])])

        animated = Element(assets.H_ANIMATED_TEXTURE, children=[
            group(name=sid("water")),
            Element(assets.H_FRAMES, children=[frame(1, 0), frame(0, 1)]),
            Element(assets.H_FRAME_TEXTURES, children=[
                Element(assets.H_FRAME_TEXTURE, children=[group(name=sid("water_a"))]),
                Element(assets.H_FRAME_TEXTURE, children=[group(name=sid("water_b"))])]),
        ])
        library = Element(assets.H_TEXTURE_LIBRARY,
                          attributes=[(assets.H_DATA_FILE, "x.tex")],
                          children=[optimized("water_a", 0), optimized("water_b", 4), animated])
        lib = AssetLibrary()
        lib._add_textures("x/textures-x.xmb", library, {"x/x.tex": bytes(8)})
        self.assertEqual(lib.textures[name_hash("water")].offset, 4)


if __name__ == "__main__":
    unittest.main()
