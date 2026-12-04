import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from bruteforce_blender.bfassets import FormatError
from bruteforce_blender.bfassets.bundle import iter_members
from bruteforce_blender.bfassets.bxml import parse_document
from bruteforce_blender.bfassets.bxsd import SchemaSet, parse_schema
from bruteforce_blender.bfassets.names import name_hash
from bruteforce_blender.bfassets.stream import Reader


class FormatReaderTests(unittest.TestCase):
    def test_documented_name_hash_vectors(self):
        self.assertEqual(name_hash("acg"), 0xE9B8A09A)
        self.assertEqual(name_hash("daxns"), 0x1F017D45)
        self.assertEqual(
            name_hash("http://www.w3.org/2001/XMLSchema"),
            0x05DC1F4B,
        )

    def test_reader_rejects_out_of_bounds_reads(self):
        reader = Reader(b"\x01\x02")
        self.assertEqual(reader.u16(), 0x0201)
        with self.assertRaises(FormatError):
            reader.u8()

    def test_bxml_and_bxsd_reject_invalid_magic(self):
        with self.assertRaisesRegex(FormatError, "missing BXML magic"):
            parse_document(b"NOPE" + bytes(12), SchemaSet())
        with self.assertRaisesRegex(FormatError, "missing BXSD magic"):
            parse_schema(b"NOPE" + bytes(12))

    def test_bundle_rejects_unsafe_member_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "unsafe.tgz"
            payload = b"fixture"
            info = tarfile.TarInfo("../outside.xmb")
            info.size = len(payload)
            with tarfile.open(path, "w:gz") as archive:
                archive.addfile(info, io.BytesIO(payload))
            with self.assertRaisesRegex(FormatError, "unsafe member name"):
                list(iter_members(path))


if __name__ == "__main__":
    unittest.main()
