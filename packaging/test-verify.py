#!/usr/bin/env python3
"""Exercise the checks on copies of a fresh package, including rehashed changes."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import build
import verify


class PackageTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.package = shutil.copytree(candidate, Path(work.name) / "copy")
        self.record = self.package / "release.json"

    def replace_and_rehash(self, name, data):
        (self.package / name).write_bytes(data)
        record = json.loads(self.record.read_bytes())
        record["sha256"][name] = build.digest(data)
        self.record.write_bytes(build.encode(record))

    def test_external_record(self):
        expected = candidate / "release.json"
        self.assertEqual(verify.verify(self.package, expected)["verification"], "reviewed-release")
        with self.assertRaisesRegex(ValueError, "independently reviewed"):
            verify.verify(self.package, self.record)
        (self.package / "rusty-sando").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verify.verify(self.package, expected)
        self.replace_and_rehash("rusty-sando", b"changed")
        with self.assertRaisesRegex(ValueError, "reviewed release"):
            verify.verify(self.package, expected)
        with self.assertRaisesRegex(ValueError, "standalone binary"):
            verify.verify(self.package, None)

    def test_incomplete_inventory(self):
        inventory = json.loads((self.package / "sbom.cdx.json").read_bytes())
        inventory["components"].pop(0)
        self.replace_and_rehash("sbom.cdx.json", build.encode(inventory))
        with self.assertRaisesRegex(ValueError, "locked build graph"):
            verify.verify(self.package, None)

    def test_root_user_even_with_valid_digests(self):
        encode = build.encode

        def as_root(value):
            if "rootfs" in value:
                value["config"]["User"] = "0:0"
            return encode(value)

        with patch.object(build, "encode", as_root):
            image, digest = build.image(b"example", b"sample")
        with self.assertRaisesRegex(ValueError, "runtime configuration"):
            verify.check_image(image, digest, b"example")

    def test_image_trailing_data(self):
        self.replace_and_rehash("image.tar", (self.package / "image.tar").read_bytes() + b"extra")
        with self.assertRaisesRegex(ValueError, "trailing content"):
            verify.verify(self.package, None)


if __name__ == "__main__":
    candidate = Path(sys.argv.pop(1))
    unittest.main()
