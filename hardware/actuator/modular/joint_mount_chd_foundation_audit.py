"""Trace mounting load, clearance and live image observations to their source files."""

import json

from joint_mount_chd_layout import OUT, digest
from kit import ROOT
from rack_bead_focus import replay


def read(p):
    return json.loads(p.read_bytes())


def run():
    folder = OUT / "foundation"
    fit = read(folder / "fit.json")
    for path, expected in fit["sha256"].items():
        assert digest(ROOT / path) == expected
    static = read(folder / "static-reactions.json")
    for path, expected in static["source_sha256"].items():
        assert digest(OUT.parent / path) == expected
    assert (
        len(static["cases"]) == static["load_cases"] == 930 and static["poses"] == 155
    )
    assert static["whole_plate_gravity_only"]["outside_pose_count"] == 155
    assert (
        fit["maximum_pair_overlap_mm3"] == 0
        and min(fit["scallop_clearances_mm"]) > 1.99
    )
    fe = read(folder / "elasticity.json")
    for key, part in fe["parts"].items():
        assert (
            part["sha256"] == digest(folder / (key + ".step"))
            and len(part["meshes"]) == 3
        )
        assert all(
            r["reaction_error_n"] < 1e-6 and r["reaction_moment_error_nmm"] < 1e-4
            for r in part["meshes"]
        )
    geometry = read(folder / "scanner-clearance.json")
    survey = OUT / "simulation/commissioning"
    enrolled = read(survey / "readback.json")
    assert (
        geometry["ticks"] == enrolled["clearance"]["ticks"]
        and geometry["enrollment"] == enrolled["enrollment"]
    )
    assert geometry["minimum_continuous_bound_mm"] >= 3
    assert geometry["fixture_mesh_sha256"] == digest(folder / "installation-mesh.npz")
    assert geometry["positions_sha256"] == digest(survey / "acquisition/positions.npy")
    results = {}
    decision_ids = set()
    for name in ("foundation-bead", "foundation-home"):
        f = OUT / "simulation/13000" / name
        mech = read(f / "mechanics.json")
        result = read(f / "result.json")
        proof = result["installation_evidence"]
        assert proof["admitted"] and proof["epoch"] == enrolled["epoch"]
        assert result["passed"] and result["answer"]["outcome"] == "done"
        assert result["assembly"] == mech["assembly"] == enrolled["rack"]
        assert mech["support_elasticity_sha256"] == digest(folder / "elasticity.json")
        assert (name == "foundation-home") == (
            "max_flange_gravity_shift_mm_during_contact_screen" in mech
        )
        assert all(
            o["lease"] and o["state"] == "completed" for o in result["arm_moves"]
        )
        assert all(
            row["provider"] == "claude-code"
            and row["resolved_models"] == ["claude-sonnet-5-5"]
            and row["result_id"] not in decision_ids
            for row in result["trace"]
        )
        for row in result["trace"]:
            decision_ids.add(row["result_id"])
        assert {r["station"] for r in mech["contacts"]} == {
            "focus",
            "stage_x",
            "stage_y",
            "light",
        }
        assert all(r["admitted"] for r in mech["contacts"])
        pixels = replay(f, result)
        assert pixels == read(f / "replay.json")
        assert len(pixels["frames"]) == pixels["positions"] + pixels["during_motion"]
        assert (
            pixels["source_pixels"] == len(pixels["frames"]) * 48 * 48
            and pixels["max_rms_dn"] < 1
        )
        results[name] = dict(
            operations=len(result["arm_moves"]),
            model_decisions=len(result["trace"]),
            contacts=len(mech["contacts"]),
            max_lateral_mm=max(r["max_lateral_mm"] for r in mech["contacts"]),
            minimum_inlet_margin_mm=min(
                r["free_capture_margin_mm"]
                for r in mech["contacts"]
                if r["free_capture_margin_mm"] is not None
            ),
            frames=len(pixels["frames"]),
            moving=pixels["during_motion"],
            verified_source_pixels=pixels["source_pixels"],
            max_rms_dn=pixels["max_rms_dn"],
            specimen_error_um=result["specimen_check"]["error_um"],
            result_sha256=digest(f / "result.json"),
            mechanics_sha256=digest(f / "mechanics.json"),
        )
    assert len(decision_ids) == sum(r["model_decisions"] for r in results.values())
    output = dict(
        assembly=enrolled["rack"],
        scanner_epoch=enrolled["epoch"],
        source_sha256={
            n: digest(folder / n)
            for n in (
                "static-reactions.json",
                "fit.json",
                "registration.json",
                "elasticity.json",
                "blender-readback.json",
                "print-readback.json",
                "scanner-clearance.json",
            )
        },
        trials=results,
    )
    (folder / "acceptance.json").write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    run()
