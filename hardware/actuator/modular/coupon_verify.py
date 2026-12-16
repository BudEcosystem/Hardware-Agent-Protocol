"""Verify the causal chain from observations and fitted stock through the two live optical runs."""

from hashlib import sha256
import json
from datetime import datetime

import numpy as np

from coupon_fit import OUT, analyze, read_rows
from coupon_route_trial import LAYOUT, EXTENDED
from motor_harness import BASE, ROOT, Layout, json_at


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    compact, extended = [Layout.read(BASE / f) for f in (LAYOUT, EXTENDED)]
    stock = compact.harness
    assert (
        stock == extended.harness
        and stock["material_evidence"] == "synthetic coupon benchmark"
    )
    assert all(digest(OUT / p) == h for p, h in stock["source_sha256"].items())
    fits = analyze(
        json_at(OUT / "synthetic-profiles.json"),
        read_rows(OUT / "synthetic-readings.csv"),
    )
    benchmark = json_at(OUT / "benchmark.json")
    for label, material in stock["sleeves"]["by_lead"].items():
        f = fits[material["specimen"]]
        assert (
            f["passes_coupon_screen"]
            and benchmark["grading"][material["specimen"]]["truth_in_bounds"]
        )
        np.testing.assert_allclose(
            [f["ei_nmm2"], f["modulus_mpa"]],
            [material["cable_ei_nmm2"], material["boot_modulus_mpa"]],
            rtol=1e-10,
        )
    assert all(
        r["expected_pass"] == fits[n]["passes_coupon_screen"]
        for n, r in benchmark["grading"].items()
    )
    load = json_at(OUT / "loaded-trial.json")
    assert (
        load["assembly"] == compact.identity
        and abs(np.linalg.norm(load["force_n"]) - 10) < 1e-8
    )
    elapsed = []
    for key, goal in (
        ("operation", load["target_deg"]),
        ("return_operation", load["start_deg"]),
    ):
        op = load[key]
        assert (
            op["leaseId"]
            and op["state"] == "completed"
            and op["evidence"]["kind"] == "reported"
        )
        np.testing.assert_allclose(op["result"], goal, atol=0.1, rtol=0)
        elapsed.append(
            (
                datetime.fromisoformat(op["updatedAt"])
                - datetime.fromisoformat(op["createdAt"])
            ).total_seconds()
        )
    assert max(elapsed) < 30
    sources = [
        OUT / name
        for name in (
            "synthetic-profiles.json",
            "synthetic-readings.csv",
            "synthetic-fits.json",
            "installation.json",
            "benchmark.json",
            "metrology-challenge.json",
            "loaded-trial.json",
            "installed-transfer.json",
            "route-uncertainty.json",
            "coupon-bench.step",
            "coupon-bench.blend",
            "fixture-inspection.json",
            "blender-readback.json",
            "fixture-drawing.pdf",
            "optical-target.pdf",
            "blank-readings.csv",
            "nominal-profiles.json",
            "fixture-bom.csv",
            "acquisition-plan.csv",
            "optics/image-readings.csv",
            "optics/image-check.json",
        )
    ]
    optical = {}
    for name, layout in [("center", compact), ("roll", extended)]:
        dest = ROOT / "workcell/results/coupon-bench" / (name + "-live")
        run, metrics = json_at(dest / (name + ".json")), json_at(dest / "replay.json")
        assert (
            layout.identity == run["assembly"]
            and run["agent"] == "claude"
            and run["model_turns"]
            and metrics["passed"]
        )
        optical[name] = dict(
            assembly=layout.identity,
            model=run["model"],
            exposures=run["gige"]["complete_exposures"],
            retained_images=metrics["frames"],
            native_pdo_transfers=metrics["native_pdo_transfers"],
            verified_drive_setpoints=metrics["verified_drive_setpoints"],
            result=metrics.get(
                "final_center_error_xy_px", metrics.get("measured_residual_deg")
            ),
            units="px (X,Y)" if name == "center" else "degree",
        )
        sources += [dest / (name + ".json"), dest / "replay.json"]
    transfer = json_at(OUT / "installed-transfer.json")
    uncertainty = json_at(OUT / "route-uncertainty.json")
    assert (
        len(transfer["stations"]) == 5
        and len(uncertainty["stations"]) == 6
        and len(uncertainty["settings"]) == 15
    )
    for station in transfer["stations"] + uncertainty["stations"]:
        assert station["assembly"] == (
            extended.identity
            if station["station"] == "camera-index"
            else compact.identity
        )
    assert uncertainty["summary"]["passes"] and all(
        r["passes"] for r in uncertainty["stations"]
    )
    stress = json_at(OUT / "metrology-challenge.json")
    assert stress["out_of_range_accepted"] == 0 and stress["bounds_cover_truth"] == len(
        stress["trials"]
    )
    images = json_at(OUT / "optics/image-check.json")
    assert (
        images["frame_count"] == 216
        and images["within_allocated_sag_error"]
        and images["image_fit"]["passes_coupon_screen"]
    )
    replayed = analyze(
        {"motor-long": json_at(OUT / "synthetic-profiles.json")["motor-long"]},
        read_rows(OUT / "optics/image-readings.csv"),
    )["motor-long"]
    np.testing.assert_allclose(
        [replayed["ei_nmm2"], replayed["modulus_mpa"]],
        [images["image_fit"]["ei_nmm2"], images["image_fit"]["modulus_mpa"]],
        rtol=1e-10,
    )
    assert set(images["failed_frames"]) == {"depth-scale", "missing-stripe"}
    sources.extend(sorted((OUT / "optics").glob("*.png")))
    sources.extend(sorted((OUT / "parts").glob("*.step")))
    fixture = json_at(OUT / "fixture-inspection.json")
    assert (
        fixture["reopened_solids"] == 21
        and len(fixture["setups"])
        == json_at(OUT / "blender-readback.json")["reopened_setups"]
        == 15
    )
    result = dict(
        data_kind="synthetic stock and simulated hardware, live model and HMS processes",
        bench_rows=benchmark["measurement_count"],
        stock_and_control_classes=len(fits),
        loaded_duration_s=elapsed,
        coupon_image_error_mm=images["max_sag_error_mm"],
        installed_transfer=transfer["summary"],
        sampled_stock_bounds=uncertainty["summary"],
        optical=optical,
        physical_bench_measurements=0,
        source_sha256={str(p.relative_to(ROOT)): digest(p) for p in sources},
    )
    (OUT / "verification.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
