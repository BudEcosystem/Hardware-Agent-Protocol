"""Refine conservative arm boxes against native solids and certify pose-invariant clamp exits."""

import json
import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd_middle_cable import (
    CLAMP,
    DEST,
    JACKET_MM,
    LEADS,
    geometry,
    relative_frame,
    sections,
)
from joint_mount_chd_swept_native import refine
from joint_mount_chd_swept_stock import stock
from kit import transform


def mouth(lead, clamp):
    bends = sections(lead, geometry(np.array([0.0]), lead), np.array([0.0, 0.5, 1.0]))[
        0
    ]
    gaps = []
    for bend, frame in [
        (bends[0], transform(roll_z=90 * lead.source_clock)),
        (bends[3], relative_frame()),
    ]:
        edge = cq.Edge.makeThreePointArc(*(cq.Vector(*p) for p in bend))
        wire = cq.Solid.sweep(
            cq.Wire.makeCircle(JACKET_MM / 2, edge.startPoint(), edge.tangentAt(0)),
            [],
            edge,
        )
        gaps.append(wire.distance(clamp.moved(location(frame))))
    return gaps


def target_plate_enclosure(lead, plate):
    """Check exact circular reference edges, bounding changes in every recorded shape."""
    from joint_mount_chd_middle_clearance import section_slice

    q = np.unique(np.load(CLAMP / "bench-motion/traces.npz")["q"][:, 1])
    g = geometry(q, lead)
    cuts = np.r_[0, np.flatnonzero(np.diff(np.floor(np.rad2deg(q) / 0.30))) + 1, len(q)]
    div = 48
    best = np.inf
    closest = {}
    for a, b in zip(cuts[:-1], cuts[1:]):
        sample = section_slice(g, slice(a, b))
        curves = sections(lead, sample, np.linspace(0, 1, div + 1))
        f = sample["F"]
        curves = (curves - f[:, None, None, :3, 3]) @ f[:, None, :3, :3]
        drift = np.linalg.norm(curves - curves[0], axis=-1).max(axis=(0, 2))
        ar = np.stack(
            np.broadcast_arrays(50.4, sample["a"][0], sample["b"][0], 50.4), axis=1
        )
        sag = (2 * ar * np.sin(sample["lengths"] / (4 * div * ar)) ** 2).max(axis=0)
        for j, curve in enumerate(curves[0]):
            edge = cq.Edge.makeThreePointArc(
                *(cq.Vector(*pt) for pt in curve[[0, div // 2, -1]])
            )
            dist = edge.distance(plate)
            lower = dist - JACKET_MM / 2 - drift[j] - 2 * sag[j]
            if lower < best:
                best = float(lower)
                closest = dict(
                    angles_deg=np.rad2deg(q[[a, b - 1]]).tolist(),
                    arc=j,
                    reference_center_distance_mm=dist,
                    endpoint_drift_mm=float(drift[j]),
                    sag_mm=float(sag[j]),
                )
    return dict(
        lower_mm=best, angle_bins=len(cuts) - 1, unique_angles=len(q), **closest
    )


def run():
    clamp = cq.importers.importStep(str(CLAMP / "clamp.step")).val()
    solids = {
        group + "/" + name: solid.moved(location(transform(roll_z=270)))
        if name.startswith("clamp-4-")
        else solid
        for group, name, solid in stock()
    }
    result = []
    for lead in LEADS:
        summary = json.loads((DEST / f"lane-{lead.lane}-bounds.json").read_bytes())
        with np.load(DEST / f"lane-{lead.lane}-queries.npz") as data:
            close = {
                key: refine(data[key], solids[key], spacing=0.5) for key in data.files
            }
        assert set(close) == set(summary["queries"])
        for key, value in close.items():
            if value["lower_mm"] <= 0 and key == "8-fixed/09-joint-rear-plate":
                tight = target_plate_enclosure(lead, solids[key])
                value["point_box_lower_mm"] = value["lower_mm"]
                value["arc_enclosure"] = tight
                value["lower_mm"] = tight["lower_mm"]
        arm = [
            (
                min(close[k]["lower_mm"], summary["threshold_mm"])
                if k in close
                else v["bound_mm"],
                k,
            )
            for k, v in summary["closest"].items()
            if not k.startswith("fixture/")
        ]
        fixture = min(
            (v["bound_mm"], k)
            for k, v in summary["closest"].items()
            if k.startswith("fixture/")
        )
        grips = mouth(lead, clamp)
        report = dict(
            lane=lead.lane,
            refinements=close,
            arm_bound_mm=min(arm)[0],
            limiting_arm=min(arm)[1],
            fixture_bound_mm=fixture[0],
            limiting_fixture=fixture[1],
            wrist_bound_mm=summary["wrist_bound_mm"],
            J2_J3_grip_clearance_mm=grips,
        )
        result.append(report)
    (DEST / "native-clearance.json").write_text(json.dumps(result, indent=2) + "\n")
    assert all(
        min(
            r["arm_bound_mm"],
            r["fixture_bound_mm"],
            r["wrist_bound_mm"],
            *r["J2_J3_grip_clearance_mm"],
        )
        > 0
        for r in result
    )


if __name__ == "__main__":
    run()
