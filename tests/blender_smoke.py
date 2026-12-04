"""Blender smoke test on synthetic data (no game files).

    blender --background --factory-startup --python tests/blender_smoke.py
"""

import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bruteforce_blender  # noqa: E402
from bruteforce_blender.bfassets import geometry as geo  # noqa: E402
from bruteforce_blender.bfassets import textures as tex  # noqa: E402
from bruteforce_blender.bfassets.assets import AssetLibrary, TextureEntry  # noqa: E402
from bruteforce_blender.bfassets.bxml import Element, StringId  # noqa: E402
from bruteforce_blender.bfassets.names import name_hash  # noqa: E402
from bruteforce_blender.brute_import import Importer, Result  # noqa: E402
from bruteforce_blender.descriptors import curated_names  # noqa: E402


def sid(text):
    return StringId(name_hash(text))


def main():
    bruteforce_blender.register()
    assert hasattr(bpy.ops.import_scene, "bruteforce_bundle")
    assert hasattr(bpy.ops.import_scene, "bruteforce_iso")

    # A 4x4 swizzled A8R8G8B8 texture: red top row, the rest blue.
    pixels = np.zeros((4, 4, 4), np.uint8)
    pixels[..., 3] = 255
    pixels[0, :, 2] = 255   # BGRA: red
    pixels[1:, :, 0] = 255  # blue
    order = tex.unswizzle_order(4, 4)
    stored = np.empty_like(pixels.reshape(16, 4))
    stored[order] = pixels.reshape(16, 4)
    library = AssetLibrary()
    library.textures[name_hash("smoke_tex")] = TextureEntry(
        name_hash("smoke_tex"), tex.A8R8G8B8, 4, 4, 0, 64, stored.tobytes())
    library.materials[name_hash("smoke_mat")] = Element(
        name_hash("material"),
        attributes=[(name_hash("name"), sid("smoke_mat")),
                    (name_hash("type"), StringId(0xE938EEA6))],
        children=[Element(name_hash("textures"), children=[
            Element(name_hash("texture"), attributes=[
                (name_hash("param-id"), sid("color")),
                (name_hash("texture-name"), sid("smoke_tex"))])])])

    names = curated_names()
    names[name_hash("smoke_mat")] = "smoke_mat"
    root = bpy.data.collections.new("smoke")
    bpy.context.scene.collection.children.link(root)
    importer = Importer(bpy.context, library, names, None, root, Result("smoke", "smoke"))

    material = importer.material(name_hash("smoke_mat"))
    assert material.name == "smoke_mat"
    image_nodes = [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"]
    assert len(image_nodes) == 1 and image_nodes[0].image.packed_file is not None
    image = image_nodes[0].image
    top_left = list(image.pixels[(3 * 4 + 0) * 4:(3 * 4 + 0) * 4 + 4])
    assert top_left[0] > 0.9 and top_left[2] < 0.1, top_left  # rows flipped: red on top

    # One triangle in game space (y up) -> Blender (z up), UVs flipped.
    data = geo.MeshData(
        name=0, positions=np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32),
        normals=np.array([[0, 0, -1]] * 3, np.float32),
        uvs=np.array([[0, 0], [1, 0], [0, 1]], np.float32),
        faces=np.array([[0, 1, 2]]), face_material=np.array([0], np.int32),
        materials=[name_hash("smoke_mat")])
    obj = importer.mesh_object("smoke_mesh", data, root)
    mesh = obj.data
    assert tuple(mesh.vertices[2].co) == (0.0, 0.0, 1.0)
    assert abs(mesh.uv_layers["UVMap"].data[0].uv[1] - 1.0) < 1e-6
    assert mesh.materials[0] == material

    bruteforce_blender.unregister()
    print("Blender smoke test passed")


if __name__ == "__main__":
    main()
