"""Replay the exact target-lift counterexamples through the installed strict BHMS sample gate."""

import asyncio
from contextlib import AsyncExitStack
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from triAct.console.installed_distal import DistalReader
from .acquisition import Acquisition, calibration
from .endpoint import build_server
from .fixture import REVIEW, generate_registration, make_profile
from .reader import Reader, UNITS
from .vision import Target

CAP = {"beam_path": 0.0045, "iris_pct": 0.02}


def enroll_guarded(directory):
    dest = directory / "mount-bounds"
    if (dest / "registration.json").exists():
        return
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        p = make_profile()
        for cfg in p["controls"].values():
            cfg["mount_bounds"] = dict(
                normal_relief_mm=0.020,
                in_plane_shift_mm=0.0,
                camera_centre_error_mm=0.0,
            )
        reg = generate_registration(root, profile=p)
        dest.mkdir(parents=True)
        for f in reg.parent.iterdir():
            shutil.copyfile(f, dest / f.name)
        # Same model, seed and mechanism as the sealed original survey. Store only
        # the new reference metadata after proving the original JPEGs are identical.
        with (
            ZipFile(directory / "gauge-records.zip") as old,
            ZipFile(
                dest / "reference-metadata.zip", "x", compression=ZIP_DEFLATED
            ) as new,
        ):
            for ref in sorted((root / "records").glob("*/reference.json")):
                d = json.loads(ref.read_bytes())
                for image in d["images"]:
                    path = ref.parent / image["file"]
                    assert path.read_bytes() == old.read(str(path.relative_to(root)))
                new.write(ref, ref.relative_to(root))


class ArchivedFixture:
    source = "fixture"

    def __init__(self, images):
        self.images = images

    def capture(self, control, issued):
        return self.images[control], {
            "test_only": "Explicit replay of archived optical fault images",
            "replay_invoked_monotonic_ns": issued,
        }


async def compare(directory):
    with ZipFile(directory / "independent-images.zip") as archive:
        checkout = json.loads((directory / "checkout.json").read_bytes())
        held = checkout["independent"]["out_of_plane_counterexample"]
        images = {
            r["control"]: [archive.read(i["file"]) for i in r["images"]] for r in held
        }
    results = {}
    for folder in ["qualified", "mount-bounds"]:
        profile, sha = calibration(
            directory / folder / "registration.json", source="fixture"
        )
        acquisitions = Acquisition(ArchivedFixture(images), profile, sha)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reader = Reader(acquisitions, root / "samples")
            endpoint = "unix:" + str(root / "reader.sock")
            service = build_server(reader, root / "server")
            instrument = {
                "reader_uid": reader.uid,
                "source": "fixture",
                "calibration_id": sha,
                "max_sample_age_ms": 5000,
                "expires_utc": time.time() + 120,
                "controls": {},
            }
            for name, cfg in profile["controls"].items():
                instrument["controls"][name] = dict(
                    unit=UNITS[name],
                    mount_id=cfg["mount_id"],
                    max_uncertainty=CAP[name],
                    hard_range=cfg["position_domain"],
                    marks={},
                    percent_curve=[[-13.0, 0.0], [13.0, 100.0]],
                    edge_uncertainty=0.0,
                )
            config = dict(
                device_id="distal-reader",
                endpoint=endpoint,
                samples=root / "samples",
                state=root / "state",
                record=instrument,
                digest=sha,
            )
            async with AsyncExitStack() as stack:
                stack.push_async_callback(service.close)
                listener = await service.listen(endpoint)
                stack.push_async_callback(listener.close)
                client = await DistalReader.connect(stack, config)
                rows = {}
                for sample in held:
                    name = sample["control"]
                    target = Target(name, profile["controls"][name])
                    value, error, details = target.burst(images[name])
                    try:
                        received = await client.sample(name)
                        assert (
                            received["position"] == value
                            and received["uncertainty"] == error
                        )
                        verdict = "accepted"
                    except ValueError as e:
                        assert "uncertainty failed" in str(e)
                        verdict = str(e)
                    truth = sample["reference"]
                    row = dict(
                        reference=truth,
                        position=value,
                        uncertainty=error,
                        interval=[value - error, value + error],
                        truth_inside=abs(value - truth) <= error,
                        single_frame_mount_contributions=[
                            f["mounting_uncertainty"] for f in details
                        ],
                        source_images=sample["images"],
                        cap=CAP[name],
                        strict_console_gate=verdict,
                    )
                    assert row["truth_inside"] == (folder == "mount-bounds")
                    assert (verdict == "accepted") == (folder == "qualified")
                    rows[name] = row
                results[folder] = dict(
                    source="fixture", registration_sha256=sha, controls=rows
                )
    return dict(
        schema="triact.distal-mount-bound-counterexample/1",
        conditions="Same archived JPEG pair per control. Source is an explicitly labeled fixture replay. No hardware or motion.",
        observations=results,
    )


class LiftTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_console_uncertainty_rejection(self):
        asyncio.get_running_loop().set_debug(False)
        now = await compare(REVIEW)
        previous = json.loads((REVIEW / "mount-bounds.json").read_bytes())
        self.assertEqual(now, previous)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--export":
        out = Path(sys.argv[2])
        enroll_guarded(out)
        result = asyncio.run(compare(out))
        with (out / "mount-bounds.json").open("x") as f:
            json.dump(result, f, indent=2, allow_nan=False)
            f.write("\n")
    else:
        unittest.main()
