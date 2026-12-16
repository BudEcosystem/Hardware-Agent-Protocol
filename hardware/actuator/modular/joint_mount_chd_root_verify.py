"""Verify legacy and refined J1 work orders, replaying the curved cable at 64 chords per arc."""

import argparse
import json
import numpy as np
from joint_mount_chd_middle_verify import clearances as downstream, verify_run
from joint_mount_chd_root_cable import DEST, LEADS, geometry
from joint_mount_chd_root_inspection import RootMount, SOURCES
from joint_mount_chd_root_fixture import refine_fixture
from joint_mount_chd_middle_clearance import section_slice


def clearances(q, mount):
    fixture = dict(
        center=[mount.stand_x_mm, mount.stand_y_mm, mount.stand_height_mm / 2],
        half=[6, 6, mount.stand_height_mm / 2],
        axes=np.eye(3),
    )
    out = downstream(q, mount)
    angles = np.unique(q[:, 0])
    for lead in LEADS:
        g = geometry(angles, lead)
        bound = np.inf
        for i in range(0, len(angles), 128):
            part = section_slice(g, slice(i, i + 128))
            gap, _, _ = refine_fixture(lead, part, fixture, slices=64)
            bound = min(bound, gap)
        out[f"root_{lead.lane}_mm"] = bound
    return out


def run(name):
    out = DEST / name
    sources = {p.name: p for p in SOURCES}
    spec = json.loads((out / "installation.json").read_bytes())
    if "joint_mount_chd_root_fixture.py" not in spec["sources"]:
        sources.pop("joint_mount_chd_root_fixture.py")
        sources["joint_mount_chd_root_inspection.py"] = DEST / "ball-guard.py"
    verify_run(
        out,
        LEADS,
        RootMount,
        sources,
        clearances,
        "J1-to-J2 channel",
        rejected_check=clearances,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name")
    run(cli.parse_args().name)
