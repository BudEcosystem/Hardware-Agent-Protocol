"""Select the fewest distal links for a 55.3 degree imaging correction at each torsion rating."""

import json
from dataclasses import replace

import mujoco
import numpy as np

from kit import Layout, ROOT
from twin import Twin

DEST = ROOT / "generated/guided-elbow"
CASES = ("360", "270", "270-1link", "180", "180-1link", "180-2link")


def main():
    original = json.loads((DEST / "motion.json").read_text())["360"]["hms"]
    base = Layout.read(ROOT / "layouts/guided-camera/six-axis-360.json")
    old_sim = Twin(base)
    old = old_sim.state(original["target_deg"]).site("tcp")
    xyz = (1000 * old.xpos).tolist()
    orientation = np.empty(4)
    mujoco.mju_mat2Quat(orientation, old.xmat.ravel())
    results = []
    for case in CASES:
        layout = Layout.read(ROOT / f"layouts/guided-camera/six-axis-{case}.json")
        sim = Twin(layout)
        home = [0.0] * 6
        state = sim.held_state(home)
        wrench = Twin(layout, tool_force_n=original["force_n"])
        stationary = wrench.held_state(home)
        try:
            measured = sim.move(home, [0] * 5 + [55.3])
            optical = dict(final_deg=np.degrees(measured.qpos).tolist(), completed=True)
        except ValueError as exc:
            optical = dict(completed=False, refusal=str(exc))
        # Request the same world flange pose as the baseline. Use the historical solution as the IK seed.
        try:
            q = wrench.solve_flange(original["target_deg"], xyz, orientation)
            reached = wrench.move(home, q)
            approach = dict(
                completed=True,
                error_mm=float(np.linalg.norm(1000 * reached.site("tcp").xpos - xyz)),
            )
        except ValueError as exc:
            approach = dict(completed=False, refusal=str(exc))
        results.append(
            dict(
                installation=case,
                identity=layout.identity,
                joints=layout.axes,
                links=sum(p == "link" for p, _ in layout.modules),
                mass_kg=float(sim.model.body_mass.sum()),
                home_flange_mm=(1000 * state.site("tcp").xpos).tolist(),
                home_peak_hold_nm_with_test_force=float(max(abs(stationary.ctrl))),
                distal_twist_budget_deg=sim.camera_cable.budgets[-1],
                optical_move=optical,
                original_world_target_10n=approach,
            )
        )
    assert [row["optical_move"]["completed"] for row in results] == [
        True,
        False,
        True,
        False,
        False,
        True,
    ]
    # Weigh the known carrier + clamp and test two explicit combined-tool sizing cases.
    # The real optics and a fastened tool still need their full inertial and collision models.
    hardware = json.loads(
        (ROOT / "generated/camera-wrist/cad-readback.json").read_text()
    )
    carrier = (
        hardware["terminal_machined_and_liner_mass_kg"]
        + hardware["terminal_screw_envelope_mass_kg"]
    )
    sizing = []
    for case in ("360", "180-2link"):
        layout = Layout.read(ROOT / f"layouts/guided-camera/six-axis-{case}.json")
        for kg, offset in ((0.35, 70), (0.40, 90)):
            design = replace(layout, payload_kg=kg, payload_offset_mm=offset)
            test = Twin(
                design, tool_force_n=original["force_n"] if case == "360" else None
            )
            goal = original["target_deg"] if case == "360" else [0] * 5 + [55.3]
            try:
                end = test.move([0] * 6, goal)
                test.move(np.degrees(end.qpos).tolist(), [0] * 6)
                outcome = dict(
                    completed=True, observed_deg=np.degrees(end.qpos).tolist()
                )
            except ValueError as exc:
                outcome = dict(completed=False, refusal=str(exc))
            sizing.append(
                dict(
                    case=case,
                    layout_id=design.identity,
                    total_payload_kg=kg,
                    assumed_center_mm=offset,
                    allowance_after_carrier_and_90g_camera_kg=kg - carrier - 0.09,
                    applied_force_n=test.tool_force_n.tolist(),
                    round_trip=outcome,
                )
            )
    (DEST / "camera-payload-screen.json").write_text(
        json.dumps(sizing, indent=2) + "\n"
    )
    (DEST / "arrangements.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
