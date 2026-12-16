import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import numpy as np
from PIL import Image

from .specimen_region import inspect_region


class NativeTile(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with ZipFile(
            Path(__file__).parent / "review/gauge-comparison/session.zip"
        ) as z:
            z.extractall(self.temp.name)
        self.root = next(Path(self.temp.name).iterdir())
        self.events = [
            json.loads(line)
            for line in (self.root / "events.jsonl").read_bytes().splitlines()
        ]
        self.e = next(e for e in self.events if e.get("raw_frame") and e.get("sensor"))
        self.fid = self.e["frame_id"]
        self.meta = self.e["sensor"]
        self.path = self.root / self.e["raw_frame"]

    def tile(self, box=(7, 9, 18, 11)):
        return inspect_region(
            self.root, self.events, self.fid, self.meta["sha256"], box
        )

    def test_native_values_phase_and_byte_order_across_all_supported_depths(self):
        for depth, order in (
            (8, "little"),
            (10, "big"),
            (12, "little"),
            (14, "big"),
            (16, "little"),
        ):
            with self.subTest(depth=depth):
                dtype = "u1" if depth == 8 else (">u2" if order == "big" else "<u2")
                counts = np.arange(320 * 320).reshape(320, 320) % (1 << depth)
                counts = counts.astype(dtype)
                np.save(self.path, counts, allow_pickle=False)
                digest = hashlib.sha256(counts.tobytes()).hexdigest()
                self.e["pixel_sha256"] = digest
                self.meta.update(
                    valid_bits=depth,
                    byte_order=order,
                    storage_bits=counts.itemsize * 8,
                    sha256=digest,
                )
                old = json.loads(self.path.with_suffix(".json").read_bytes())
                self.path.with_suffix(".json").write_text(json.dumps(old | self.meta))
                r = self.tile()
                rec = r["region"]
                pixels = np.asarray(
                    Image.open(BytesIO(base64.b64decode(r["png_base64"])))
                )
                np.testing.assert_array_equal(
                    pixels >> rec["png_left_shift"], counts[9:20, 7:25]
                )
                self.assertEqual(rec["region_fourcc"], "BGGR")
                self.assertEqual(rec["min_count"], int(counts[9:20, 7:25].min()))
                self.assertEqual(
                    rec["counts_sha256_le"],
                    hashlib.sha256(
                        counts[9:20, 7:25]
                        .astype("u1" if depth == 8 else "<u2")
                        .tobytes()
                    ).hexdigest(),
                )

    def test_wrong_exposure_geometry_duplicate_quarantined_and_corrupted_original(self):
        for box in ((0, 0, 1025, 1), (319, 0, 2, 1), (-1, 8, 1, 1), (0, 0, True, 1)):
            with self.assertRaises(ValueError):
                self.tile(box)
        with self.assertRaises(ValueError):
            inspect_region(self.root, self.events, self.fid, "0" * 64, (0, 0, 1, 1))
        for events in ([dict(self.e, kind="quarantine")], [self.e, self.e]):
            with self.assertRaises(ValueError):
                inspect_region(
                    self.root, events, self.fid, self.meta["sha256"], (0, 0, 1, 1)
                )
        raw = self.path.read_bytes()
        self.path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.tile()
