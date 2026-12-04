"""Blender 5.2 importer for verified Brute Force resource descriptors."""

bl_info = {
    "name": "Brute Force Asset Importer",
    "author": "Brute Force Blender addon contributors",
    "version": (0, 4, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar > Brute Force",
    "description": "Browse and import Brute Force models, materials, animations, maps and collision",
    "category": "Import-Export",
}

try:
    import bpy
except ModuleNotFoundError as error:
    if error.name != "bpy":
        raise
    bpy = None


if bpy is not None:
    from .ui import _iso_bundle_items, register, unregister  # noqa: F401
else:
    def register():
        raise RuntimeError("The Brute Force importer can only register inside Blender")

    def unregister():
        raise RuntimeError("The Brute Force importer can only unregister inside Blender")


if __name__ == "__main__" and bpy is not None:
    register()
