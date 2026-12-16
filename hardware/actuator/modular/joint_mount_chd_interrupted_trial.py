"""Exercise workcell interruption handling after a real model decision and camera burst."""

import asyncio
from functools import partial

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_force_live import model_digest
from joint_mount_chd_strip_audit import ROOT, read, receipt
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import replay


class InjectedInterruption(RuntimeError):
    pass


class InterruptedInspection(ImageInspection):
    async def focus(self, positions, stage):
        raise InjectedInterruption(
            "workcell interruption entering the first focus survey"
        )


async def run():
    name = "retained-first-decision"
    checkpoint = model_digest()
    try:
        await selected_inspection(
            "liu-row-8",
            name,
            lambda _: partial(InterruptedInspection, confirm_axes=True),
            reference_field="zeiss-fs000",
        )
    except* InjectedInterruption:
        pass
    assert model_digest() == checkpoint
    audit(ROOT / name, checkpoint)


def audit(folder, checkpoint):
    result = read(folder / "interrupted.json")
    assert (
        result["status"] == "interrupted"
        and result["error_type"] == "InjectedInterruption"
    )
    assert (
        not (folder / "result.json").exists()
        and all(
            m["phase"] == "park" and m["state"] == "completed"
            for m in result["arm_moves"]
        )
        and not result["motion_bursts"]
    )
    assert all(c["name"] in ("read_dials", "stream_frames") for c in result["calls"])
    (t,) = result["trace"]
    assert (
        t["provider"] == "ollama" and receipt(t["reply"])["result_id"] == t["result_id"]
    )
    data = replay(folder, result)
    assert data["positions"] == 3 and data["during_motion"] == 0
    write_json(folder / "replay.json", data)
    write_json(
        folder / "interruption-audit.json",
        dict(
            checkpoint=checkpoint,
            decision=t["action"],
            model_result_id=t["result_id"],
            replayed_frames=3,
            arm_operations=len(result["arm_moves"]),
            knob_turns=0,
            status=result["status"],
        ),
    )


if __name__ == "__main__":
    asyncio.run(run())
