"""Check the six proposed CAN grips and their rigid 100 mm exit bends at seated focus."""

import json
from hashlib import sha256
import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd25_can_grip import OUT, OD, CAN_SPLIT, Z0, Z1
from joint_mount_chd25_power_spans import DEST, LAYOUT
from joint_mount_chd_installed_fasteners import nearby, parts, intersects
from kit import transform


def quarter(z, sign):
    def v(a):
        return cq.Vector(
            0, CAN_SPLIT + 100 * (1 - np.cos(a)), z + sign * 100 * np.sin(a)
        )

    wire = cq.Wire.assembleEdges(
        [cq.Edge.makeThreePointArc(v(0), v(np.pi / 4), v(np.pi / 2))]
    )
    return cq.Solid.sweep(
        cq.Wire.makeCircle(OD / 2, wire.startPoint(), wire.tangentAt(0)), [], wire
    )


def run(out=OUT):
    dc = DEST / "rounded-routes"
    path = dc / "installed-selection-fit.step"
    installed = {k: v[0] for k, v in parts(path).items()}
    assert len(installed) == 481
    existing = list(installed)
    bounds = {k: s.BoundingBox() for k, s in installed.items()}
    q = json.loads(
        (
            DEST.parent / "pickup/four-knob-mission/seated-focus-placement.json"
        ).read_bytes()
    )["joint_deg"]
    frames = LAYOUT.frames(q)[0][::2]
    grip = {
        k: v[0]
        for k, v in parts(OUT / "single-can-grip.step").items()
        if k != "nominal-cable-gauge"
    }
    assert len(grip) == 12
    mounting = json.loads((out / "grip-replay.json").read_bytes())
    selected = {
        (r["joint"], r["direction"]): r["yaw_about_grip_axis_deg"]
        for r in mounting.get("bends", [])
    }
    add = {}
    hits = []
    for row in mounting["placements"]:
        j = row["joint"]
        loc = location(
            frames[j - 1] @ transform(z=row["shift_z_mm"], roll_z=row["clock_deg"])
        )
        for k, shape in grip.items():
            name = f"CAN-J{j}-{k}"
            part = shape.moved(loc)
            box = part.BoundingBox()
            for ref in existing:
                if nearby(box, bounds[ref]):
                    vol = intersects(part, installed[ref])
                    if vol > 1e-5:
                        hits.append([name, ref, vol])
            add[name] = part
            bounds[name] = box
        existing.extend(f"CAN-J{j}-{k}" for k in grip)
        installed.update(add)
    exits = []
    for row in mounting["placements"]:
        j = row["joint"]
        loc = location(
            frames[j - 1] @ transform(z=row["shift_z_mm"], roll_z=row["clock_deg"])
        )
        for direction, z, sign in (("outward", Z1, 1), ("inward", Z0, -1)):
            if (j == 6 and sign == 1) or (j == 1 and sign == -1):
                continue
            name = f"CAN-J{j}-{direction}-bend"
            best_volume = float("inf")
            base = quarter(z, sign)
            coarse = (0, 45, -45, 90, -90, 135, -135, 180)
            fine = [angle for angle in range(-175, 180, 5) if angle not in coarse]
            for yaw in [selected[j, direction]] if selected else (*coarse, *fine):
                part = base.rotate((0, CAN_SPLIT, 0), (0, CAN_SPLIT, 1), yaw).moved(loc)
                box = part.BoundingBox()
                collisions = []
                for ref in existing:
                    if nearby(box, bounds[ref]):
                        volume = intersects(part, installed[ref])
                        if volume > 1e-5:
                            collisions.append([name, ref, volume])
                total = sum(v for _, _, v in collisions)
                if total < best_volume:
                    best_volume = total
                    chosen = yaw, part, collisions
                if not collisions:
                    break
            yaw, part, coll = chosen
            exits.append(
                dict(joint=j, direction=direction, yaw_about_grip_axis_deg=yaw)
            )
            hits.extend(coll)
            installed[name] = add[name] = part
            bounds[name] = part.BoundingBox()
            existing.append(name)
    assembly = cq.Assembly()
    for name, s in add.items():
        assembly.add(
            s,
            name=name,
            color=cq.Color("blue") if name.endswith("bend") else cq.Color("gray"),
        )
    assembly.export(str(out / "six-grips-and-ten-exits-overlay.step"))
    report = dict(
        source_step_sha256=sha256(path.read_bytes()).hexdigest(),
        pose_deg=q,
        original_solids=481,
        added_grip_parts=72,
        exit_quarter_arcs=10,
        exit_centerline_radius_mm=100,
        bends=exits,
        intersections_mm3=hits,
        overlay="Same focus-position coordinates as installed-selection-fit.step. Straight connector tails and the central length of the five moving spans remain open.",
    )
    (out / "focus-fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    run(parser.parse_args().out)
