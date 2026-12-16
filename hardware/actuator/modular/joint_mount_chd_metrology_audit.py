"""Cross-check the bench example, stiffness endpoint study and signed HMS run."""

from hashlib import sha256
import json
from pathlib import Path

CHD = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = CHD / "metrology"
LIVE = CHD / "simulation/13000/reversal/metrology-fit"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def run():
    geometry = read(OUT / "fit.json")
    for name, value in geometry["source_sha256"].items():
        path = (CHD / "foundation" if name == "root-installation.step" else OUT) / name
        assert digest(path) == value
    validation = read(OUT / "synthetic-validation.json")
    capture = read(OUT / "stiffness-bound-capture.json")
    assert capture["samples"] == 315120
    for name in ("5000", "13000"):
        v = validation[name]
        assert v["holdout_consistent"] and v["raw_sha256"] == digest(
            OUT / f"synthetic-{name}-raw.csv"
        )
        assert v["calibration_sha256"] == digest(OUT / "example-limits.json")
        assert v["input_sha256"] == digest(OUT / f"synthetic-{name}-observations.csv")
        for k in v["torsional_stiffness_nm_rad"]:
            cases = [r for r in capture["groups"] if r["gear_nm_rad"] == k]
            assert len(cases) == 3 and all(
                r["passed"] == (name == "13000") for r in cases
            )
    assert not validation["faults"]["holdout"]["holdout_consistent"]
    mech = read(LIVE / "mechanics.json")
    audit = read(LIVE / "audit.json")
    result = read(LIVE / "result.json")
    replay = read(LIVE / "replay.json")
    assert (
        mech["reversal"]["full_width_arcmin"]
        == validation["13000"]["reversal_width_arcmin"][1]
    )
    assert (
        mech["reversal"]["paired_feedback"]
        and mech["reversal"]["calibrated_takeup_arcmin"] == 2
    )
    assert (
        mech["scanner_enrollment_pin"]
        == (CHD / "simulation/commissioning/enrollment-pin.txt").read_text().strip()
    )
    assert all(digest(LIVE / file) == h for file, h in audit["data_sha256"].items())
    assert audit["outcome"] == "done" and audit["max_loaded_socket_error_mm"] <= 0.25
    assert len(result["arm_moves"]) == 40 and len(replay["frames"]) == 256
    sources = [
        OUT / n
        for n in (
            "fit.json",
            "elasticity.json",
            "blender-readback.json",
            "synthetic-validation.json",
            "stiffness-bound-capture.json",
            "example-limits.json",
            "fixture.step",
            "fixture.blend",
            "metrology-review.pdf",
            "bom.csv",
        )
    ]
    sources += [LIVE / "audit.json", LIVE / "inspection.mp4"]
    summary = dict(
        physical_joint_tested=False,
        specimen="recorded bead image volume",
        cad_solids=geometry["reopened_solids"],
        focus_sample_states=capture["samples"],
        leased_operations=len(result["arm_moves"]),
        model_decisions=audit["model_decisions"],
        microscope_frames=len(replay["frames"]),
        source_crop_pixels=audit["source_crop_pixels"],
        motion_samples=audit["motion_samples"],
        peak_guide_loaded_drive_nm=audit["peak_guide_loaded_drive_nm"],
        worst_socket_lateral_mm=audit["max_loaded_socket_error_mm"],
        sha256={str(p.relative_to(CHD)): digest(p) for p in sources},
    )
    (OUT / "acceptance.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    run()
