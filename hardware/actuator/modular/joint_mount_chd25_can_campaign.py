"""Check independent microscope measurements, live receipts and the installed routing identity."""

import json
from hashlib import sha256
from joint_mount_chd25_four_knob_review import review
from joint_mount_chd25_can_spans import WORK, DATA


def run():
    outputs = {}
    installed = None
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    routes = json.loads((WORK / "full-span-design.json").read_bytes())["rows"]
    grips = json.loads((WORK / "grip-replay.json").read_bytes())["placements"]
    selected = [{k: r[k] for k in ("joint", "clock_deg", "shift_z_mm")} for r in grips]
    for label, expect in (
        ("original", "verified"),
        ("dim", "verified"),
        ("reverse", "verified"),
        ("jam", "hold"),
        ("disconnected", "hold"),
    ):
        folder = WORK / f"live-{label}"
        mission = json.loads((folder / "mission.json").read_bytes())
        r = review(folder)
        assert r == json.loads((folder / "review.json").read_bytes())
        assert mission["rounded_harness"]["schedule"]["rows"] == dc
        can = mission["rounded_harness"]["schedule"]["can_harness"]
        assert (can["rows"], can["placements"], can["radius_mm"], can["jacket_mm"]) == (
            routes,
            selected,
            100.0,
            9.5,
        )
        if installed is None:
            installed = r["rounded_harness"]["assembly"]
        assert installed == r["rounded_harness"]["assembly"]
        assert r["independent_pass"] == (expect == "verified") and r["system"] == expect
        report = r["rounded_harness"]
        assert min(report["minimum_clearance_bounds_mm"].values()) > 0
        outputs[label] = dict(
            expected=expect,
            system=r["system"],
            agent=r["agent"],
            model=mission["model"],
            decisions=r["provider_decisions"],
            moves=r["leased_moves"],
            images=r["png_count"],
            shaft_reads=r["native_witness_count"],
            strokes=r["transmitted_strokes"],
            checked_samples=report["geometry_samples"],
            private_twin_samples=report["private_twin_samples"],
            lower_bounds_mm=report["minimum_clearance_bounds_mm"],
            source_sha256=sha256((folder / "mission.json").read_bytes()).hexdigest(),
        )
    data = dict(
        assembly=installed,
        cases=outputs,
        totals={
            k: sum(v[k] for v in outputs.values())
            for k in (
                "decisions",
                "moves",
                "images",
                "shaft_reads",
                "strokes",
                "checked_samples",
                "private_twin_samples",
            )
        },
    )
    (WORK / "live-campaign.json").write_text(json.dumps(data, indent=2) + "\n")
    print(data["totals"])


if __name__ == "__main__":
    run()
