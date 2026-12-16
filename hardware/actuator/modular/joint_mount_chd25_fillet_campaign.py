"""Independently reanalyze the live-agent missions and refine their clearance samples."""

from hashlib import sha256
import json
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_fillet_fit import OUT, DEST, native
from joint_mount_chd25_fillet_review import check_poses
from joint_mount_chd25_four_knob_review import review

CASES = {
    "installed-mission": "verified",
    "installed-dim": "verified",
    "installed-reverse": "verified",
    "installed-jam": "hold",
    "installed-disconnected": "hold",
}


def run():
    schedule_file = OUT / "installed-selection.json"
    digest = sha256(schedule_file.read_bytes()).hexdigest()
    selected = json.loads(schedule_file.read_bytes())["rows"]
    fixture = json.loads((DEST / "fixture-bounds.json").read_bytes())
    docs = {}
    # Recheck each distinct measured joint vector at a finer curve resolution.
    all_poses = []
    for folder, expected in CASES.items():
        case = OUT / folder
        mission = json.loads((case / "mission.json").read_bytes())
        summary = review(case)
        assert summary == json.loads((case / "review.json").read_bytes())
        assert summary["system"] == expected
        harness = mission["rounded_harness"]
        assert (
            harness["selection_sha256"] == digest
            and harness["schedule"]["rows"] == selected
        )
        assert summary["independent_pass"] == (expected == "verified")
        poses = [
            r["pose_deg"] for m in harness["motions"] for r in m["geometry_samples"]
        ]
        all_poses.extend(poses)
        docs[folder] = dict(
            system=summary["system"],
            agent=summary["agent"],
            model=mission["model"],
            decisions=summary["provider_decisions"],
            moves=summary["leased_moves"],
            frames=summary["png_count"],
            readers=summary["native_witness_count"],
            strokes=summary["transmitted_strokes"],
            private_twin_samples=summary["rounded_harness"]["private_twin_samples"],
            checked_poses=len(poses),
            mission_sha256=summary["mission_sha256"],
        )
    unique = np.unique(np.array(all_poses), axis=0)
    keys = ("jacket_lower_mm", "fixture_lower_mm", "body_envelope_lower_mm")
    minimum = {k: float("inf") for k in keys}
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        for start in range(0, len(unique), 48):
            r = check_poses(selected, unique[start : start + 48], 48, fn, fixture)
            for key in keys:
                minimum[key] = min(minimum[key], min(w[key] for w in r))
    assert min(minimum.values()) > 0, minimum
    result = dict(
        selection_sha256=digest,
        cases=docs,
        distinct_attained_poses=len(unique),
        finer_clearance_intervals_per_piece=48,
        minimum_replayed_bounds_mm=minimum,
        total_leased_moves=sum(s["moves"] for s in docs.values()),
        total_frames=sum(s["frames"] for s in docs.values()),
    )
    (OUT / "five-mission-review.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result["total_leased_moves"], result["total_frames"], len(unique), minimum)


if __name__ == "__main__":
    run()
