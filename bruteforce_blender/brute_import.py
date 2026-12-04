"""Build Blender data from decoded Brute Force resources.

Models become meshes (one per archetype; LOD0 unless lower LODs are asked
for, which go in a viewport-disabled "LODs" collection); compound archetypes and
characters become an Armature with one bone per part, their meshes skinned
to it; hardpoints become small Empties on their bone. Materials are Principled
BSDF node trees over images decoded from the ``.tex`` payloads (packed into
the .blend). Motions become Actions on the character's armature. A level
becomes its terrain (one object per splat layer) plus a collection instance
per placed object. Collision shapes (optional) become wireframe meshes in a
"collision" collection of their model or map.

Coordinates: game (x, y, z) -> Blender (x, -z, y); D3D UVs are flipped
(v' = 1 - v) and so are image rows.
"""

from dataclasses import dataclass, field
import math
import re
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from .bfassets import FormatError
from .bfassets import animation as anim
from .bfassets import archetypes as arch
from .bfassets import collision as col
from .bfassets import geometry as geo
from .bfassets import level as lvl
from .bfassets import textures as tex
from .bfassets.assets import hash_of, load_library
from .bfassets.geometry import attrs, child_named
from .bfassets.names import name_hash
from .bfassets.sources import (
    SCHEMA_BUNDLE, FileBundleSource, IsoBundleSource, load_schema_set,
)
from .bfassets.xform import BONE_AXES, GAME_TO_BLENDER, points_to_blender, to_blender
from .bfassets.xiso import XisoImage
from .descriptors import curated_names, load_names_file

CATEGORIES = ("MODELS", "MATERIALS", "ANIMATIONS", "MAPS")
FPS = 30

H_VALUE = name_hash("value")
H_PARAM = name_hash("param-id")
H_TEXTURE_NAME = name_hash("texture-name")
H_TEXTURE = name_hash("texture")
H_CONSTANT = name_hash("constant")
P_COLOR = name_hash("color")
P_NORMAL = name_hash("normalmap")
P_ALPHA = name_hash("alpha")
P_EMISSIVE = name_hash("emissive")
P_DETAIL = name_hash("detail")
# Liquid materials (swamp pools, BF_OceanMaterialBase) have no colour slot:
# they blend two scrolling layers.
P_LAYERS = (name_hash("texture-0"), name_hash("texture-1"))
P_KNOWN = {P_COLOR, P_NORMAL, P_ALPHA, P_EMISSIVE, P_DETAIL}

# Material types, named in default.xbe. The letters list the inputs:
# C colour, A alpha, S specular, E emissive, B bump (normal map), N normal.
MATERIAL_TYPES = {
    0xEB58AB52: "BF_GameMaterial",
    0x0EB77796: "BF_C_rtMaterial",
    0xE938EEA6: "BF_CS_rtMaterial",
    0xEAE6073B: "BF_CSB_rtMaterial",
    0x1DF292A1: "BF_CES_rtMaterial",
    0x0E7658E4: "BF_CESB_rtMaterial",
    0x02DCA948: "BF_CA_rtMaterial",
    0xF6E8F81B: "BF_CAN_rtMaterial",
    0x1C5F7AAB: "BF_CAS_rtMaterial",
    0xF539FE8C: "BF_AE_rtMaterial",
    0x0EC4EDF0: "BF_DetailTextureBlend",
    0x0F8904B9: "BF_OceanMaterialBase",
    0x0112DA6F: "BF_PowerupMaterial",
}


def _type_letters(type_name):
    parts = MATERIAL_TYPES.get(type_name, "").split("_")
    return parts[1] if len(parts) == 3 and parts[2] == "rtMaterial" else ""


_LINEAR = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value


def _matrix(m):
    return Matrix([list(map(float, row)) for row in m])


@dataclass
class ImportOptions:
    lods: bool = False        # also import the lower levels of detail
    collision: bool = False   # also import collision shapes


@dataclass
class Result:
    bundle: str
    source: str
    models: int = 0
    meshes: int = 0
    materials: int = 0
    images: int = 0
    armatures: int = 0
    actions: int = 0
    placements: int = 0
    unplaced: int = 0
    terrain_layers: int = 0
    lod_meshes: int = 0
    collision_shapes: int = 0
    warnings: list = field(default_factory=list)

    def as_dict(self):
        return dict(self.__dict__)


class Importer:
    def __init__(self, context, library, names, palette, root, result, options=None):
        self.options = options or ImportOptions()
        self.context = context
        self.lib = library
        self.names = names
        self.palette = palette
        self.root = root
        self.result = result
        self.images = {}       # (texture hash, role) -> image or None
        self.materials = {}    # (material hash, variant) -> material
        self.meshes = {}       # (mesh hash, part bind key) -> MeshData
        self.models = {}       # archetype hash -> (collection, Model, armature)
        self.action_sets = {}  # (archetype, set) -> [actions]
        self.shapes = {}       # collision shape hash -> col.Shape or None
        self.shape_meshes = {}  # collision shape hash -> untransformed Mesh

    # -- names ---------------------------------------------------------------

    def label(self, value, prefix="bf"):
        if not value:
            return prefix
        text = self.names.get(value)
        return text if text else f"{prefix}_{value:08x}"

    def model_label(self, archetype_name):
        return model_label(self.lib, self.names, archetype_name)

    def placement_label(self, placement):
        if placement.name and placement.name in self.names:
            return self.names[placement.name]
        display = self.lib.type_display_name(placement.type_name)
        if display:
            return display
        archetype_name = self.lib.archetype_for_type(placement.type_name)
        if archetype_name:
            return self.model_label(archetype_name)
        return self.label(placement.type_name, "object")

    def warn(self, text):
        if len(self.result.warnings) < 500:
            self.result.warnings.append(text)

    # -- images ------------------------------------------------------------

    def image(self, texture_name, role):
        key = (texture_name, role)
        if key in self.images:
            return self.images[key]
        image = None
        entry = self.lib.textures.get(texture_name)
        if entry is None:
            if texture_name:
                self.warn(f"texture {self.label(texture_name)} not found")
        elif entry.format == tex.P8 and self.palette is None:
            self.warn(f"{self.label(texture_name)}: normal map needs default.xbe")
        else:
            try:
                rgba = tex.decode(entry.format, entry.level0(), entry.width,
                                  entry.height, self.palette)
            except FormatError as error:
                self.warn(f"{self.label(texture_name)}: {error}")
                rgba = None
            if rgba is not None:
                if role == "normal":
                    rgba = rgba.copy()
                    rgba[..., 1] = 1.0 - rgba[..., 1]  # DirectX -> OpenGL green
                image = bpy.data.images.new(
                    self.label(texture_name, "tex") + ("_normal" if role == "normal" else ""),
                    entry.width, entry.height, alpha=True)
                image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).ravel())
                image.pack()
                if role in ("normal", "alpha"):
                    image.colorspace_settings.name = "Non-Color"
                image["bruteforce_format"] = tex.FORMAT_NAMES.get(entry.format,
                                                                  str(entry.format))
                image["bruteforce_has_alpha"] = bool(np.any(rgba[..., 3] < 0.99))
                self.result.images += 1
        self.images[key] = image
        return image

    # -- materials -----------------------------------------------------------

    def material(self, material_name, terrain_layer=None):
        key = (material_name, terrain_layer)
        if key in self.materials:
            return self.materials[key]
        render_name = self.lib.render_materials.get(material_name, material_name)
        element = self.lib.materials.get(render_name)
        name = self.label(render_name, "mat")
        if terrain_layer is not None:
            name = f"{name} (terrain layer {terrain_layer})"
        mat = bpy.data.materials.new(name)
        if hasattr(mat, "use_nodes"):
            mat.use_nodes = True
        mat["bruteforce_material"] = f"#{render_name:08x}"
        mat[IMPORT_NAME] = mat.name
        if render_name != material_name:
            mat["bruteforce_game_material"] = f"#{material_name:08x}"
        if element is None:
            self.warn(f"material {self.label(material_name)} not found")
        else:
            self._build_material(mat, element, terrain_layer)
        self.materials[key] = mat
        self.result.materials += 1
        return mat

    def _build_material(self, mat, element, terrain_layer):
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = nodes.get("Principled BSDF")
        if bsdf is None:
            return
        type_name = hash_of(attrs(element).get(name_hash("type")))
        mat["bruteforce_type"] = MATERIAL_TYPES.get(type_name, f"#{type_name:08x}")
        letters = _type_letters(type_name)
        textures, constants = {}, {}
        for node in _walk(element):
            if node.name == H_TEXTURE:
                a = attrs(node)
                param, name = hash_of(a.get(H_PARAM)), hash_of(a.get(H_TEXTURE_NAME))
                if param and name:
                    textures.setdefault(param, name)
            elif node.name == H_CONSTANT:
                param = hash_of(attrs(node).get(H_PARAM))
                values = [v for k, v in node.attributes if k == H_VALUE]
                if param:
                    constants[param] = values
        bsdf.inputs["Roughness"].default_value = 0.7
        color = constants.get(P_COLOR)
        x = bsdf.location.x
        row = [bsdf.location.y]

        def image_node(image, label):
            node = nodes.new("ShaderNodeTexImage")
            node.image = image
            node.label = label
            node.location = (x - 450, row[0])
            row[0] -= 300
            return node

        uses_alpha = False
        color_image = self.image(textures[P_COLOR], "color") if P_COLOR in textures else None
        if color_image is not None:
            node = image_node(color_image, "color")
            links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
            # The colour map's alpha is opacity for alpha types and a gloss
            # mask for specular ones.
            if "A" in letters and P_ALPHA not in textures:
                links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
                uses_alpha = True
            elif "S" in letters and color_image.get("bruteforce_has_alpha"):
                links.new(node.outputs["Alpha"], bsdf.inputs["Specular IOR Level"])
        elif textures and not (set(textures) & P_KNOWN):
            # Shown as a still: both layers mixed evenly (the game scrolls
            # them against each other). A shader with other slots (the e05
            # ocean) shows its largest 2-D texture.
            slots = [layer for layer in P_LAYERS if layer in textures]
            if not slots:
                sizes = {param: self.lib.textures.get(name) for param, name in textures.items()}
                sizes = {param: entry.width * entry.height for param, entry in sizes.items()
                         if entry is not None and entry.height > 1 and entry.width > 1}
                slots = [max(sizes, key=sizes.get)] if sizes else []
            layers = [self.image(textures[slot], "color") for slot in slots]
            layers = [image_node(image, f"texture-{i}") for i, image in enumerate(layers)
                      if image is not None]
            if len(layers) == 1:
                links.new(layers[0].outputs["Color"], bsdf.inputs["Base Color"])
            elif len(layers) == 2:
                mix = nodes.new("ShaderNodeMix")
                mix.data_type = "RGBA"
                mix.inputs["Factor"].default_value = 0.5
                mix.location = (x - 180, layers[0].location.y)
                links.new(layers[0].outputs["Color"], mix.inputs["A"])
                links.new(layers[1].outputs["Color"], mix.inputs["B"])
                links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
            if layers:
                bsdf.inputs["Roughness"].default_value = 0.2
        elif isinstance(color, list) and len(color) >= 3:
            bsdf.inputs["Base Color"].default_value = (*map(float, color[:3]), 1.0)
        alpha_image = self.image(textures[P_ALPHA], "alpha") if P_ALPHA in textures else None
        if alpha_image is not None:
            node = image_node(alpha_image, "alpha")
            links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
            uses_alpha = True
        normal_image = self.image(textures[P_NORMAL], "normal") if P_NORMAL in textures else None
        if normal_image is not None:
            node = image_node(normal_image, "normalmap")
            normal = nodes.new("ShaderNodeNormalMap")
            normal.uv_map = "UVMap"
            normal.location = (x - 180, node.location.y)
            links.new(node.outputs["Color"], normal.inputs["Color"])
            links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
        emissive_image = (self.image(textures[P_EMISSIVE], "color")
                          if P_EMISSIVE in textures else None)
        if emissive_image is not None:
            node = image_node(emissive_image, "emissive")
            links.new(node.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        if terrain_layer:
            attribute = nodes.new("ShaderNodeAttribute")
            attribute.attribute_name = "bf_blend"
            attribute.location = (x - 450, row[0])
            if uses_alpha:
                mix = nodes.new("ShaderNodeMath")
                mix.operation = "MULTIPLY"
                mix.location = (x - 180, row[0])
                source = bsdf.inputs["Alpha"].links[0].from_socket
                links.new(source, mix.inputs[0])
                links.new(attribute.outputs["Alpha"], mix.inputs[1])
                links.new(mix.outputs[0], bsdf.inputs["Alpha"])
            else:
                links.new(attribute.outputs["Alpha"], bsdf.inputs["Alpha"])
            uses_alpha = True
        if uses_alpha and hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"

    # -- meshes --------------------------------------------------------------

    def mesh_data(self, mesh_name, terrain=None):
        entry = self.lib.meshes.get(mesh_name)
        if entry is None:
            self.warn(f"mesh {self.label(mesh_name)} not found")
            return None
        data = geo.decode_mesh(*entry, terrain=terrain)
        if data.skipped:
            self.warn(f"mesh {self.label(mesh_name)}: {data.skipped} batch(es) skipped")
        return data

    def blender_mesh(self, name, data, transform=None, terrain_layer=None):
        positions = data.positions.astype(np.float64)
        normals = data.normals.astype(np.float64)
        if transform is not None:
            positions = positions @ transform[:3, :3].T + transform[:3, 3]
            normals = normals @ transform[:3, :3].T
        verts = points_to_blender(positions)
        normals = points_to_blender(normals)
        mesh = bpy.data.meshes.new(name)
        n, m = len(verts), len(data.faces)
        mesh.vertices.add(n)
        mesh.vertices.foreach_set("co", verts.astype(np.float32).ravel())
        mesh.loops.add(3 * m)
        mesh.loops.foreach_set("vertex_index", data.faces.astype(np.int32).ravel())
        mesh.polygons.add(m)
        mesh.polygons.foreach_set("loop_start", np.arange(0, 3 * m, 3, dtype=np.int32))
        mesh.polygons.foreach_set("material_index", data.face_material.astype(np.int32))
        corner = data.faces.ravel()

        def uv_layer(name, uv):
            layer = mesh.uv_layers.new(name=name)
            flipped = np.stack([uv[corner, 0], 1.0 - uv[corner, 1]], 1)
            layer.data.foreach_set("uv", flipped.astype(np.float32).ravel())

        uv_layer("UVMap", data.uvs)
        if data.uv2 is not None:
            uv_layer("UVMap2", data.uv2)
        if data.blend is not None:
            colors = mesh.color_attributes.new("bf_blend", "FLOAT_COLOR", "POINT")
            values = np.ones((n, 4), np.float32)
            values[:, 0:3] = data.blend[:, :1]
            values[:, 3] = data.blend[:, 1]
            colors.data.foreach_set("color", values.ravel())
        for material in data.materials:
            mesh.materials.append(self.material(material, terrain_layer))
        mesh.update(calc_edges=True)
        mesh.validate(clean_customdata=False)
        if len(mesh.vertices) == n:
            mesh.normals_split_custom_set_from_vertices(normals.astype(np.float32))
        self.result.meshes += 1
        return mesh

    def mesh_object(self, name, data, collection, transform=None):
        obj = bpy.data.objects.new(name, self.blender_mesh(name, data, transform))
        collection.objects.link(obj)
        return obj

    # -- models ------------------------------------------------------------

    def model(self, archetype_name, collection_parent, offset=(0.0, 0.0, 0.0)):
        """The archetype's collection (built once)."""
        if archetype_name in self.models:
            return self.models[archetype_name]
        model = arch.build_model(self.lib, archetype_name)
        for text in model.warnings:
            self.warn(f"{self.model_label(archetype_name)}: {text}")
        name = self.model_label(archetype_name)
        collection = bpy.data.collections.new(name)
        collection_parent.children.link(collection)
        collection["bruteforce_archetype"] = f"#{archetype_name:08x}"
        collection[IMPORT_NAME] = collection.name
        armature = None
        if model.is_compound:
            armature = self._armature(name, model, collection)
            top = armature
        else:
            data = self.mesh_data(model.parts[0].mesh) if model.parts[0].mesh else None
            if data is not None and len(data.faces):
                top = self.mesh_object(name, data, collection)
            else:
                top = bpy.data.objects.new(name, None)
                collection.objects.link(top)
            self._hardpoints(model, top, None, collection)
            if self.options.lods:
                for level, mesh_name in enumerate(model.parts[0].lods[1:], 1):
                    data = self.mesh_data(mesh_name)
                    if data is not None and len(data.faces):
                        lod = self.mesh_object(f"{name} LOD{level}", data,
                                               self._sub_collection(collection, "LODs"))
                        self._mark_lod(lod, level)
                        lod.parent = top
            if self.options.collision and model.parts[0].collision:
                obj = self.collision_object(f"{name} collision", model.parts[0].collision,
                                            self._sub_collection(collection, "collision"))
                if obj is not None:
                    obj.parent = top
        top["bruteforce_archetype"] = f"#{archetype_name:08x}"
        top[IMPORT_NAME] = top.name
        top.location = offset
        collection.instance_offset = offset
        self.models[archetype_name] = (collection, model, armature)
        self.result.models += 1
        return self.models[archetype_name]

    def _bone_names(self, model):
        names, seen = [], set()
        for part in model.parts:
            label = self.label(part.name, "part")
            while label in seen:
                label += "_"
            seen.add(label)
            names.append(label)
        return names

    def _armature(self, name, model, collection):
        data = bpy.data.armatures.new(name)
        obj = bpy.data.objects.new(name, data)
        collection.objects.link(obj)
        obj.show_in_front = False
        data.display_type = "STICK"
        bone_names = self._bone_names(model)
        heads = np.array([part.bind[:3, 3] for part in model.parts])
        lengths = []
        for i, part in enumerate(model.parts):
            kids = [j for j, other in enumerate(model.parts) if other.parent == i]
            distances = [np.linalg.norm(heads[j] - heads[i]) for j in kids]
            distances = [d for d in distances if d > 1e-3]
            lengths.append(float(np.mean(distances)) if distances else 0.0)
        fallback = [length for length in lengths if length > 0]
        fallback = float(np.median(fallback)) * 0.5 if fallback else 0.1
        lengths = [max(length or fallback, 0.02) for length in lengths]

        view_layer = self.context.view_layer
        previous = view_layer.objects.active
        view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        edit_bones = []
        for i, part in enumerate(model.parts):
            bone = data.edit_bones.new(bone_names[i])
            bone.head = (0.0, 0.0, 0.0)
            bone.tail = (0.0, lengths[i], 0.0)
            bone.matrix = _matrix(GAME_TO_BLENDER @ part.bind @ BONE_AXES)
            edit_bones.append(bone)
        for i, part in enumerate(model.parts):
            if part.parent >= 0:
                edit_bones[i].parent = edit_bones[part.parent]
        bpy.ops.object.mode_set(mode="OBJECT")
        view_layer.objects.active = previous
        self.result.armatures += 1
        obj["bruteforce_bone_lengths"] = lengths

        # Rigid part meshes, moved into the model's space by their bind.
        meshes = []
        levels = 1
        if self.options.lods:
            levels = max([len(part.lods) for part in model.parts] + [len(model.skinned_lods), 1])
        for level in range(levels):
            target = collection if level == 0 else self._sub_collection(collection, "LODs")
            suffix = f" LOD{level}" if level else ""
            for i, part in enumerate(model.parts):
                lods = part.lods or ([part.mesh] if part.mesh else [])
                if len(lods) <= level:
                    continue
                mesh = self.mesh_data(lods[level])
                if mesh is None or not len(mesh.faces):
                    continue
                child = self.mesh_object(f"{name}.{bone_names[i]}{suffix}", mesh, target,
                                         transform=part.bind)
                self._rigid_group(child, bone_names[i])
                meshes.append(child)
                if level:
                    self._mark_lod(child, level)
            skinned = model.skinned_lods or ([model.skinned_mesh] if model.skinned_mesh else [])
            if len(skinned) > level:
                mesh = self.mesh_data(skinned[level])
                if mesh is not None and len(mesh.faces):
                    child = self.mesh_object(f"{name}.skin{suffix}", mesh, target)
                    self._skin(child, mesh, bone_names)
                    meshes.append(child)
                    if level:
                        self._mark_lod(child, level)
        if self.options.collision:
            target = self._sub_collection(collection, "collision")
            shapes = [(model.collision, None, 0, "collision")]
            shapes += [(part.collision, part.bind, i, f"{bone_names[i]} collision")
                       for i, part in enumerate(model.parts)]
            for shape, transform, bone, label in shapes:
                child = self.collision_object(f"{name}.{label}", shape, target, transform) \
                    if shape else None
                if child is not None:
                    self._rigid_group(child, bone_names[bone])
                    meshes.append(child)
        for child in meshes:
            child.parent = obj
            modifier = child.modifiers.new("Armature", "ARMATURE")
            modifier.object = obj
        self._hardpoints(model, obj, (bone_names, lengths), collection)
        return obj

    @staticmethod
    def _rigid_group(obj, bone_name):
        group = obj.vertex_groups.new(name=bone_name)
        group.add(range(len(obj.data.vertices)), 1.0, "REPLACE")

    def _sub_collection(self, collection, kind):
        """The model's (or map's) "LODs"/"collision" child collection. LODs
        are disabled in viewports and renders, so collection instances only
        show LOD0; collision only stays out of renders."""
        name = f"{collection.name} {kind}"
        for child in collection.children:
            if child.get("bruteforce_kind") == kind:
                return child
        child = bpy.data.collections.new(name)
        child["bruteforce_kind"] = kind
        collection.children.link(child)
        child.hide_render = True
        if kind == "LODs":
            child.hide_viewport = True
        return child

    def _mark_lod(self, obj, level):
        obj["bruteforce_lod"] = level
        self.result.lod_meshes += 1

    # -- collision -----------------------------------------------------------

    def shape(self, shape_name):
        if shape_name in self.shapes:
            return self.shapes[shape_name]
        shape = None
        entry = self.lib.collisions.get(shape_name)
        if entry is None:
            self.warn(f"collision shape {self.label(shape_name)} not found")
        else:
            try:
                shape = col.decode_shape(entry[1], entry[0])
            except FormatError as error:
                self.warn(f"collision shape {self.label(shape_name)}: {error}")
        self.shapes[shape_name] = shape
        return shape

    def collision_mesh(self, shape_name, transform=None):
        """A mesh for a collision shape (shared when untransformed)."""
        if transform is None and shape_name in self.shape_meshes:
            return self.shape_meshes[shape_name]
        shape = self.shape(shape_name)
        if shape is None:
            return None
        positions = shape.vertices.astype(np.float64)
        if transform is not None:
            positions = positions @ transform[:3, :3].T + transform[:3, 3]
        mesh = bpy.data.meshes.new(f"collision_{shape_name:08x}")
        mesh.from_pydata(points_to_blender(positions).tolist(), [], shape.faces.tolist())
        mesh.update(calc_edges=True)
        mesh.validate()
        mesh["bruteforce_collision"] = f"#{shape_name:08x}"
        self.result.collision_shapes += 1
        if transform is None:
            self.shape_meshes[shape_name] = mesh
        return mesh

    def collision_object(self, name, shape_name, collection, transform=None):
        mesh = self.collision_mesh(shape_name, transform)
        if mesh is None:
            return None
        obj = bpy.data.objects.new(name, mesh)
        obj.display_type = "WIRE"
        obj.hide_render = True
        obj["bruteforce_kind"] = "collision"
        obj["bruteforce_collision"] = f"#{shape_name:08x}"
        collection.objects.link(obj)
        return obj

    def _skin(self, obj, data, bone_names):
        if data.bones is None:
            return
        groups = [obj.vertex_groups.new(name=name) for name in bone_names]
        bones, weights = data.bones, data.weights
        for column in range(bones.shape[1]):
            b = bones[:, column]
            w = weights[:, column]
            valid = (b >= 0) & (b < len(groups)) & (w > 0)
            if not valid.any():
                continue
            keys = np.stack([b[valid], np.round(w[valid] * 255)], 1)
            vertices = np.nonzero(valid)[0]
            order = np.lexsort((keys[:, 1], keys[:, 0]))
            keys, vertices = keys[order], vertices[order]
            splits = np.nonzero(np.any(np.diff(keys, axis=0) != 0, axis=1))[0] + 1
            for chunk_keys, chunk in zip(np.split(keys, splits), np.split(vertices, splits)):
                bone, weight = int(chunk_keys[0, 0]), float(chunk_keys[0, 1]) / 255.0
                groups[bone].add(chunk.tolist(), weight, "ADD")

    def _hardpoints(self, model, parent, bones, collection):
        for hardpoint in model.hardpoints:
            name = self.label(hardpoint.name, "hardpoint")
            empty = bpy.data.objects.new(f"{parent.name}.{name}", None)
            empty.empty_display_type = "ARROWS"
            empty.empty_display_size = 0.1
            empty["bruteforce_kind"] = "hardpoint"
            collection.objects.link(empty)
            empty.parent = parent
            part = model.parts[hardpoint.part]
            world = to_blender(part.bind @ hardpoint.matrix)
            if bones is None:
                empty.matrix_basis = _matrix(world)
                continue
            bone_names, lengths = bones
            empty.parent_type = "BONE"
            empty.parent_bone = bone_names[hardpoint.part]
            bone_tail = GAME_TO_BLENDER @ part.bind @ BONE_AXES
            bone_tail = bone_tail @ np.array([[1, 0, 0, 0], [0, 1, 0, lengths[hardpoint.part]],
                                              [0, 0, 1, 0], [0, 0, 0, 1]], float)
            empty.matrix_basis = _matrix(np.linalg.inv(bone_tail) @ world)

    # -- animation -----------------------------------------------------------

    def motion_sets_for(self, archetype_name, model):
        return anim.motion_sets_for(self.lib, archetype_name,
                                    [part.name for part in model.parts])

    def animate(self, archetype_name):
        collection, model, armature = self.models[archetype_name]
        if armature is None or archetype_name in self.action_sets:
            return
        sets = self.motion_sets_for(archetype_name, model)
        self.action_sets[archetype_name] = []
        if not sets:
            return
        motion_set = sets[0]
        bone_names = self._bone_names(model)
        index = model.part_index()
        actions = []
        for motion in self.lib.motion_sets[motion_set]:
            tracks = anim.motion_tracks(self.lib, motion)
            tracks = {index[part]: track for part, track in tracks.items() if part in index}
            if not tracks:
                continue
            action = bpy.data.actions.new(
                f"{armature.name}|{self.label(motion.name, 'motion')}")
            action.use_fake_user = True
            action["bruteforce_motion_set"] = f"#{motion_set:08x}"
            action["bruteforce_duration"] = motion.duration
            slot = action.slots.new(id_type="OBJECT", name=armature.name)
            strip = action.layers.new("Layer").strips.new(type="KEYFRAME")
            bag = strip.channelbag(slot, ensure=True)
            last = 0.0
            for i, track in sorted(tracks.items()):
                part = model.parts[i]
                times, quats, locations = anim.pose_keys(part.local, part.child_point, track)
                frames = times * FPS + 1.0
                last = max(last, float(frames[-1]))
                group = bag.groups.new(bone_names[i])
                base = f'pose.bones["{bone_names[i]}"]'
                self._curves(bag, group, f"{base}.rotation_quaternion", frames, quats)
                if track.positions is not None or np.abs(locations).max() > 1e-4:
                    self._curves(bag, group, f"{base}.location", frames, locations)
            action.frame_range = (1.0, max(last, motion.duration * FPS + 1.0, 2.0))
            action.use_frame_range = True
            actions.append(action)
            self.result.actions += 1
        if actions:
            armature.animation_data_create()
            armature.animation_data.action = actions[0]
            if armature.animation_data.action_slot is None and actions[0].slots:
                armature.animation_data.action_slot = actions[0].slots[0]
        self.action_sets[archetype_name] = actions

    @staticmethod
    def _curves(bag, group, path, frames, values):
        count = len(frames)
        for axis in range(values.shape[1]):
            curve = bag.fcurves.new(path, index=axis)
            curve.group = group
            curve.keyframe_points.add(count)
            co = np.empty(2 * count, np.float32)
            co[0::2] = frames
            co[1::2] = values[:, axis]
            curve.keyframe_points.foreach_set("co", co)
            curve.keyframe_points.foreach_set("interpolation", [_LINEAR] * count)
            curve.update()

    # -- maps --------------------------------------------------------------

    def level(self, member_name, document, map_collection, library_collection):
        terrain = lvl.terrain(document)
        if terrain is not None:
            self._terrain(terrain, map_collection)
        placed = bpy.data.collections.new(f"{map_collection.name} objects")
        map_collection.children.link(placed)
        for placement in lvl.placements(document):
            archetype_name = self.lib.archetype_for_type(placement.type_name)
            if archetype_name is None:
                self.result.unplaced += 1
                continue
            collection = self.model(archetype_name, library_collection)[0]
            empty = bpy.data.objects.new(self.placement_label(placement), None)
            empty.instance_type = "COLLECTION"
            empty.instance_collection = collection
            # Blender subtracts the collection's instance_offset itself.
            empty.matrix_world = _matrix(to_blender(placement.matrix))
            empty["bruteforce_object_type"] = f"#{placement.type_name:08x}"
            empty["bruteforce_model"] = f"#{archetype_name:08x}"
            empty[IMPORT_NAME] = empty.name
            if placement.name:
                empty["bruteforce_placement"] = f"#{placement.name:08x}"
            placed.objects.link(empty)
            self.result.placements += 1
        if self.options.collision:
            shapes = lvl.collision_placements(document)
            target = self._sub_collection(map_collection, "collision") if shapes else None
            for i, placement in enumerate(shapes):
                obj = self.collision_object(f"{placement.kind} collision {i}",
                                            placement.shape, target)
                if obj is not None:
                    obj.matrix_world = _matrix(to_blender(placement.matrix))
                    obj["bruteforce_kind"] = f"{placement.kind} collision"

    def _terrain(self, terrain, collection):
        entry = self.lib.meshes.get(terrain.mesh)
        if entry is None:
            self.warn(f"terrain mesh {self.label(terrain.mesh)} not found")
            return
        layers = geo.decode_geosets(*entry, terrain=(terrain.width, terrain.cell))
        for i, layer in enumerate(layers):
            if not len(layer.faces):
                continue
            name = f"terrain layer {i}"
            # Layers are drawn over each other; a millimetre apart avoids
            # z-fighting in the viewport.
            lift = np.eye(4)
            lift[1, 3] = 0.001 * i
            mesh = self.blender_mesh(name, layer, transform=lift, terrain_layer=i)
            obj = bpy.data.objects.new(name, mesh)
            obj["bruteforce_kind"] = "terrain"
            collection.objects.link(obj)
            self.result.terrain_layers += 1


# -- names you assign in Blender ---------------------------------------------

IMPORT_NAME = "bruteforce_import_name"
_DUPLICATE_SUFFIX = re.compile(r"\.\d{3,}$")
_TERRAIN_SUFFIX = re.compile(r" \(terrain layer \d+\)$")


def _base_name(name):
    return _TERRAIN_SUFFIX.sub("", _DUPLICATE_SUFFIX.sub("", name)).strip()


def collect_renames(data=None):
    """``{hash: name}`` for imported models and materials renamed in Blender.

    A model counts as renamed when its collection, its top object or one of
    its placed instances no longer carries the name it was imported with;
    Blender's ``.001`` suffixes are ignored. Placed instances name their
    model: renaming one placed rock names every copy of it on the next import.
    """
    data = data or bpy.data
    renames = {}

    def note(owner, key):
        value = owner.get(key)
        imported = owner.get(IMPORT_NAME)
        if not isinstance(value, str) or not isinstance(imported, str):
            return
        name = _base_name(owner.name)
        if not name or name == _base_name(imported):
            return
        try:
            renames.setdefault(int(value.lstrip("#"), 16), name)
        except ValueError:
            pass

    for obj in data.objects:
        note(obj, "bruteforce_archetype")
        note(obj, "bruteforce_model")
    for collection in data.collections:
        note(collection, "bruteforce_archetype")
    for mat in data.materials:
        note(mat, "bruteforce_material")
    return renames


def _walk(element):
    stack = [element]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _model_extent(importer, archetype_name):
    """Rough horizontal size of a model, for the grid layout."""
    model = arch.build_model(importer.lib, archetype_name)
    points = []
    meshes = [(part.mesh, part.bind) for part in model.parts if part.mesh]
    if model.skinned_mesh:
        meshes.append((model.skinned_mesh, np.eye(4)))
    for mesh_name, bind in meshes:
        entry = importer.lib.meshes.get(mesh_name)
        if entry is None:
            continue
        for geoset in (n for n in _walk(entry[0]) if n.name == geo.H_GEOSET):
            a = attrs(geoset)
            centre = child_named(geoset, 0xE99750A9)
            radius = a.get(0x1AB09530)
            if centre is not None and isinstance(centre.value, list) and isinstance(radius, float):
                c = bind[:3, :3] @ np.asarray(centre.value) + bind[:3, 3]
                points += [c - radius, c + radius]
    if not points:
        return 1.0
    points = np.array(points)
    size = points.max(0) - points.min(0)
    return float(max(size[0], size[2], 0.5))


LARGE_MODEL = 100.0  # metres; skies and backdrops go after the rest


def _layout(importer, names):
    """Row-packed grid positions (Blender X/Y) for a list of archetypes."""
    sizes = [_model_extent(importer, name) for name in names]
    if not sizes:
        return []
    regular = [size for size in sizes if size <= LARGE_MODEL] or sizes
    width_limit = max(math.sqrt(sum((s + 1.0) ** 2 for s in regular)), max(regular))
    order = sorted(range(len(sizes)), key=lambda i: sizes[i] > LARGE_MODEL)
    out = [None] * len(sizes)
    x, y, row = 0.0, 0.0, 0.0
    for i in order:
        size = sizes[i]
        if x > 0 and x + size > width_limit:
            x, y, row = 0.0, y - row - 1.0, 0.0
        out[i] = (x + size / 2, y - size / 2, 0.0)
        x += size + 1.0
        row = max(row, size)
    return out


# -- sources -------------------------------------------------------------

def _common_source(source):
    if isinstance(source, IsoBundleSource):
        if source.name.lower() == SCHEMA_BUNDLE:
            return None
        return IsoBundleSource(source.iso_path, SCHEMA_BUNDLE)
    if source.path.name.lower() == SCHEMA_BUNDLE:
        return None
    return FileBundleSource(source.schema_path)


def _default_xbe(source):
    """The user's own default.xbe, for the normal-map palette."""
    try:
        if isinstance(source, IsoBundleSource):
            with XisoImage(source.iso_path) as image:
                if image.find("default.xbe") is not None:
                    return image.read_bytes("default.xbe")
            return None
        for candidate in (source.path.parent.parent / "default.xbe",
                          source.path.parent / "default.xbe"):
            if candidate.is_file():
                return candidate.read_bytes()
    except (OSError, FormatError):
        return None
    return None


def model_label(library, names, archetype_name):
    """A curated or user name, else the in-game (string-table) name, else the
    object class and hash (``prop_1234abcd``)."""
    text = names.get(archetype_name) or library.archetype_display_name(archetype_name)
    if text:
        return text
    return f"{library.archetype_class(archetype_name) or 'model'}_{archetype_name:08x}"


# The library of the most recent import is kept, so importing several assets
# of one bundle in a row reads the bundle once.
_LIBRARY_CACHE = {"key": None, "value": None}


def _source_key(source):
    path = source.iso_path if isinstance(source, IsoBundleSource) else source.path
    stat = Path(path).stat()
    return (source.origin, stat.st_size, stat.st_mtime_ns)


def _load(source):
    """``(library, palette, warnings)`` for a source (cached for one source)."""
    key = _source_key(source)
    if _LIBRARY_CACHE["key"] == key:
        return _LIBRARY_CACHE["value"]
    _LIBRARY_CACHE.update(key=None, value=None)  # free the previous one first
    schemas, _ = load_schema_set(source)
    library = load_library(source, _common_source(source), schemas)
    warnings = list(library.skipped)
    palette = None
    xbe = _default_xbe(source)
    if xbe is not None:
        try:
            palette = tex.xbe_normal_palette(xbe)
        except FormatError as error:
            warnings.append(f"default.xbe: {error}")
    else:
        warnings.append("default.xbe not found: normal maps are skipped")
    value = (library, palette, warnings)
    _LIBRARY_CACHE.update(key=key, value=value)
    return value


def clear_cache():
    _LIBRARY_CACHE.update(key=None, value=None)


def _layer_collection(layer, collection):
    if layer.collection == collection:
        return layer
    for child in layer.children:
        found = _layer_collection(child, collection)
        if found is not None:
            return found
    return None


def _begin(context, source, names_path, options, root_name):
    names = load_names_file(names_path) if names_path else curated_names()
    library, palette, warnings = _load(source)
    result = Result(source.name, source.origin)
    result.warnings += warnings
    if context.view_layer.objects.active and context.view_layer.objects.active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    root = bpy.data.collections.new(root_name)
    context.scene.collection.children.link(root)
    root["bruteforce_source"] = source.origin
    root["bruteforce_source_bundle"] = source.name
    if names_path:
        root["bruteforce_names_file"] = str(names_path)
    importer = Importer(context, library, names, palette, root, result, options)
    return importer


def _finish(context, importer, library_collection, report_name):
    """Hide the instanced library, drop an empty import, write warnings."""
    root, result = importer.root, importer.result
    if library_collection is not None:
        if library_collection.children or library_collection.objects:
            # Archetypes only used by the map are instanced, not shown themselves.
            layer = _layer_collection(context.view_layer.layer_collection,
                                      library_collection)
            if layer is not None:
                layer.exclude = True
        else:
            for parent in [c for c in bpy.data.collections
                           if library_collection.name in c.children]:
                parent.children.unlink(library_collection)
            bpy.data.collections.remove(library_collection)

    if not (result.models or result.materials or result.placements
            or result.terrain_layers):
        bpy.data.collections.remove(root)
        reason = "Nothing to import in this bundle for the chosen content."
        if result.warnings:
            reason += " " + result.warnings[0]
        raise FormatError(reason)

    if result.warnings:
        report = bpy.data.texts.new(f"BF import warnings - {report_name}")
        report.write("\n".join(result.warnings))
    root["bruteforce_counts"] = {key: value for key, value in result.as_dict().items()
                                 if isinstance(value, int)}
    return result.as_dict()


def import_source(context, source, category, names_path="", options=None):
    wanted = set(CATEGORIES) if category == "ALL" else {category}
    importer = _begin(context, source, names_path, options,
                      f"Brute Force - {source.stem}")
    library, root = importer.lib, importer.root
    library_collection = bpy.data.collections.new(f"BF {source.stem} library")
    root.children.link(library_collection)

    own = arch.top_level(library, library.own_archetypes)
    if "MODELS" in wanted:
        models = bpy.data.collections.new(f"BF {source.stem} models")
        root.children.link(models)
        for name, offset in zip(own, _layout(importer, own)):
            importer.model(name, models, offset)
    elif "ANIMATIONS" in wanted:
        models = bpy.data.collections.new(f"BF {source.stem} characters")
        root.children.link(models)
        animated = []
        for name in own:
            model = arch.build_model(library, name)
            if model.is_compound and importer.motion_sets_for(name, model):
                animated.append(name)
        for name, offset in zip(animated, _layout(importer, animated)):
            importer.model(name, models, offset)

    if "MATERIALS" in wanted:
        for name in library.own_materials:
            material = importer.material(name)
            if not material.users:
                material.use_fake_user = True

    if "MAPS" in wanted:
        for member_name, document in library.levels:
            stem = Path(member_name).stem
            map_collection = bpy.data.collections.new(f"BF {stem}")
            root.children.link(map_collection)
            importer.level(member_name, document, map_collection, library_collection)

    if "ANIMATIONS" in wanted:
        for archetype_name in list(importer.models):
            importer.animate(archetype_name)

    return _finish(context, importer, library_collection, source.stem)


def import_bundle(context, bundle_path, category, names_path="", options=None):
    """Import a loose ``.tgz`` bundle (``common.tgz`` must be beside it)."""
    return import_source(context, FileBundleSource(bundle_path), category, names_path,
                         options)


def import_iso_bundle(context, iso_path, bundle_name, category, names_path="",
                      options=None):
    """Import ``data/<bundle_name>`` directly from an Xbox disc image."""
    return import_source(context, IsoBundleSource(iso_path, bundle_name),
                         category, names_path, options)


def catalog_source(path, bundle_name):
    """The source of a catalog row: a disc image's bundle or a loose ``.tgz``."""
    if str(path).lower().endswith(".tgz"):
        return FileBundleSource(path)
    return IsoBundleSource(path, bundle_name)


def import_catalog_asset(context, path, bundle_name, asset, names_path="", options=None):
    """Import one catalog row: a model (with its animations) at the origin, or
    a map (terrain, placed objects and their animations)."""
    source = catalog_source(path, bundle_name)
    if asset.get("kind") == "map":
        member = asset["member"]
        importer = _begin(context, source, names_path, options,
                          f"Brute Force - {source.stem} {asset.get('display') or 'map'}")
        documents = [document for name, document in importer.lib.levels if name == member]
        if not documents:
            bpy.data.collections.remove(importer.root)
            raise FormatError(f"{source.name} has no map {member}")
        root = importer.root
        library_collection = bpy.data.collections.new(f"{root.name} library")
        root.children.link(library_collection)
        map_collection = bpy.data.collections.new(f"BF {Path(member).stem}")
        root.children.link(map_collection)
        importer.level(member, documents[0], map_collection, library_collection)
        for archetype_name in list(importer.models):
            importer.animate(archetype_name)
        return _finish(context, importer, library_collection, root.name)

    archetype_name = int(asset["hash"])
    library = _load(source)[0]
    if archetype_name not in library.archetypes:
        raise FormatError(f"{source.name} has no model #{archetype_name:08x}")
    names = load_names_file(names_path) if names_path else curated_names()
    label = model_label(library, names, archetype_name)
    importer = _begin(context, source, names_path, options, f"Brute Force - {label}")
    importer.model(archetype_name, importer.root)
    importer.animate(archetype_name)
    return _finish(context, importer, None, importer.root.name)
