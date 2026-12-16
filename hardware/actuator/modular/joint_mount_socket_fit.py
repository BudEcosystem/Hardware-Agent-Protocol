"""Intersect the deformed seated pickup with the manufacturing arbor at both end floats."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "generated/post-mount/positioning"


def placements(cache):
    from joint_mount_socket_trial import flexed_pose
    from joint_mount_motion import BUILD, episode
    from kit import Layout, transform
    from pickup_rack import radial, target, HEIGHT, LENGTH
    from twin import Twin

    layout = Layout.read(BUILD / "layout.json")
    sim = Twin(layout)
    fe = json.loads((HERE / "generated/stiffness.json").read_bytes())
    parts = {k: np.asarray(rows[-1]["compliance"]) for k, rows in fe["parts"].items()}
    src = episode("second", "bead")
    receipt = json.loads(src.read_bytes())
    prior = json.loads((OUT / "acceptance.json").read_bytes())["episodes"][
        "second-bead"
    ]
    archive = cache / "second-bead.npz"
    assert (
        sha256(archive.read_bytes()).hexdigest() == prior["trace_sha256"]
        and sha256(src.read_bytes()).hexdigest() == prior["source_sha256"]
    )
    cases = []
    with np.load(archive) as data:
        states, offsets = data["states"], data["offsets"]
    for move, i in zip(receipt["arm_moves"], offsets[1:], strict=True):
        mode, _, knob = move["phase"].partition(" ")
        if mode != "insert":
            continue
        q = states[i - 1, :4]
        angle = receipt["station_angles_deg"][knob]
        _, zero = layout.frames(target(angle, seated=True, roll=0))
        to_cad = transform(x=-LENGTH, z=HEIGHT, pitch=90) @ np.linalg.inv(zero)
        gravity = -sim.state(np.degrees(q)).qfrc_bias
        for name, axial, side in [
            ("unloaded", 0, 0),
            ("insertion", 10, 1),
            ("positive-side", 0, 10),
            ("negative-side", 0, -10),
        ]:
            x, R = flexed_pose(
                layout,
                q[None, :],
                parts,
                radial(angle),
                axial,
                side,
                0 if name == "unloaded" else 0.004,
                gravity[None, :],
            )
            T = np.eye(4)
            T[:3, :3] = R[0]
            T[:3, 3] = x[0]
            cases.append(
                dict(
                    operation=move["operation_id"],
                    knob=knob,
                    roll_deg=move["target"][-1],
                    load=name,
                    tool_to_station=(to_cad @ T).tolist(),
                )
            )
    (OUT / "socket-placements.json").write_text(json.dumps(cases, indent=2) + "\n")


def fit():
    import cadquery as cq
    from cad import location
    from pickup_dimensions import HEIGHT

    mech = HERE / "workcell/direct_access/mechanical"
    tool, shaft = [
        cq.importers.importStep(str(mech / f"{p}.step")).val()
        for p in ("pickup", "arbor")
    ]
    records = []
    for case in json.loads((OUT / "socket-placements.json").read_bytes()):
        socket = tool.moved(location(np.array(case["tool_to_station"])))
        rotated = shaft.rotate((0, 0, HEIGHT), (1, 0, HEIGHT), case["roll_deg"])
        for offset in (-0.15, 0, 0.15):
            solid = rotated.translate((offset, 0, 0))
            volume = socket.intersect(solid).Volume()
            records.append(
                dict(
                    knob=case["knob"],
                    operation=case["operation"],
                    load=case["load"],
                    end_float_mm=offset,
                    intersection_mm3=volume,
                    minimum_surface_distance_mm=socket.distance(solid),
                )
            )
    assert {r["knob"] for r in records} == {"light", "stage_x", "stage_y", "focus"}
    for r in records:
        assert (r["intersection_mm3"] > 1e-5) == (
            r["load"] in ("positive-side", "negative-side")
        )
    answer = dict(
        step_sha256={
            f: sha256((mech / f).read_bytes()).hexdigest()
            for f in ("pickup.step", "arbor.step")
        },
        cases=records,
    )
    (OUT / "socket-step-fit.json").write_text(json.dumps(answer, indent=2) + "\n")
    print(
        {
            k: (len(v), min(v), max(v))
            for k, v in (
                (k, [r["intersection_mm3"] for r in records if r["load"] == k])
                for k in {r["load"] for r in records}
            )
        }
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--poses", type=Path, metavar="MOTION_CACHE")
    a = p.parse_args()
    if a.poses:
        placements(a.poses)
    else:
        fit()
