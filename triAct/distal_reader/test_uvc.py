"""Exercise the native burst binary with a private, file-backed V4L2 data model."""

import hashlib
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from .uvc import Uvc, capture_setup, helper_call, inventory, parse_burst

HERE = Path(__file__).resolve().parent
FIXED = {
    "autogain": 0,
    "auto_white_balance": 0,
    "sharpness": 7,
    "zoom_absolute": 100,
    "contrast": 5,
    "white_balance_temperature": 4000,
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def jpeg(number, size=(3264, 2448)):
    # Real full-resolution JPEG compressed independently per exposure.
    image = Image.new("L", size, (number * 13) % 256)
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 113):
        draw.rectangle((x, 60, x + 35, size[1] - 61), fill=(x + number * 37) % 256)
    output = io.BytesIO()
    image.save(output, "JPEG", quality=85)
    return output.getvalue()


class NativeFixture(Uvc):
    backend = "native-test-double"
    source = "fixture"


class TransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_tmp = tempfile.TemporaryDirectory()
        cls.bin_dir = Path(os.environ.get("TRIACT_UVC_TEST_BIN", cls.build_tmp.name))
        cls.prod = cls.bin_dir / "uvc-burst"
        cls.double = cls.bin_dir / "uvc-test-double"
        if not os.environ.get("TRIACT_UVC_TEST_BIN"):
            subprocess.run(
                [
                    "make",
                    "-s",
                    "-C",
                    str(HERE),
                    f"BUILD={cls.bin_dir}",
                    str(cls.prod),
                    str(cls.double),
                ],
                check=True,
            )
        cls.sha = digest(cls.double.read_bytes())
        cls.images = [jpeg(1), jpeg(2)]
        cls.report = {
            "scope": "Native user-space transport and decoded synthetic JPEGs. No USB camera present or opened.",
            "kernel_or_device_emulation": False,
            "production_backend": "linux-v4l2",
            "test_backend": "native-test-double",
            "kernel": platform.release(),
            "compiler": subprocess.check_output(
                [os.environ.get("CC", "cc"), "--version"], text=True
            ).splitlines()[0],
            "strict_decoder": subprocess.check_output(
                ["ffmpeg", "-version"], text=True
            ).splitlines()[0],
            "files_sha256": {
                str(p.relative_to(HERE)): digest(p.read_bytes())
                for p in (
                    HERE / "uvc_burst.c",
                    HERE / "uvc.py",
                    HERE / "uvc_io.h",
                    HERE / "tests/uvc_fake.c",
                    HERE / "test_uvc.py",
                    HERE / "Makefile",
                )
            },
            "compiled_sha256": {
                cls.prod.name: digest(cls.prod.read_bytes()),
                cls.double.name: cls.sha,
            },
            "original_jpeg_sha256": [digest(d) for d in cls.images],
            "observations": {},
            "refusals": {},
        }

    @classmethod
    def tearDownClass(cls):
        cls.build_tmp.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.path = self.work / "test-video.corpus"
        self.identity = dict(
            vid="test",
            pid="test",
            serial="",
            port="TEST-ONLY-1",
            interface_index=0,
            host_boot_id="fixture-boot",
            device_number=5,
            connection_ctime_ns=123456,
        )
        self.camera = dict(
            identity=self.identity.copy(),
            path=str(self.path),
            helper_sha256=self.sha,
            frame_interval=[1, 30],
            focus=14,
            exposure_100us=100,
            gain=3,
            settle_ms=0,
            pipeline_ms=70,
            cadence_tolerance_us=3000,
            processing_controls=FIXED.copy(),
        )
        other = {**self.camera, "identity": {**self.identity, "port": "TEST-ONLY-2"}}
        self.profile = {
            "controls": {
                "beam_path": {"shape": [2448, 3264], "camera": self.camera},
                "iris_pct": {"shape": [2448, 3264], "camera": other},
            }
        }
        self.source = NativeFixture(self.profile, self.double)
        self.corpus("normal")

    def corpus(self, scenario, frames=None):
        a, b = self.images if frames is None else frames
        self.path.write_bytes(
            f"TRIACT_TEST_ONLY\n{scenario}\n{len(a)} {len(b)}\n".encode() + a + b
        )

    def capture(self, source=None, identities=None):
        source = source or self.source
        with patch(
            "triAct.distal_reader.uvc.usb_identity",
            side_effect=identities or [self.identity, self.identity],
        ):
            return source.capture("beam_path", time.monotonic_ns())

    def refusal(self, case, reason, func):
        with self.assertRaisesRegex((ValueError, OSError), reason) as result:
            func()
        self.report["refusals"][case] = str(result.exception)

    def test_accepted_native_bursts(self):
        for scenario in ("normal", "readonly", "retries", "rollover"):
            with self.subTest(scenario=scenario):
                self.corpus(scenario)
                source = NativeFixture(self.profile, self.double)
                original, result = self.capture(source)
                self.assertEqual(original, self.images)
                a, b = result["buffers"]
                self.assertEqual(a["jpeg_sha256"], digest(self.images[0]))
                self.assertEqual(b["jpeg_sha256"], digest(self.images[1]))
                if scenario == "rollover":
                    self.assertEqual([a["sequence"], b["sequence"]], [2**32 - 1, 0])
                self.assertEqual(
                    result["mode"]["controls"],
                    capture_setup(self.profile["controls"]["beam_path"]),
                )
                self.assertEqual(result["mode"]["period"], [1, 30])
                self.report["observations"][scenario] = {
                    "source": source.source,
                    **result["mode"],
                    "sequences": [a["sequence"], b["sequence"]],
                    "interframe_ns": b["timestamp_ns"] - a["timestamp_ns"],
                    "first_timestamp_after_stream_start_ns": a["timestamp_ns"]
                    - a["stream_start_ns"],
                    "buffer_age_ns": [
                        v["dequeued_ns"] - v["timestamp_ns"] for v in (a, b)
                    ],
                    "preserved_jpeg_bytes": list(map(len, original)),
                }

    def test_kernel_contract_faults(self):
        for scenario, reason in {
            "wrong_driver": "streaming USB",
            "rounded_mode": "readback",
            "rounded_fps": "readback",
            "fps_drift": "readback",
            "control_clamped": "Manual readback",
            "control_drift": "Manual readback",
            "overflow": "Unreliable",
            "bad_clock": "Unreliable",
            "bad_source": "Unreliable",
            "error_buffer": "Unreliable",
            "stale_clock": "Unreliable",
            "future_clock": "clock|timestamp",
            "repeat_sequence": "Unreliable",
            "slow_cadence": "cadence",
            "unplug": "No such device",
            "timeout": "unavailable",
            "hung_up": "unavailable",
            "replayed_bytes": "distinct",
        }.items():
            with self.subTest(scenario=scenario):
                self.corpus(scenario)
                self.refusal(scenario, reason, self.capture)

    def test_inventory(self):
        self.corpus("inspect_only")
        with self.path.open("rb") as pts:
            raw, sha = helper_call(self.double, pts.fileno(), ["inspect"], self.sha, 2)
        info = json.loads(raw)
        self.assertEqual(sha, self.sha)
        self.assertEqual(info["backend"], "native-test-double")
        self.assertEqual(info["period"], [1, 15])
        self.assertEqual(info["controls"]["autogain"]["value"], 1)
        self.assertNotEqual(info["controls"]["white_balance_temperature"]["flags"], 0)
        self.assertEqual(info["controls"]["zoom_absolute"]["value"], 100)
        self.report["observations"]["inspect_only"] = info
        with (
            self.path.open("rb") as pts,
            patch("triAct.distal_reader.uvc.usb_identity", return_value=self.identity),
        ):
            self.refusal(
                "inventory_blocks_double_as_hardware",
                "physical UVC",
                lambda: inventory(pts.fileno(), self.double),
            )

    def test_fixed_controls(self):
        for scenario, options, reason in (
            (
                "missing_sharpness",
                {k: v for k, v in FIXED.items() if k != "sharpness"},
                "missing from enrollment",
            ),
            (
                "missing_zoom",
                {k: v for k, v in FIXED.items() if k != "zoom_absolute"},
                "missing from enrollment",
            ),
            ("unsupported_hue", {**FIXED, "hue": 9}, "unavailable"),
            ("automatic_wb", {**FIXED, "auto_white_balance": 1}, "Automatic"),
            (
                "unsupported_range",
                {**FIXED, "sharpness": 10001},
                "Invalid or unreadable",
            ),
        ):
            with self.subTest(scenario=scenario):
                self.camera["processing_controls"] = options
                self.refusal(
                    scenario,
                    reason,
                    lambda: self.capture(NativeFixture(self.profile, self.double)),
                )
        self.camera["processing_controls"] = FIXED.copy()
        self.camera["exposure_100us"] = 334
        self.refusal(
            "exposure_exceeds_one_frame",
            "exposure_100us",
            lambda: NativeFixture(self.profile, self.double),
        )

    def test_replay(self):
        history = self.work / "used.sqlite3"

        def source():
            return NativeFixture(self.profile, self.double, history=history)

        self.capture(source())
        new = [jpeg(3), jpeg(4)]
        self.corpus("normal", new)
        self.assertEqual(self.capture(source())[0], new)
        self.corpus("normal")
        self.refusal(
            "replayed_after_intervening_burst_and_restart",
            "previous image",
            lambda: self.capture(source()),
        )
        self.corpus("normal", [jpeg(5), self.images[0]])
        self.refusal(
            "one_replayed_frame_after_restart",
            "previous image",
            lambda: self.capture(source()),
        )
        fresh = [jpeg(5), jpeg(6)]
        self.corpus("normal", fresh)
        self.assertEqual(self.capture(source())[0], fresh)

    def test_jpeg_decode(self):
        for case, frames, message in (
            (
                "truncated_scan_with_eoi",
                [
                    self.images[0][: len(self.images[0]) // 2] + bytes.fromhex("ffd9"),
                    self.images[1],
                ],
                "entropy data",
            ),
            (
                "extra_encoded_exposure",
                [self.images[0] + self.images[0], self.images[1]],
                "two frames",
            ),
            (
                "missing_eoi",
                [self.images[0][:-4], self.images[1]],
                "Invalid native MJPEG",
            ),
            (
                "broken_jpeg",
                [b"\xff\xd8broken image\xff\xd9", self.images[1]],
                "cannot be decoded",
            ),
            (
                "wrong_decoded_shape",
                [jpeg(1, (640, 480)), self.images[1]],
                "cannot be decoded",
            ),
        ):
            with self.subTest(case=case):
                self.corpus("normal", frames)
                self.refusal(case, message, self.capture)

    def test_identity_and_hardware_boundary(self):
        self.refusal(
            "regular_file_hardware_python",
            "character device",
            lambda: Uvc(self.profile, self.prod).capture(
                "beam_path", time.monotonic_ns()
            ),
        )
        with self.path.open("rb") as fd:
            self.refusal(
                "regular_file_production_binary",
                "character device",
                lambda: helper_call(self.prod, fd.fileno(), ["inspect"], None, 2),
            )
        self.refusal(
            "hardware_caller_rejects_test_binary",
            "readback|enrollment",
            lambda: self.capture(Uvc(self.profile, self.double)),
        )
        self.refusal(
            "unplug_replug_before_capture",
            "fresh registration",
            lambda: self.capture(identities=[{**self.identity, "device_number": 6}]),
        )
        self.refusal(
            "identity_changed_during_capture",
            "changed during",
            lambda: self.capture(
                identities=[self.identity, {**self.identity, "device_number": 6}]
            ),
        )
        self.camera["helper_sha256"] = "0" * 64
        self.refusal(
            "unenrolled_helper",
            "registered executable",
            lambda: self.capture(NativeFixture(self.profile, self.double)),
        )

    def test_partial_or_stale_envelope(self):
        keys = capture_setup(self.profile["controls"]["beam_path"])
        args = ["capture", "0", "70", "3000", *(f"{k}={v}" for k, v in keys.items())]
        issue = time.monotonic_ns()
        with self.path.open("rb") as fd:
            data, _ = helper_call(self.double, fd.fileno(), args, self.sha, 3)
        received = time.monotonic_ns()

        def parse(data, start=issue):
            return parse_burst(
                data, start, received, self.camera, keys, "native-test-double"
            )

        self.assertEqual(parse(data)[0], self.images)
        self.refusal(
            "pre_challenge_buffers", "qualified capture", lambda: parse(data, received)
        )
        self.refusal("trailing_bytes", "distinct", lambda: parse(data + b"unconsumed"))
        self.refusal(
            "truncated_burst", "Invalid native MJPEG", lambda: parse(data[:-24])
        )


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    receipt = os.environ.get("TRIACT_UVC_RECEIPT")
    if receipt:
        report = {
            **TransportTest.report,
            "result": "passed",
            "tests_run": result.testsRun,
        }
        Path(receipt).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
