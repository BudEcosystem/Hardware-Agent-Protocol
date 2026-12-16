"""Exercise actual 15 Hz C timer and frame readback before parsing the unchanged JPEG bytes."""

import os, subprocess, tempfile, time, unittest
from pathlib import Path
from triAct.distal_reader.uvc import helper_call
from triAct.distal_reader.test_uvc import FIXED, jpeg
from .reader import sha
from .transport import capture_setup, parse_burst

P = Path(__file__).parent


class Transport(unittest.TestCase):
    def test_native(self):
        with tempfile.TemporaryDirectory() as t:
            build = Path(t)
            program = build / "stage-uvc-15"
            fake = build / "stage-uvc-15-double"
            subprocess.run(
                ["make", "-s", "-C", str(P), "BUILD=" + t, str(program), str(fake)],
                check=True,
            )
            cam = dict(
                shape=[2448, 3264],
                camera=dict(
                    frame_interval=[1, 15],
                    focus=14,
                    exposure_100us=100,
                    gain=3,
                    settle_ms=0,
                    pipeline_ms=100,
                    cadence_tolerance_us=3000,
                    processing_controls=FIXED,
                    helper_sha256=sha(fake.read_bytes()),
                ),
            )
            controls = capture_setup(cam)
            source = Path(t) / "fake-video"
            a, b = jpeg(1), jpeg(2)

            def invoke(exe, scenario):
                source.write_bytes(
                    f"TRIACT_TEST_ONLY\n{scenario}\n{len(a)} {len(b)}\n".encode()
                    + a
                    + b
                )
                started = time.monotonic_ns()
                fd = os.open(source, os.O_RDWR)
                try:
                    data, _ = helper_call(
                        exe,
                        fd,
                        [
                            "capture",
                            "0",
                            "100",
                            "3000",
                            *[f"{k}={v}" for k, v in controls.items()],
                        ],
                        sha(exe.read_bytes()),
                        4.6,
                    )
                finally:
                    os.close(fd)
                return parse_burst(
                    data,
                    started,
                    time.monotonic_ns(),
                    cam["camera"],
                    controls,
                    "native-test-double",
                )

            frames, mode, meta = invoke(fake, "normal")
            self.assertEqual(frames, [a, b])
            self.assertEqual(mode["period"], [1, 15])
            self.assertLess(
                abs(meta[1]["timestamp_ns"] - meta[0]["timestamp_ns"] - 66_666_667),
                300_000,
            )
            for fault in ("slow_cadence", "rounded_fps", "unplug"):
                with (
                    self.subTest(fault=fault),
                    self.assertRaises((ValueError, RuntimeError)),
                ):
                    invoke(fake, fault)
            with self.assertRaises((ValueError, RuntimeError)):
                invoke(program, "normal")
