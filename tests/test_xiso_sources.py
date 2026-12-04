"""Synthetic-data tests for the disc image reader, sources and selectors.

No game data is needed: a tiny XDVDFS image is built in a temp folder.
"""

import io
import struct
import tarfile
import tempfile
import unittest
from pathlib import Path

from bruteforce_blender.bfassets import FormatError
from bruteforce_blender.bfassets.bundle import iter_members
from bruteforce_blender.bfassets.bxml import Element, StringId
from bruteforce_blender.bfassets.names import name_hash
from bruteforce_blender.bfassets.sources import (
    IsoBundleSource, iso_bundles, member_categories, open_source,
)
from bruteforce_blender.bfassets.xiso import (
    ATTR_DIRECTORY, MAGIC, SECTOR, XisoImage, is_xiso,
)
from bruteforce_blender import descriptors

FILE_ATTR = 0x80


def _directory(entries):
    """Encode (name, sector, size, attributes) as a right-linked entry chain."""
    blob = bytearray()
    offsets = []
    for name, _, _, _ in entries:
        offsets.append(len(blob))
        blob += bytes((14 + len(name) + 3) & ~3)
    for index, (name, sector, size, attributes) in enumerate(entries):
        right = offsets[index + 1] // 4 if index + 1 < len(entries) else 0
        raw = struct.pack("<HHIIBB", 0, right, sector, size, attributes, len(name))
        raw += name.encode("ascii")
        blob[offsets[index]:offsets[index] + len(raw)] = raw
    blob += b"\xff" * (-len(blob) % SECTOR)
    return bytes(blob)


def _tgz(members):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def build_image(path, files, base=0):
    """Write an XDVDFS image holding ``{"dir/name": bytes}`` (one level deep)."""
    layout = {}  # directory -> [(name, payload or None)]
    for file_path, payload in files.items():
        folder, _, name = file_path.rpartition("/")
        layout.setdefault(folder, []).append((name, payload))
        if folder:
            layout.setdefault("", [])
            if (folder, None) not in layout[""]:
                layout[""].append((folder, None))
    next_sector = 33
    data_sectors = {}
    blobs = []

    def allocate(blob):
        nonlocal next_sector
        sector = next_sector
        blobs.append((sector, blob))
        next_sector += max(1, -(-len(blob) // SECTOR))
        return sector

    for folder, items in layout.items():
        for name, payload in items:
            if payload is not None:
                data_sectors[f"{folder}/{name}" if folder else name] = (
                    allocate(payload), len(payload))
    dir_sector = {}
    for folder in sorted(layout, key=lambda item: -len(item)):
        entries = []
        for name, payload in sorted(layout[folder], key=lambda item: item[0].upper()):
            if payload is None:
                blob_sector, blob_size = dir_sector[name]
                entries.append((name, blob_sector, blob_size, ATTR_DIRECTORY))
            else:
                key = f"{folder}/{name}" if folder else name
                entries.append((name, *data_sectors[key], FILE_ATTR))
        blob = _directory(entries)
        dir_sector[folder] = (allocate(blob), len(blob))
    image = bytearray(base + next_sector * SECTOR)
    descriptor = bytearray(SECTOR)
    descriptor[:20] = MAGIC
    descriptor[0x7EC:0x800] = MAGIC
    struct.pack_into("<II", descriptor, 0x14, *dir_sector[""])
    image[base + 32 * SECTOR:base + 33 * SECTOR] = descriptor
    for sector, blob in blobs:
        image[base + sector * SECTOR:base + sector * SECTOR + len(blob)] = blob
    Path(path).write_bytes(bytes(image))


class XisoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bundle = _tgz({"tutorial/levels-tutorial.xmb": b"BXML-fixture",
                            "tutorial/empty.xmb": b""})
        self.files = {
            "default.xbe": b"XBEH" + bytes(100),
            "data/common.tgz": _tgz({"common/schemas/a.xsb": b"BXSD"}),
            "data/Tutorial.tgz": self.bundle,
            "data/notes.txt": b"not a bundle",
        }
        self.iso = self.root / "game.iso"
        build_image(self.iso, self.files)

    def tearDown(self):
        self.temp.cleanup()

    def test_lists_and_reads_files_case_insensitively(self):
        with XisoImage(self.iso) as image:
            self.assertEqual(image.base, 0)
            self.assertEqual(
                sorted(entry.path for entry in image.files()),
                sorted(self.files),
            )
            self.assertEqual(image.read_bytes("DATA\\tutorial.TGZ"), self.bundle)
            self.assertEqual(
                [entry.name for entry in image.listdir("data")],
                ["common.tgz", "notes.txt", "Tutorial.tgz"],
            )
            self.assertIsNone(image.find("data/missing.tgz"))

    def test_stream_is_seekable_and_feeds_tarfile(self):
        with XisoImage(self.iso) as image, image.open("data/tutorial.tgz") as stream:
            stream.seek(-4, io.SEEK_END)
            self.assertEqual(stream.read(), self.bundle[-4:])
            stream.seek(0)
            members = dict(iter_members(stream, suffixes=(".xmb",)))
        self.assertEqual(members, {"tutorial/levels-tutorial.xmb": b"BXML-fixture"})

    def test_finds_partition_after_video_partition(self):
        offset_iso = self.root / "redump.iso"
        build_image(offset_iso, self.files, base=0x02080000)
        with XisoImage(offset_iso) as image:
            self.assertEqual(image.base, 0x02080000)
            self.assertEqual(image.read_bytes("default.xbe"), self.files["default.xbe"])

    def test_sources_list_and_open_bundles(self):
        self.assertEqual(iso_bundles(self.iso), ["common.tgz", "Tutorial.tgz"])
        source = open_source(self.iso, "tutorial")
        self.assertIsInstance(source, IsoBundleSource)
        self.assertEqual(source.stem, "Tutorial")
        self.assertIsNone(source.sidecar_dir)
        self.assertEqual([name for name, _ in source.members((".xmb",))],
                         ["tutorial/levels-tutorial.xmb"])
        self.assertEqual([name for name, _ in source.schema_members()],
                         ["common/schemas/a.xsb"])
        with self.assertRaises(FileNotFoundError):
            IsoBundleSource(self.iso, "m99_z")

    def test_rejects_non_images_and_bad_extents(self):
        plain = self.root / "plain.iso"
        plain.write_bytes(bytes(40 * SECTOR))
        self.assertFalse(is_xiso(plain))
        with self.assertRaisesRegex(FormatError, "not an Xbox XDVDFS image"):
            XisoImage(plain)

        truncated = self.root / "truncated.iso"
        truncated.write_bytes(self.iso.read_bytes()[:-SECTOR])
        with self.assertRaises(FormatError), XisoImage(truncated) as image:
            image.index  # noqa: B018 - the property validates

    def test_rejects_directory_cycles(self):
        data = bytearray(self.iso.read_bytes())
        root = struct.unpack_from("<I", data, 32 * SECTOR + 0x14)[0] * SECTOR
        # Entry 0 links right to entry 1; make entry 1 link right to itself.
        second = (14 + data[root + 13] + 3) & ~3
        struct.pack_into("<H", data, root + second + 2, second // 4)
        cyclic = self.root / "cyclic.iso"
        cyclic.write_bytes(bytes(data))
        with XisoImage(cyclic) as image, self.assertRaisesRegex(FormatError, "cycle"):
            image.index  # noqa: B018 - the property validates


class BundleErrorTests(unittest.TestCase):
    def test_corrupt_archive_is_a_format_error(self):
        with self.assertRaisesRegex(FormatError, "unreadable bundle"):
            list(iter_members(io.BytesIO(b"\x1f\x8b" + bytes(64))))


def _el(name, children=(), attributes=(), value=None):
    return Element(name_hash(name), attributes=list(attributes),
                   children=list(children), value=value)


class DescriptorSelectionTests(unittest.TestCase):
    names = descriptors.curated_names()

    def test_member_categories(self):
        self.assertEqual(member_categories("m01_a/levels-m01_a.xmb"), {"MAPS"})
        self.assertEqual(member_categories("e01/characters/ms_brute.xmb"),
                         {"ANIMATIONS"})
        self.assertEqual(member_categories("e01/world-materials.xmb"),
                         {"MATERIALS", "WORLD_MATERIALS"})
        self.assertEqual(member_categories("e01/sounds-e01.xmb"), set())

    def test_material_texture_refs_read_attributes(self):
        # The retail shape: texture slots carry param-id/texture-name attributes.
        material = _el("material", [
            _el("textures", [
                _el("texture", attributes=[
                    (name_hash("param-id"), StringId(name_hash("bump"))),
                    (name_hash("texture-name"), StringId(name_hash("t_bump"))),
                ]),
                _el("texture", attributes=[
                    (name_hash("param-id"), StringId(name_hash("color"))),
                    (name_hash("texture-name"), StringId(name_hash("t_color"))),
                ]),
            ]),
        ])
        names = dict(self.names)
        for word in ("bump", "color", "t_bump", "t_color"):
            names[name_hash(word)] = word
        refs = descriptors.material_texture_refs(material, names)
        self.assertEqual(refs, [("bump", "t_bump"), ("color", "t_color")])
        self.assertEqual(descriptors.preview_texture(refs, {"t_bump", "t_color"}),
                         "t_color")
        self.assertEqual(descriptors.preview_texture(refs, {"t_bump"}), "t_bump")
        self.assertIsNone(descriptors.preview_texture(refs, set()))

    def test_map_elements_take_outermost_placed_entries(self):
        transform = _el("transform", value=[1.0] * 12)
        nested_point = _el("point", [_el("position", value=[0.0, 0.0, 0.0])])
        game_object = _el("game-object", [transform, nested_point])
        terrain = _el("terrain", [_el("blocks")])
        root = _el("level-file", [_el("compiled", [terrain]), game_object])

        class Doc:
            pass
        doc = Doc()
        doc.root = root
        selected = descriptors.map_elements(doc, self.names)
        self.assertEqual([node.name for node in selected],
                         [name_hash("terrain"), name_hash("game-object")])

    def test_animation_elements_skip_individual_channels(self):
        channels = [_el("channel") for _ in range(3)]
        root = _el("animation-library", [
            _el("archetype-set", [_el("archetype", channels)]),
        ])

        class Doc:
            pass
        doc = Doc()
        doc.root = root
        selected = descriptors.animation_elements(doc, self.names)
        self.assertEqual(len(selected), 1)
        self.assertEqual(descriptors.tag(selected[0], self.names), "archetype")

    def test_texture_ranges_cover_optimized_textures(self):
        group = name_hash("#group")
        texture_library = _el("texture-library", [
            Element(group, attributes=[(name_hash("data-size"), 256)]),
            _el("optimized-texture", [Element(group, attributes=[
                (name_hash("offset"), 0), (name_hash("size"), 128)])]),
            _el("optimized-texture", [Element(group, attributes=[
                (name_hash("offset"), 200), (name_hash("size"), 100)])]),
        ])

        class Doc:
            pass
        doc = Doc()
        doc.root = texture_library
        checked, issues = descriptors.validate_texture_ranges([doc], self.names)
        self.assertEqual(checked, 2)
        self.assertEqual(len(issues), 1)

    def test_names_file_rejects_candidates_that_do_not_hash(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "names.json"
            path.write_text(
                '{"%08x": ["camera"], "%08x": ["wrong"]}'
                % (name_hash("camera"), name_hash("right")),
                encoding="utf-8",
            )
            names = descriptors.load_names_file(path)
        self.assertEqual(names[name_hash("camera")], "camera")
        self.assertNotIn(name_hash("right"), names)

    def test_names_file_labels_are_used_as_is(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "names.json"
            path.write_text(
                '{"#1f1ff7c1": "Big rock", "0x0000abcd": "  Crate  ", '
                '"%08x": "camera"}' % name_hash("camera"),
                encoding="utf-8",
            )
            names = descriptors.load_names_file(path)
        self.assertEqual(names[0x1F1FF7C1], "Big rock")
        self.assertEqual(names[0xABCD], "Crate")
        self.assertEqual(names[name_hash("camera")], "camera")

    def test_names_file_label_overrides_curated_name(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "names.json"
            path.write_text('{"#%08x": "Cam"}' % name_hash("camera"), encoding="utf-8")
            names = descriptors.load_names_file(path)
        self.assertEqual(names[name_hash("camera")], "Cam")

    def test_names_file_rejects_bad_keys(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "names.json"
            path.write_text('{"rock": "Rock"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                descriptors.load_names_file(path)

    def test_save_names_file_merges(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sub" / "names.json"
            self.assertEqual(descriptors.save_names_file(path, {0x1F1FF7C1: "Rock"}), 1)
            # Same hash spelled differently in the file is updated, not doubled.
            path.write_text('{"1F1FF7C1": "Rock", "#00000001": ["one"]}', encoding="utf-8")
            total = descriptors.save_names_file(path, {0x1F1FF7C1: "Big rock",
                                                       0xABCD: "Crate"})
            self.assertEqual(total, 3)
            names = descriptors.load_names_file(path)
        self.assertEqual(names[0x1F1FF7C1], "Big rock")
        self.assertEqual(names[0xABCD], "Crate")
        self.assertNotIn(1, names)


if __name__ == "__main__":
    unittest.main()
