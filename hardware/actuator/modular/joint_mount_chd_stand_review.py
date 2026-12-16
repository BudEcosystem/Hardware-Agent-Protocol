"""Summarize the pinned microscope work orders and export the recorded camera stream."""

import json
from joint_mount_chd_swept_cable import DEST
from joint_mount_chd_clamped_microscope import CASE
from joint_mount_chd_optics_review import camera_video


def run():
    cases = {}
    ids = set()
    for name in (
        "tall",
        "short",
        "cable-strike",
        "cable-recovery",
        "pinned-strike",
        "compiled-strike",
    ):
        row = json.loads((DEST / name / "verified.json").read_bytes())
        receipts = set(row["model_result_ids"])
        assert receipts.isdisjoint(ids) and receipts
        ids.update(receipts)
        cases[name] = {
            k: row[k]
            for k in (
                "outcome",
                "operations",
                "images",
                "provider_replies",
                "committed_load_states",
                "stand_lower_mm",
            )
        }
        if row["outcome"] == "done":
            assert name in ("short", "cable-recovery")
            cases[name].update(
                moving_images=row["steps"]["moving_frames"],
                socket_offset_mm=row["loaded_socket_mm"],
                acknowledged_steps=row["steps"]["acknowledged_steps"],
                lowest_stop_mm=min(
                    a["stand_lower_mm"]
                    for a in row["hypothetical_powered_stops"].values()
                ),
            )
        else:
            assert name not in ("short", "cable-recovery")
            cases[name].update(
                rigid_stand_min_mm=row["rejected_rigid"]["minimum_mm"],
                endpoint=row["readback"]["net_arm_endpoint"],
                fault=row["fault"],
            )
    assert cases["tall"]["rigid_stand_min_mm"] < 3
    for name in ("cable-strike", "pinned-strike", "compiled-strike"):
        assert (
            cases[name]["rigid_stand_min_mm"] > 80
            and "cable clearance" in cases[name]["fault"]
        )
    assert json.loads((DEST / "pinned-strike/verified.json").read_bytes())[
        "live_stand_layer_digest_checked"
    ]
    assert json.loads((DEST / "compiled-strike/verified.json").read_bytes())[
        "live_compiled_mechanics_digest_checked"
    ]
    report = dict(
        cases=cases,
        provider_replies=len(ids),
        operations=sum(r["operations"] for r in cases.values()),
        images=sum(r["images"] for r in cases.values()),
    )
    (DEST / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n")
    camera_video(DEST / "cable-recovery" / CASE, output=DEST / "cable-recovery")


if __name__ == "__main__":
    run()
