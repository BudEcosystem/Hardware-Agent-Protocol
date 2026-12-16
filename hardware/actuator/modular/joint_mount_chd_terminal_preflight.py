"""Apply a named jacket profile before the guided digital microscope work order."""

import argparse
import asyncio
import json
from pathlib import Path
from joint_mount_chd_terminal_tray import GUIDED, LAPP_0029610, archived_spans, qualify


async def run(name, height, profile, acquire=None):
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("expected a work order directory name")
    state = qualify(profile, archived_spans())
    if state["accepted"]:
        if acquire is None:
            from joint_mount_chd_cabinet_guided_inspection import run as acquire
        await acquire(name, height)
    else:
        (GUIDED / name).mkdir(exist_ok=False)
    receipt = dict(
        outcome="submitted to guided inspection"
        if state["accepted"]
        else "installation refused before acquisition",
        cable=state,
    )
    (GUIDED / name / "cable-preflight.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("height_mm", type=float)
    args = parser.parse_args()
    asyncio.run(run(args.name, args.height_mm, LAPP_0029610))
