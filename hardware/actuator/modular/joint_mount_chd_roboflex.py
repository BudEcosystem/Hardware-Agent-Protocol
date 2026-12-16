"""Twist of the six fixed-length CHD power spans under clamp-to-clamp roll constraints."""

import csv
import json
import numpy as np
from joint_mount_chd_cable_spans import CLAMP, DEFAULT_RADIUS
from joint_mount_chd_terminal_tray import GUIDED, archived_spans, qualify
from joint_mount_chd_root_cable import LEADS as ROOT, geometry as root_geometry
from joint_mount_chd_middle_cable import LEADS as MIDDLE, geometry as middle_geometry
from joint_mount_chd_distal_cable import (
    SELECTED,
    geometry as wrist_geometry,
    distal_frame,
)
from joint_mount_chd_swept_cable import rz
from kit import transform

DEST = GUIDED / "roboflex-25469"
OD = 5.5
MASS = 0.048  # kg/m, catalog nominal
RATING = 360.0  # degrees per metre
Z = np.array([0.0, 0.0, 1.0])
X = np.array([1.0, 0.0, 0.0])
CABLE_PROFILE = dict(name="HELU 25469", fixed_min_mm=4 * OD, moving_min_mm=7.5 * OD)


def dot(a, b):
    return np.sum(a * b, axis=-1)


def plane_rotate(direction, axis, angle):
    """Rodrigues rotation around the normal of a circular arc."""
    angle = np.asarray(angle)[..., None]
    return (
        direction * np.cos(angle)
        + np.cross(axis, direction) * np.sin(angle)
        + axis * dot(axis, direction)[..., None] * (1 - np.cos(angle))
    )


def between(direction, t0, t1):
    """Transport between tangents on a circular end arc shorter than a half turn."""
    cross = np.cross(t0, t1)
    return (
        direction
        + np.cross(cross, direction)
        + np.cross(cross, np.cross(cross, direction)) / (1 + dot(t0, t1))[..., None]
    )


def geometry(j, lead, q):
    if j < 2:
        g = (root_geometry if j == 0 else middle_geometry)(q, lead)
        return g["S"], g["F"][:, :3, :3], g["u"], g["v"], g["a"], g["b"]
    frame = distal_frame()
    g = wrist_geometry(frame, q, lead)
    target = rz(q) @ frame @ transform(roll_z=90 * lead.clock)
    return np.eye(3), target[:, :3, :3], g["start"], g["end"], g["a"], g["b"]


def mismatch(j, lead, q):
    start, target, u, v, a, b = geometry(j, lead, q)
    # Both ends carry a radial witness mark along the local clamp's X axis.
    mark = between(start @ X, start @ Z, u)
    mark = plane_rotate(mark, np.cross(u, a[2]), a[1])
    # The rear central arc is defined backwards from its target clamp.
    mark = plane_rotate(mark, np.cross(v, b[2]), b[1])
    mark = between(mark, v, target[:, :, 2])
    assert np.allclose(dot(mark, target[:, :, 2]), 0, atol=1e-8)
    return np.arctan2(
        dot(target[:, :, 2], np.cross(mark, target[:, :, 0])),
        dot(mark, target[:, :, 0]),
    )


def screen(j, lead, angles):
    reference = np.deg2rad(15.0 if j == 0 else 0.0)
    q = np.unique(np.r_[reference, angles])
    phi = np.unwrap(
        np.concatenate(
            [
                mismatch(j, lead, chunk)
                for chunk in np.array_split(q, max(1, (len(q) + 11999) // 12000))
            ]
        )
    )
    phi = np.rad2deg(phi - phi[np.searchsorted(q, reference)])
    values = phi[np.searchsorted(q, angles)]
    if j < 2:
        free = lead.length
        ends = lead.departure + lead.arrival
    else:
        free = lead.cut_mm
        ends = lead.source_angle + lead.target_angle
    effective = (free - DEFAULT_RADIUS * np.deg2rad(ends)) / 1000
    worst = int(np.argmax(abs(values)))
    return dict(
        joint=j + 1,
        lane=lead.lane if j < 2 else 4,
        angles=len(angles),
        reference_joint_deg=float(np.rad2deg(reference)),
        worst_joint_deg=float(np.rad2deg(angles[worst])),
        twist_range_deg=[float(values.min()), float(values.max())],
        central_free_m=effective,
        peak_average_deg_m=float(abs(values[worst]) / effective),
        required_free_twist_length_mm=float(1000 * abs(values[worst]) / RATING),
        half_length_deg_m=float(2 * abs(values[worst]) / effective),
    )


def run():
    DEST.mkdir(parents=True, exist_ok=True)
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    spans = [
        screen(j, lead, np.unique(q[:, j]))
        for j, leads in enumerate([ROOT, MIDDLE, [SELECTED]])
        for lead in leads
    ]
    with (GUIDED / "branch-allocations.csv").open() as f:
        lengths = {
            r["branch"]: float(r["total_one_way_mm"]) / 1000 for r in csv.DictReader(f)
        }
    bend = qualify(CABLE_PROFILE, archived_spans())
    result = dict(
        catalog_url="https://shop.helu.com/id-en/helucontrol-roboflex-2001-m25463/25469",
        states=len(q),
        bend=bend,
        minimum_inside_surface_radius_mm=min(bend["moving_checks_mm"].values())
        - OD / 2,
        spans=spans,
        nominal_jacket_mm=OD,
        linear_mass_kg_m=MASS,
        one_way_allocation_m=lengths,
        allocated_cable_mass_kg=sum(lengths.values()) * MASS,
        allocation_mass_reduction_kg=sum(lengths.values()) * (0.060 - MASS),
        twist_average_screen=all(s["peak_average_deg_m"] <= RATING for s in spans),
    )
    (DEST / "motion.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
