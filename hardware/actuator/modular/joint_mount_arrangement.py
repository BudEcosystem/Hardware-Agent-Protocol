"""Check the revised joint in a second arrangement over MCP and in the exported pose."""

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
from kit import ROOT, Layout, POST_MOUNT, EXITS, transform
from seam_inventory import write_inventory

APPROACH = (6, -7, 10, 8, -9, 15)


def exercise(folder):
    from assembly_scan.fixture import Fixture
    from mcp_trial import exercise as motion, run_arm

    folder.mkdir(exist_ok=True, parents=True)
    layout = replace(
        Layout.read(ROOT / "layouts/six-axis.json"), joint_mount=POST_MOUNT
    )
    (folder / "layout.json").write_text(json.dumps(layout.to_spec(), indent=2) + "\n")
    write_inventory(layout, folder / "bom.csv")
    scan = Fixture(layout, folder / "assembly-scan")
    result = asyncio.run(
        run_arm(layout, motion, assembly_scan=scan.guard, holding_force_radius_n=10)
    )
    (folder / "mcp.json").write_text(json.dumps(result, indent=2) + "\n")


def readback(folder):
    import cadquery as cq
    from scipy.optimize import linear_sum_assignment
    from cad import elbow, clock_pin, location
    from joint_mount import produced_parts, moving_piece

    layout = Layout.read(folder / "layout.json")
    data = json.loads((folder / "mcp.json").read_text())
    if (
        layout.identity != data["assembly"]
        or not data["lease_acquired_by_bridge"]
        or data["position_error_mm"] >= 0.25
    ):
        raise ValueError("six-axis leased move did not match the selected build")
    joints = produced_parts()
    angles = iter(APPROACH)
    expected = []
    for (kind, _), T in zip(layout.modules, layout.frames(APPROACH)[0], strict=True):
        if kind == "elbow":
            parts = [(T, elbow()), (T, clock_pin().moved(location(EXITS["elbow"])))]
        else:
            moving = T @ transform(roll_z=next(angles))
            parts = [
                (moving if moving_piece(n) else T, s) for n, (s, _) in joints.items()
            ]
        for M, s in parts:
            point = M @ [*s.Center().toTuple(), 1]
            expected.append([*point[:3], s.Volume()])
    step = cq.importers.importStep(str(folder / "approach.step")).val()
    solids = step.Solids()
    actual = np.array([[*s.Center().toTuple(), s.Volume()] for s in solids])
    delta = np.array(expected)[:, None, :] - actual
    a, b = linear_sum_assignment(np.linalg.norm(delta, axis=2))
    if (
        len(a) != len(expected)
        or len(b) != len(solids)
        or not step.isValid()
        or abs(delta[a, b]).max() > 0.0001
    ):
        raise ValueError("placed six-axis STEP differs from the registered joint")
    (folder / "readback.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                pose_deg=APPROACH,
                solids=len(solids),
                max_center_error_mm=float(
                    np.linalg.norm(delta[a, b, :3], axis=1).max()
                ),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("motion", "readback"))
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    (exercise if a.mode == "motion" else readback)(a.folder)
