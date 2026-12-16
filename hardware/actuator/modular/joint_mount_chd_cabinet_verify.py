"""Replay installation decisions and leased inspection receipts for the cabinet variants."""

import argparse
import json
from joint_mount_chd_cabinet import DEST
from joint_mount_chd_cabinet_inspection import (
    CabinetMount,
    SOURCES as BASE_SOURCES,
    survey,
)
from joint_mount_chd_cabinet_guided_inspection import (
    GuidedMount,
    SOURCES as GUIDE_SOURCES,
    compiled,
    shape_check,
)
from joint_mount_chd_cabinet_holdout import (
    RegisteredMount,
    SOURCES as DIM_SOURCES,
    match_datums,
)
from joint_mount_chd_root_verify import clearances
from joint_mount_chd_root_cable import LEADS
from joint_mount_chd_middle_verify import verify_run
from joint_mount_chd_clamped_microscope import INSTALLATION, acceptance


def run(name):
    folder = DEST / name
    spec = json.loads((folder / "installation.json").read_bytes())
    cfg = spec["mount"]
    guided = "elastic_preflight" in spec
    dim = spec["case"] == "indexed-offset-dim"
    cls, paths = (
        (RegisteredMount, DIM_SOURCES)
        if dim
        else (GuidedMount, GUIDE_SOURCES)
        if guided
        else (CabinetMount, BASE_SOURCES)
    )
    closeout_analysis = expected_fault = None
    if "closeout" in spec:
        from joint_mount_chd_cabinet_closeout import SOURCES
        from joint_mount_chd_cabinet_park_loads import compare, verify_drift

        assert dim and spec["closeout"] == "withdraw and park"
        paths = list(SOURCES)
        if "rest_plan_sha256" in spec:
            paths += [
                SOURCES[-1].with_name(f)
                for f in (
                    "joint_mount_chd_cabinet_park_choice.py",
                    "joint_mount_chd_cabinet_park_loads.py",
                )
            ]
        closeout_analysis = compare
        if not spec.get("readback_fault") and "readback_fault" in spec:
            from joint_mount_chd_cabinet_park_check import export_replay

            def checked_park(out, live, model, segments):
                compare(out, live, model, segments)
                export_replay(out, model, live, segments)

            closeout_analysis = checked_park
        if spec.get("readback_fault"):
            assert spec["readback_fault"] == "three-count first sample"
            expected_fault = "exposure-limit closeout: Illumination seat changed between joint observations"
            closeout_analysis = verify_drift
    sources = {
        p.name: snapshot
        if (snapshot := folder / "controllers" / p.name).is_file()
        else p
        for p in paths
    }
    assert spec["sources"] == {k: acceptance.digest(p) for k, p in sources.items()}
    mount = cls(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=cfg["stand_height_mm"],
    )
    token = INSTALLATION.set(mount)
    try:
        model = compiled(mount)
        assert survey(model) == spec["preflight"]
        refined = survey(model, 64)
        report = dict(
            nominal_min_mm=refined["minimum_mm"],
            fixed_feed_to_stand_mm=[
                r["gaps_mm"]["camera-stand"] for r in refined["leads"]
            ],
            compiled_sha256=refined["compiled"],
        )
        accepted = refined["accepted"]
        if "rest_plan_sha256" in spec:
            from joint_mount_chd_cabinet_park_check import check as check_rest

            plan = folder / "rest-poses.json"
            assert acceptance.digest(plan) == spec["rest_plan_sha256"]
            science = json.loads((folder / spec["case"] / "result.json").read_bytes())
            report["rest_plan"] = check_rest(
                model, json.loads(plan.read_bytes()), science
            )
        if guided:
            assert match_datums(model) < 1e-6
            shapes = shape_check(model)
            assert shapes == spec["elastic_preflight"]
            accepted = accepted and shapes["accepted"]
            report["relaxed_stand"] = shapes["wire_fixture_bounds"]["camera-stand"]
            # Detect a shifted mechanism even when the two grip centers still match.
            model.site("cabinet-lead-2-0-1").pos[2] += 0.001
            try:
                match_datums(model)
            except ValueError:
                report["shifted_midpoint_rejected"] = True
            else:
                raise AssertionError("registration accepted a 1 mm shift")
        if spec["state"] == "acquired":
            assert accepted and cfg["cabinet_survey"]["compiled"] == refined["compiled"]
            if guided:
                assert cfg["elastic_survey"] == shapes
        else:
            assert spec["state"] == "installation refused" and not accepted
            assert "capture" not in spec and not (folder / spec["case"]).exists()
    finally:
        INSTALLATION.reset(token)
    if accepted:
        verify_run(
            folder,
            LEADS,
            cls,
            sources,
            clearances,
            "cabinet",
            case_name=spec["case"],
            closeout_analysis=closeout_analysis,
            expected_fault=expected_fault,
        )
    report["accepted"] = bool(accepted)
    (folder / "installation-replay.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path")
    run(p.parse_args().path)
