"""Run with unittest; use --export to reproduce the two-station simulated metrology study."""

import argparse
import copy
from io import BytesIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

import cv2
import numpy as np

from .acquisition import Acquisition, calibration, digest
from .fixture import (
    DICT,
    FOCAL_PX,
    HEIGHT,
    K,
    REVIEW,
    STATIONS,
    WIDTH,
    Fixture,
    fixture_registration,
    generate_registration,
    make_profile,
    square,
)
from .commission import qualify
from .reader import Reader
from .vision import Target

HOLDOUT = {
    "iris_pct": [-11.6, -6.42, -1.77, 3.28, 7.92, 12.24],
    "beam_path": [0.076, 0.67, 1.99, 3.49, 4.98, 5.90],
}


def compare_native_geometry():
    """Project the known 3-D centres/corners independently and compare the opened CAD meshes."""
    receipt = REVIEW.parent / "fit.json"
    native = json.loads(receipt.read_bytes())
    worst_centre, worst_corner = 0.0, 0.0
    for sweep in native["sweep"]:
        for control, station in STATIONS.items():
            iris = control == "iris_pct"
            phi = np.radians(sweep["lever_deg"])
            rotation = np.array(
                [[np.cos(phi), -np.sin(phi)], [np.sin(phi), np.cos(phi)]]
            )
            eye = np.array(station["lens"])
            n = np.asarray(station["look"]) - eye
            n /= np.linalg.norm(n)
            u = station["board"] - n * np.dot(station["board"], n)
            u /= np.linalg.norm(u)
            v = np.cross(n, u)
            centres = {**station["fixed"], station["moving"]: station["neutral"]}
            for i, centre in centres.items():
                corners = square(centre)
                if i == station["moving"]:
                    if iris:
                        corners = (corners - station["origin"]) @ rotation.T + station[
                            "origin"
                        ]
                    else:
                        corners[:, 0] += sweep["selector_mm"]
                if iris:
                    points = np.column_stack(
                        (corners, np.full(4, 113.4 + sweep["lift_mm"]))
                    )
                else:
                    points = np.column_stack(
                        (corners[:, 0], np.full(4, -33.0), -corners[:, 1])
                    )
                source = sweep["marks"][str(i)]
                centre_error = np.linalg.norm(
                    points.mean(axis=0) - source["center_world_mm"]
                )
                ray = points - eye
                xy = (
                    np.array([WIDTH / 2, HEIGHT / 2])
                    + FOCAL_PX
                    * np.stack((ray @ u, ray @ v), axis=-1)
                    / (ray @ n)[:, None]
                )
                corner_error = np.linalg.norm(
                    xy - source["native_corners_px"], axis=1
                ).max()
                worst_centre = max(worst_centre, float(centre_error))
                worst_corner = max(worst_corner, float(corner_error))
    if len(native["sweep"]) < 9 or worst_centre > 0.0001 or worst_corner > 0.003:
        raise AssertionError((worst_centre, worst_corner))
    return dict(
        native_sha256=native["native_sha256"],
        fit_receipt_sha256=digest(receipt.read_bytes()),
        native_poses=len(native["sweep"]),
        max_centre_error_mm=worst_centre,
        max_pinhole_corner_difference_native_px=worst_corner,
    )


def decode(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)


def remove_comparison_mark(image, third_id):
    """Only the matched two-reference baseline hides the third fixed ID."""
    detector = cv2.aruco.ArucoDetector(DICT, cv2.aruco.DetectorParameters())
    quads, ids, _ = detector.detectMarkers(image)
    coords = quads[list(ids.flatten()).index(third_id)].reshape(4, 2)
    grey = image.copy()
    cv2.fillConvexPoly(grey, np.rint(coords).astype(np.int32), 216)
    return grey


def replay_baseline(profile, records):
    results = {}
    for control, setup in profile["controls"].items():
        # The operating receiver rejects extraneous optical IDs. Only this
        # controlled comparison removes code 13/23 from the same decoded raster.
        third = 13 if control == "iris_pct" else 23
        two = copy.deepcopy(setup)
        del two["fixed_tags_mm"][str(third)]
        configs = {
            "two_references_unconstrained_corners": {
                **two,
                "projection_model": "projective",
                "border_model": "opencv",
            },
            "three_references_constrained_corners": {**setup, "border_model": "opencv"},
            "three_references_constrained_borders": setup,
        }
        targets = {key: Target(control, cfg) for key, cfg in configs.items()}
        estimates = []
        for path in sorted(Path(records).glob(f"{control}-*/reference.json")):
            gauges = json.loads(path.read_text())
            for f in gauges["images"]:
                data = (path.parent / f["file"]).read_bytes()
                assert digest(data) == f["sha256"]
                image = decode(data)
                baseline = remove_comparison_mark(image, third)
                row = dict(
                    original_sha256=f["sha256"],
                    reference=gauges["reference"],
                    direction=gauges["direction"],
                    measured={},
                )
                for key, target in targets.items():
                    result = target.measure_pixels(
                        baseline if key.startswith("two_") else image
                    )
                    row["measured"][key] = result["position"]
                estimates.append(row)
        assert len(estimates) == 4 * len(setup["check_positions"])
        stats = {}
        for key in configs:
            error = [abs(r["measured"][key] - r["reference"]) for r in estimates]
            stats[key] = dict(
                max_abs_error=max(error), mean_abs_error=float(np.mean(error))
            )
        results[control] = dict(frames=estimates, stats=stats)
    return results


def holdout_and_faults(profile, archive):
    pose = {}
    source = Fixture(profile, pose.__getitem__, seed=10893391)
    rows, faults, limits = [], [], []
    for control, values in HOLDOUT.items():
        iris = control == "iris_pct"
        target = Target(control, profile["controls"][control])
        for direction in (1, -1):
            for k, x in enumerate(values[::direction]):
                pose[control] = x
                source.condenser_height_mm = (k % 3 - 1) * 2 * direction
                originals, timing = source.capture(control, time.monotonic_ns())
                mean, uncertainty, measured = target.burst(originals)
                assert all(
                    abs(m["position"] - x)
                    <= profile["controls"][control]["qualified_error"]
                    for m in measured
                )
                assert abs(mean - x) <= uncertainty
                keys = []
                for idx, original in enumerate(originals, 1):
                    name = f"{control}/{direction:+d}-{k}-{idx}.jpg"
                    archive.writestr(name, original)
                    keys.append(dict(file=name, sha256=digest(original)))
                rows.append(
                    dict(
                        control=control,
                        direction=direction,
                        reference=x,
                        lift_mm=source.condenser_height_mm if iris else None,
                        estimates=measured,
                        result=mean,
                        uncertainty=uncertainty,
                        images=keys,
                        sequence=[b["sequence"] for b in timing["buffers"]],
                    )
                )
        pose[control] = 3.23 if iris else 2.81
        source.condenser_height_mm = 0.0
        for defect in ("occluded", "swapped", "deformed", "parallax", "motion"):
            source.defect = defect
            originals, _ = source.capture(control, time.monotonic_ns())
            try:
                target.burst(originals)
            except ValueError as exc:
                names = []
                for j, original in enumerate(originals, 1):
                    name = f"{control}/fault-{defect}-{j}.jpg"
                    archive.writestr(name, original)
                    names.append(dict(file=name, sha256=digest(original)))
                faults.append(
                    dict(
                        control=control, injected=defect, refused=str(exc), images=names
                    )
                )
            else:
                raise AssertionError(f"{control} accepted {defect}")
        source.defect = None
        # A small normal displacement may mimic genuine control travel while
        # all code, locus, and fit checks still pass. Quantify this counterexample.
        source.moving_depth_mm = 0.02
        original, _ = source.capture(control, time.monotonic_ns())
        try:
            mean, uncertainty, measured = target.burst(original)
            item = dict(
                control=control,
                normal_offset_mm=0.02,
                reference=pose[control],
                result=mean,
                bias=mean - pose[control],
                assumed_planar_uncertainty=uncertainty,
                accepted=True,
            )
        except ValueError as exc:
            item = dict(
                control=control, normal_offset_mm=0.02, refused=str(exc), accepted=False
            )
        item["images"] = []
        for j, data in enumerate(original, 1):
            name = f"{control}/plane-offset-20um-{j}.jpg"
            archive.writestr(name, data)
            item["images"].append(dict(file=name, sha256=digest(data)))
        limits.append(item)
        source.moving_depth_mm = 0.0
    return dict(
        independent_poses=rows,
        negative_controls=faults,
        out_of_plane_counterexample=limits,
    )


def preview(out, samples):
    from PIL import Image, ImageDraw, ImageFont

    sheet = Image.new("RGB", (1260, 640), "#f6f5ef")
    pen = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("DejaVuSans.ttf", 21)
    heading = ImageFont.truetype("DejaVuSans.ttf", 32)
    pen.text((24, 17), "Distal optical readers", font=heading, fill="#172629")
    pen.text(
        (24, 63),
        "Simulated UB0240 images from the original reader archives",
        font=font,
        fill="#405459",
    )
    for i, (control, title) in enumerate(
        [("iris_pct", "AX07   Iris lever"), ("beam_path", "AX08   Selector rod")]
    ):
        with ZipFile(out / samples[control]["file"]) as z:
            photo = Image.open(BytesIO(z.read("originals/frame-1.jpg"))).convert("RGB")
        panel = photo.crop((790, 630, 2590, 2020)).resize(
            (596, 460), Image.Resampling.LANCZOS
        )
        left = 24 + 616 * i
        pen.text((left, 111), title, font=font, fill="#172629")
        sheet.paste(panel, (left, 150))
    sheet.save(out / "reader-frames.jpg", quality=93, subsampling=0)


def export(out, campaign):
    out.mkdir(parents=True, exist_ok=True)
    campaign = Path(campaign)
    reg = campaign / "qualified" / "registration.json"
    if not reg.exists():
        generate_registration(campaign)
    profile, cal_id = calibration(reg, source="fixture")
    for filename in ["registration.json", "validation.json"]:
        orig, dest = reg.parent / filename, out / "qualified" / filename
        dest.parent.mkdir(exist_ok=True)
        if dest.exists() and dest.read_bytes() != orig.read_bytes():
            raise FileExistsError("The output already contains another calibration.")
        if orig.resolve() != dest.resolve():
            shutil.copyfile(orig, dest)
    geometry = compare_native_geometry()
    with ZipFile(
        out / "gauge-records.zip", "x", compression=ZIP_DEFLATED, compresslevel=4
    ) as z:
        for p in sorted((campaign / "records").glob("*/*")):
            z.write(p, p.relative_to(campaign))
    methods = replay_baseline(profile, campaign / "records")
    with ZipFile(
        out / "independent-images.zip", "x", compression=ZIP_DEFLATED, compresslevel=4
    ) as z:
        independent = holdout_and_faults(profile, z)
    samples = {}
    with tempfile.TemporaryDirectory() as tmp:
        actual = {"iris_pct": 0.0, "beam_path": 5.9570503}
        reader = Reader(
            Acquisition(
                Fixture(profile, actual.__getitem__, seed=20261121), profile, cal_id
            ),
            tmp,
        )
        for k, ctrl in enumerate(actual):
            row = reader.measure(ctrl, f"{k + 1:032x}")
            name = ctrl + "-sample.zip"
            shutil.copyfile(Path(tmp) / (row["sample_sha256"] + ".zip"), out / name)
            samples[ctrl] = dict(file=name, **row)
    preview(out, samples)
    sources = [
        Path(__file__).with_name(f)
        for f in (
            "fixture.py",
            "test_fixture.py",
            "vision.py",
            "borders.py",
            "commission.py",
            "acquisition.py",
            "reader.py",
        )
    ]
    report = dict(
        schema="triact.distal-fixture-vision/1",
        source="fixture",
        conditions="Synthetic native-size JPEGs. Qualification covers the modeled coplanar target and stated optical variation only.",
        registration_sha256=cal_id,
        verified_cad=geometry,
        source_sha256={p.name: digest(p.read_bytes()) for p in sources},
        comparison=methods,
        independent=independent,
        reader_samples=samples,
        archive_sha256={a.name: digest(a.read_bytes()) for a in out.glob("*.zip")},
    )
    with (out / "checkout.json").open("x") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    return report


class FixtureTests(unittest.TestCase):
    def test_source_and_gauge_records(self):
        profile, sha = fixture_registration()
        self.assertEqual(len(sha), 64)
        with self.assertRaisesRegex(ValueError, "physical|fitted"):
            calibration(REVIEW / "qualified" / "registration.json", source="hardware")
        with self.assertRaisesRegex(ValueError, "fixture"):
            Fixture({**make_profile(), "source": "hardware"}, lambda _: 0)
        self.assertEqual(set(profile["controls"]), set(STATIONS))
        self.assertGreaterEqual(compare_native_geometry()["native_poses"], 9)
        with (REVIEW / "checkout.json").open() as f:
            report = json.load(f)
        self.assertEqual(report["registration_sha256"], sha)
        for name, checksum in report["archive_sha256"].items():
            self.assertEqual(digest((REVIEW / name).read_bytes()), checksum)

    def test_replay_original_survey(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with ZipFile(REVIEW / "gauge-records.zip") as z:
                z.extractall(root)
            qualify(make_profile(), root / "records", root / "rechecked")
            latest = root / "rechecked" / "validation.json"
            fresh = json.loads(latest.read_bytes())
            sealed = json.loads((REVIEW / "qualified" / "validation.json").read_bytes())
            # The original published fixture receipt predates per-frame lift
            # propagation. Verify every historic source, coordinate and bound.
            for c in fresh["controls"]:
                for row in fresh["controls"][c]["observations"]:
                    for frame in row["observations"]:
                        self.assertEqual(frame.pop("mounting_uncertainty", 0.0), 0.0)
            self.assertEqual(fresh, sealed)

    def test_independent_higher_res_decode_only(self):
        p, _ = fixture_registration()
        source = Fixture(p, lambda control: 2.137, seed=846)
        for control in p["controls"]:
            request = time.monotonic_ns()
            actual, timing = source.capture(control, request)
            self.assertNotIn("position", str(timing))
            self.assertGreaterEqual(timing["stream_start_ns"], request)
            self.assertLess(
                timing["buffers"][0]["timestamp_ns"],
                timing["buffers"][1]["timestamp_ns"],
            )
            self.assertNotEqual(*actual)
            self.assertEqual(
                cv2.imdecode(
                    np.frombuffer(actual[0], np.uint8), cv2.IMREAD_UNCHANGED
                ).shape,
                (HEIGHT, WIDTH, 3),
            )
            target = Target(control, p["controls"][control])
            x, e, _ = target.burst(actual)
            self.assertLess(abs(x - 2.137), e)
            for fault in ("occluded", "deformed", "motion"):
                source.defect = fault
                with self.assertRaises(ValueError):
                    target.burst(source.capture(control, time.monotonic_ns())[0])
            source.defect = None

    def test_border_support_and_rejection(self):
        from .borders import refine

        a = np.full((160, 160), 218, np.uint8)
        quad = np.array([[24.0, 24.0], [128.0, 24.0], [128.0, 128.0], [24.0, 128.0]])
        cv2.rectangle(a, (24, 24), (128, 128), 30, -1)
        k = K.copy()
        k[:2, 2] = 80.0
        measured = refine(a, quad, k, np.zeros(5))
        expected = np.array(
            [[23.5, 23.5], [128.5, 23.5], [128.5, 128.5], [23.5, 128.5]]
        )
        np.testing.assert_allclose(measured, expected, atol=0.03)
        a[19:34, 25:127] = 201
        with self.assertRaisesRegex(ValueError, "contrast"):
            refine(a, quad, k, np.zeros(5))


if __name__ == "__main__":
    if "--export" in sys.argv:
        args = argparse.ArgumentParser(description=__doc__)
        args.add_argument("--export", type=Path, required=True)
        args.add_argument("--campaign", type=Path)
        flags = args.parse_args()
        with tempfile.TemporaryDirectory() as tmp:
            result = export(flags.export, flags.campaign or tmp)
            print(
                json.dumps(
                    {k: v["stats"] for k, v in result["comparison"].items()}, indent=2
                )
            )
    else:
        unittest.main()
