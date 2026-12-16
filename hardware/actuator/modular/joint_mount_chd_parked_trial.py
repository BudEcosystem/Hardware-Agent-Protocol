"""Enroll matching and substituted fields before starting the integrated microscope."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
import numpy as np

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_lateral_trial import DEST, donor_patches
from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_parked_gate import ParkedRegisteredInspection, vector
from joint_mount_chd_registered_grid_trial import FILE as GRID
from joint_mount_chd_strip_audit import ROOT, digest, read, burst_for
from joint_mount_chd_tilt_bench import write_json

FILE = DEST / "parked-enrollment.json"
SOURCES = [
    "revisit-fs075",
    "revisit-ac180",
    "return-fw075",
    "return-ac155",
    "lateral-liu8",
    "field-transfer-liu-row-13-axes",
]
CASES = {"parked-liu8": "liu-row-8", "parked-swapped-liu13": "liu-row-13"}


def parked(folder):
    live = read(folder / "result.json")
    calls = live["calls"]
    first = next(i for i, c in enumerate(calls) if c["name"] == "stream_frames")
    assert all(c["name"] != "turn_knob" for c in calls[:first])
    fid = calls[first]["result"][-1]["frame_id"]
    frames, _ = burst_for(folder, live, fid)
    assert all(
        abs(v) <= 0.05 for v in live["transmission"]["exposure_dials"][fid].values()
    )
    return live["transmission"]["field"], dict(
        run=folder.name,
        files={f["frame_id"]: f["sha256"] for f in frames},
        result_sha256=digest(folder / "result.json"),
    )


def frozen():
    spec = specification({n: "native-grid/liu-row-8-pixel-claude" for n in CASES})
    assert (
        digest(GRID)
        == "0fb641bd9c331dc828756cbb2be02f52ac3099901f1fbcc5e4da09d082cac27e"
    )
    for n, v in spec["cases"].items():
        v["fixture_field"] = CASES[n]
    spec["controllers"].update(
        {
            n: digest(Path(__file__).with_name(n))
            for n in (
                "joint_mount_chd_registered_grid.py",
                "joint_mount_chd_parked_gate.py",
                "joint_mount_chd_parked_trial.py",
            )
        }
    )
    return dict(spec, gallery=dict(parked(ROOT / n) for n in SOURCES))


def templates(library):
    out = {}
    for label, entry in library.items():
        shots = []
        for fid, h in entry["files"].items():
            p = ROOT / entry["run"] / "frames" / (fid + ".png")
            assert digest(p) == h
            shots.append(decoded(p.read_bytes()))
        a = np.median(shots, axis=0)
        out[label] = [vector(a, x, y) for x in (-1, 0, 1) for y in (-1, 0, 1)]
    return out


async def run(name):
    data = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in data.items() if k != "time"} == frozen()
    task = data["cases"][name]
    folder, profile = await selected_inspection(
        task["fixture_field"],
        name,
        lambda limit: partial(
            ParkedRegisteredInspection,
            site=task["mark"],
            wrist_limit=limit,
            donor_images=donor_patches(task),
            required=task["field"],
            gallery=templates(data["gallery"]),
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *CASES])
    n = cli.parse_args().name
    if n == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(n))
