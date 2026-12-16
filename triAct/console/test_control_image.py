"""Verify native image export using the real archived installed camera receipts."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from .control_image import save_control_image

ARCHIVE = Path(__file__).resolve().parents[1] / "design/distal-reader/review/installed"


class OriginalImage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.samples = self.directory / "samples"
        self.samples.mkdir()
        reg = (ARCHIVE / "Fixture-registration.json").read_bytes()
        cfg = json.loads(reg)
        run = json.loads((ARCHIVE / "Installed-run.json").read_bytes())
        self.control = "beam_path"
        self.w = run["frames"][0]["distal_reference"]["before"][self.control]
        self.reader = SimpleNamespace(
            cfg={
                "record": cfg,
                "digest": sha256(reg).hexdigest(),
                "samples": self.samples,
            },
            epoch=self.w["service_epoch"],
            boot=self.w["host_boot_id"],
            last_observation={self.control: self.w.copy()},
        )
        with ZipFile(ARCHIVE / "Camera-originals.zip") as z:
            self.raw = z.read("samples/" + self.w["sample_sha256"] + ".zip")
        self.path = self.samples / (self.w["sample_sha256"] + ".zip")
        self.path.write_bytes(self.raw)
        # Replay these original archived operations at their recorded observation time.
        self.clock = SimpleNamespace(
            monotonic_ns=lambda: self.w["finished_monotonic_ns"] + 1_000_000,
            time=lambda: cfg["expires_utc"] - 1,
        )
        self.addCleanup(patch.stopall)
        patch("triAct.console.control_image.time", self.clock).start()

    def save(self, w=None, idx=2):
        return save_control_image(
            self.directory, self.reader, self.control, self.w if w is None else w, idx
        )

    def changed_archive(self, transform):
        with ZipFile(BytesIO(self.raw)) as z:
            files = {n: z.read(n) for n in z.namelist()}
        transform(files)
        out = BytesIO()
        with ZipFile(out, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        body = out.getvalue()
        h = sha256(body).hexdigest()
        self.w = {**self.w, "sample_sha256": h}
        self.reader.last_observation = {self.control: self.w.copy()}
        (self.samples / (h + ".zip")).write_bytes(body)

    def test_exact_originals_even_while_motion_inhibited(self):
        with ZipFile(BytesIO(self.raw)) as z:
            for index in (1, 2):
                published = self.save(
                    {**self.w, "status": "physical_shift", "eligible": False}, index
                )
                expected = z.read(f"originals/frame-{index}.jpg")
                self.assertEqual(
                    (
                        self.directory / "control-images" / published["file"]
                    ).read_bytes(),
                    expected,
                )
                self.assertEqual(published["sha256"], sha256(expected).hexdigest())
                self.assertEqual(
                    (published["width"], published["height"]), (3264, 2448)
                )
                self.assertEqual(published["source"], "fixture")
                self.assertEqual(published["operation_id"], self.w["operation_id"])
                self.assertEqual(published["sample_sha256"], self.w["sample_sha256"])
        self.assertEqual(self.save()["file"], published["file"])
        self.assertEqual(len(list((self.directory / "control-images").iterdir())), 2)

    def test_missing_changed_and_replayed_receipt(self):
        for changes in (
            {"operation_id": "another-operation"},
            {"position": float("nan")},
            {"challenge": "a" * 32},
            {"source": "hardware"},
            {"registration_sha256": "0" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.save({**self.w, **changes})
        with self.assertRaises(ValueError):
            self.save(idx=3)
        self.clock.monotonic_ns = (
            lambda: self.w["finished_monotonic_ns"] + 10_000_000_000
        )
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.save()
        self.clock.monotonic_ns = lambda: self.w["finished_monotonic_ns"] + 1
        self.path.write_bytes(self.raw[:-10])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.save()
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.save()
        self.assertFalse((self.directory / "control-images").exists())

    def test_archive_and_native_geometry(self):
        def dial(files):
            files["originals/dial.txt"] = b"fixture dial value"
            del files["originals/frame-1.jpg"], files["originals/frame-2.jpg"]

        def different_pose(files):
            meta = json.loads(files["measurement.json"])
            meta["position"] += 1
            files["measurement.json"] = json.dumps(meta).encode()

        def duplicate(files):
            files["originals/frame-2.jpg"] = files["originals/frame-1.jpg"]

        def preview(files):
            out = BytesIO()
            Image.new("RGB", (320, 240)).save(out, "JPEG")
            files["originals/frame-1.jpg"] = out.getvalue()

        for scenario, message in (
            (dial, "no identified"),
            (different_pose, "disagrees"),
            (duplicate, "repeat"),
            (preview, "geometry"),
        ):
            with self.subTest(scenario=scenario.__name__):
                self.changed_archive(scenario)
                with self.assertRaisesRegex(ValueError, message):
                    self.save()
        self.assertFalse((self.directory / "control-images").exists())

    def test_existing_published_evidence(self):
        selected = self.save()
        path = self.directory / "control-images" / selected["file"]
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.save()
        self.assertEqual(path.read_bytes(), b"changed")
        self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
