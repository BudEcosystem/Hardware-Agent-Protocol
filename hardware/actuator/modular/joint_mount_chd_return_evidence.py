"""Export coarse-return shutters to the first-article worksheet and verify the matched cohorts."""

import csv
from datetime import datetime
from pathlib import Path
from os.path import relpath

from joint_mount_chd_bearing_audit import audit
from joint_mount_chd_fine_return_trial import FILE as FINE, frozen
from joint_mount_chd_identity_review import profile
from joint_mount_chd_optics_review import camera_video
from joint_mount_chd_return_bench import AXES, COLUMNS, ROLES, reduce_series
from joint_mount_chd_return_trial import DEST, FILE, registration
from joint_mount_chd_site_revisit import specification
from joint_mount_chd_strip_audit import ROOT, digest, read, receipt
from joint_mount_chd_tilt_bench import write_json


def worksheet(folder):
    live = read(folder / "result.json")
    shots = read(folder / "site-shutters.json")["bursts"]
    focus = [s for s in shots if s["stage"] == "survey"]
    later = [s for s in shots if s["stage"] == "survey_return"]
    if not later:
        return
    assert len(focus) == 8 and len(later) == 2
    calls = live["calls"]
    lookup = {
        c["result"][-1]["frame_id"]: i
        for i, c in enumerate(calls)
        if c["name"] == "stream_frames"
    }
    path = DEST / (folder.name + "-bench.csv")
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, COLUMNS)
        writer.writeheader()
        for role, s in zip(ROLES, focus + later, strict=True):
            idx = lookup[s["rows"][-1]["frame_id"]]
            before, after = [calls[j]["result"] for j in (idx - 1, idx + 1)]
            for i, f in enumerate(calls[idx]["result"], 1):
                file = folder / "frames" / (f["frame_id"] + ".png")
                writer.writerow(
                    dict(
                        role=role,
                        shutter=i,
                        file=relpath(file, DEST),
                        sha256=f["sha256"],
                        mark_x_px=s["xy"][0],
                        mark_y_px=s["xy"][1],
                        **{
                            a + "_" + side + "_deg": pose[a]
                            for a in AXES
                            for side, pose in (("before", before), ("after", after))
                        },
                    )
                )
    reduced = reduce_series(path, angle_error_deg=0.01, signal_error_dn=0.5)
    write_json(path.with_suffix(".json"), reduced)
    return reduced


def summarize():
    with (DEST / "bench-template.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, COLUMNS)
        writer.writeheader()
        writer.writerows(
            dict(role=role, shutter=i) for role in ROLES for i in (1, 2, 3)
        )
    rows = []
    identities = set()
    prospective = DEST / "heldout.json"
    assert (
        digest(prospective)
        == "794a34a72f122a9ae4695738483405537229f512ffa914734f3a2fd67d9531f7"
    )
    donors = {k: v["donor"] for k, v in read(prospective)["cases"].items()}
    for file, fn in (
        (FILE, registration),
        (FINE, frozen),
        (prospective, lambda: specification(donors)),
    ):
        data = read(file)
        assert {k: v for k, v in data.items() if k != "time"} == fn()
        if file != prospective:
            assert digest(file) == file.with_suffix(".sha256").read_text().strip()
        for n, spec in data["cases"].items():
            folder = ROOT / n
            live = read(folder / "result.json")
            profile(folder, spec["field"], "site-profile.json")
            cfg = read(folder / "site-profile.json")
            assert (
                data["mechanics"] == cfg["reference_mechanics_sha256"]
                and data["checkpoint"] == cfg["checkpoint"]
            )
            mech = read(folder / "bearing-audit.json")
            vis = read(folder / "visual-audit.json")
            assert live["passed"] == mech["inspection_passed"] == vis["passed"]
            assert live["answer"]["outcome"] == vis["outcome"] == mech["outcome"]
            assert all(
                digest(folder / f) == h for f, h in mech["source_sha256"].items()
            )
            for row in live["trace"]:
                uid = receipt(row["reply"])["result_id"]
                assert uid == row["result_id"] and uid not in identities
                assert datetime.fromisoformat(
                    row["reply"]["created_at"]
                ) > datetime.fromisoformat(data["time"])
                identities.add(uid)
            matched = worksheet(folder)
            b = (
                read(ROOT / spec["baseline"] / "visual-audit.json")
                if "baseline" in spec
                else None
            )
            if file == prospective:
                assert digest(folder / "revisit-enrollment.json") == digest(file)
                assert (
                    folder / "revisit-enrollment.sha256"
                ).read_text().strip() == digest(file)
            fit = live["answer"]["axial_fit"]
            rows.append(
                dict(
                    case=n,
                    field=spec["field"],
                    model=vis["model"],
                    outcome=vis["outcome"],
                    reason=vis["reason"],
                    passed=vis["passed"],
                    baseline=spec.get("baseline"),
                    baseline_passed=b["passed"] if b else None,
                    xy_px=vis["final_xy_error_px"],
                    z_sections=vis["final_z_error_sections"],
                    final_angle_error_deg=abs(
                        live["final_dials"]["focus"] - fit["center_deg"]
                    )
                    if fit
                    else None,
                    peak_dn=vis["final_peak_dn"],
                    frames=vis["frames"],
                    moving=mech["moving_frames"],
                    operations=mech["leased_operations"],
                    model_calls=len(live["trace"]),
                    socket_mm=mech["max_lateral_mm"],
                    coarse_return=matched,
                    fine_return=read(folder / "fine-position.json")
                    if file != FILE
                    else None,
                    files={p.name: digest(p) for p in folder.iterdir() if p.is_file()},
                )
            )
    write_json(DEST / "comparison.json", rows)
    return rows


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cases", nargs="*")
    cli.add_argument("--summary", action="store_true")
    args = cli.parse_args()
    for n in args.cases:
        folder = ROOT / n
        audit(n, expected_field=read(folder / "result.json")["transmission"]["field"])
        if not (folder / "visual-audit.json").exists():
            from joint_mount_chd_visual_audit import audit as visual

            visual(n, root=ROOT)
        camera_video(folder)
        worksheet(folder)
    if args.summary:
        summarize()
