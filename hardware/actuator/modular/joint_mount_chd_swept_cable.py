"""Clearance of a changing four-arc cable against every recorded load-side sample."""

import json
from collections import defaultdict

import numpy as np

from joint_mount_chd_cable_spans import BASE, CLAMP, DEFAULT_RADIUS, JACKET_MM, OUT
from joint_mount_chd_distal_cable import SELECTED, distal_frame, geometry, local_tip
from kit import EXITS, Layout, transform

DEST = OUT / "motion"
SLICES = 12
BLOCK = 32


def rz(angle):
    out = np.broadcast_to(np.eye(4), (len(angle), 4, 4)).copy()
    out[:, 0, 0] = out[:, 1, 1] = np.cos(angle)
    out[:, 0, 1] = -np.sin(angle)
    out[:, 1, 0] = np.sin(angle)
    return out


def envelopes(q, slices=SLICES):
    """Each ball contains the complete swept jacket over its circular subarc."""
    frame = distal_frame()
    g = geometry(frame, q)
    fraction = (np.arange(slices) + 0.5) / slices
    a, b = np.deg2rad([SELECTED.source_angle, SELECTED.target_angle])
    front = np.array([local_tip(t, 75, 1) for t in a * fraction])
    rear = np.array([local_tip(t, 57, -1) for t in b * (1 - fraction)])
    dest = rz(q) @ frame @ transform(roll_z=90 * SELECTED.clock)

    def circular(start, tangent, definition):
        radius, theta, normal = definition
        t = theta[:, None, None] * fraction[None, :, None]
        center = start[:, None, :] + radius[:, None, None] * (
            np.sin(t) * np.broadcast_to(tangent, start.shape)[:, None, :]
            + (1 - np.cos(t)) * normal[:, None, :]
        )
        return center, radius * theta

    A = np.broadcast_to(local_tip(a, 75, 1), g["chord"].shape)
    B = A + g["chord"]
    first, first_len = circular(A, g["start"], g["a"])
    second, second_len = circular(B, -g["end"], g["b"])
    points = np.stack(
        [
            np.broadcast_to(front, first.shape),
            first,
            second[:, ::-1],
            rear @ dest[:, :3, :3].transpose(0, 2, 1) + dest[:, None, :3, 3],
        ],
        axis=1,
    )
    length = np.stack(
        np.broadcast_arrays(
            a * DEFAULT_RADIUS, first_len, second_len, b * DEFAULT_RADIUS
        ),
        axis=1,
    )
    # A point on the subarc is at most half its arclength from its midpoint.
    return points.reshape(len(q), -1, 3), length / (2 * slices) + JACKET_MM / 2


def chain(layout, q):
    base = np.broadcast_to(np.eye(4), (len(q), 4, 4))
    frames = {}
    k = 0
    for i, (kind, clock) in enumerate(layout.modules):
        f = base @ transform(roll_z=90 * clock)
        frames[f"{i}-fixed"] = f
        base = f @ EXITS[kind]
        if kind == "joint":
            spin = rz(q[:, k])
            frames[f"{i}-output"] = f @ spin
            base = base @ spin
            k += 1
    frames[f"{len(layout.modules)}-fixed"] = base
    return frames


def local_boxes(points, radius, source, target, block):
    # Transform the cable into the solid's own stationary coordinate system.
    # The time-block AABB encloses all the computed material midpoints.
    rot = target[:, :3, :3].transpose(0, 2, 1)
    axes = rot @ source[:, :3, :3]
    delta = (rot @ (source[:, :3, 3] - target[:, :3, 3])[:, :, None])[:, :, 0]
    pp = points @ axes.transpose(0, 2, 1) + delta[:, None, :]
    pp = pp.reshape(-1, block, points.shape[1], 3)
    largest = radius.reshape(-1, block, 4).max(axis=1)
    return (
        pp.min(axis=1),
        pp.max(axis=1),
        np.repeat(largest, points.shape[1] // 4, axis=1),
    )


def box_distance(low, high, obs_low, obs_high):
    gaps = np.maximum(np.maximum(obs_low - high, low - obs_high), 0)
    return np.sqrt(np.sum(gaps * gaps, axis=-1))


def boxes_from_scene():
    from joint_mount_chd_clamp_motion import (
        DATA,
        LAYOUT,
        CandidateLayout,
        INSTALLATION,
        candidate_scene,
        read,
        setup,
    )
    import mujoco

    mount = setup(True)
    mount.clocks = (0, 0, 0, 90 * SELECTED.clock)
    token = INSTALLATION.set(mount)
    try:
        xml, _ = candidate_scene(
            CandidateLayout.read(LAYOUT),
            read(DATA / "result.json")["station_angles_deg"],
        )
    finally:
        INSTALLATION.reset(token)
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    items = fixture_boxes(m, d)
    assert len(items) == 24
    return items


def fixture_boxes(m, d):
    import mujoco

    items = []
    for i in np.flatnonzero(m.geom_bodyid == 0):
        kind = mujoco.mjtGeom(m.geom_type[i]).name
        size = m.geom_size[i] * 1000
        axes = d.geom_xmat[i].reshape(3, 3)
        center = d.geom_xpos[i] * 1000
        if kind == "mjGEOM_PLANE":
            np.testing.assert_allclose(axes[:, 2], [0, 0, 1], atol=1e-10)
            assert center[2] == 0
            continue
        if kind == "mjGEOM_CYLINDER":
            size = np.array([size[0], size[0], size[1]])
        elif kind != "mjGEOM_BOX":
            raise ValueError(f"unhandled fixture geometry {kind}")
        items.append(
            dict(
                name=m.geom(i).name,
                center=center.tolist(),
                axes=axes.tolist(),
                half=size.tolist(),
                native_kind=kind,
            )
        )
    return items


def fixture_bound(low, high, bound, obj):
    axes = np.asarray(obj["axes"])
    center = ((low + high) / 2 - np.asarray(obj["center"])) @ axes
    half = (high - low) / 2 @ abs(axes)
    return (
        box_distance(
            center - half,
            center + half,
            -np.asarray(obj["half"]),
            np.asarray(obj["half"]),
        )
        - bound
    )


def run():
    layout = Layout.read(BASE / "layout.json")
    records = json.loads((CLAMP / "bench-motion/records.json").read_bytes())["segments"]
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    unique, idx = np.unique(q[:, 2], return_inverse=True)
    cloud, radii = envelopes(unique)
    parts = defaultdict(list)
    for obj in json.loads((DEST / "body-bounds.json").read_bytes()):
        parts[obj["group"]].append(obj)
    fixtures = boxes_from_scene()
    (DEST / "fixture-envelopes.json").write_text(json.dumps(fixtures, indent=2) + "\n")
    # Repeat only the last sample to pad short segments. Each block stays in
    # one nominal move or one particular delayed-stop trajectory.
    blocks = []
    for r in records:
        ticks = np.arange(r["offset"], r["offset"] + r["samples"])
        blocks.extend(
            np.pad(ticks, (0, (-len(ticks)) % BLOCK), mode="edge").reshape(-1, BLOCK)
        )
    blocks = np.array(blocks)
    worst = {}
    near = defaultdict(list)

    def remember(key, values, ticks):
        i, k = np.unravel_index(np.argmin(values), values.shape)
        v = float(values[i, k])
        if key not in worst or v < worst[key]["lower_mm"]:
            worst[key] = dict(
                lower_mm=v,
                first_tick=int(ticks[i, 0]),
                last_tick=int(ticks[i, -1]),
                slice=int(k),
            )

    for pos in range(0, len(blocks), 128):
        ticks = blocks[pos : pos + 128]
        flat = ticks.ravel()
        frames = chain(layout, q[flat])
        source = frames["8-fixed"]
        pts = cloud[idx[flat]]
        rr = radii[idx[flat]]
        world = np.broadcast_to(np.eye(4), source.shape)
        low, high, bound = local_boxes(pts, rr, source, world, BLOCK)
        remember("fixture/table", low[:, :, 2] - bound, ticks)
        for obj in fixtures:
            # Transform the world AABB to an enclosing AABB in fixture coordinates.
            d = fixture_bound(low, high, bound, obj)
            remember("fixture/" + obj["name"], d, ticks)
        for group, objects in parts.items():
            low, high, bound = local_boxes(pts, rr, source, frames[group], BLOCK)
            minimum = np.min([o["low"] for o in objects], axis=0)
            maximum = np.max([o["high"] for o in objects], axis=0)
            coarse = box_distance(low, high, minimum, maximum) - bound
            active = coarse.min(axis=1) <= 25
            if np.any(~active):
                remember(
                    "arm/" + group + "/group-envelope", coarse[~active], ticks[~active]
                )
            if not np.any(active):
                continue
            lo, hi, rad, t = low[active], high[active], bound[active], ticks[active]
            for o in objects:
                raw = box_distance(lo, hi, o["low"], o["high"]) - rad
                # These two rigid exit curves are measured exactly against their
                # mating stator's clamp by the native verifier.
                if o["name"].startswith("clamp-8-"):
                    raw[:, :SLICES] = np.inf
                if o["name"].startswith("clamp-10-"):
                    raw[:, -SLICES:] = np.inf
                key = group + "/" + o["name"]
                remember("arm/" + key, raw, t)
                hits = np.argwhere(raw <= 8)
                if len(hits):
                    row, col = hits.T
                    near[key].append(
                        np.column_stack(
                            (
                                t[row, 0],
                                t[row, -1],
                                col,
                                lo[row, col],
                                hi[row, col],
                                rad[row, col],
                            )
                        )
                    )
    np.savez_compressed(
        DEST / "narrow-queries.npz", **{k: np.concatenate(v) for k, v in near.items()}
    )
    summary = dict(
        samples=len(q),
        blocks=len(blocks),
        block_ticks=BLOCK,
        slices_per_arc=SLICES,
        native_parts=sum(map(len, parts.values())),
        native_refinement_threshold_mm=8,
        modes={
            mode: sum(r["samples"] for r in records if r["mode"] == mode)
            for mode in sorted({r["mode"] for r in records})
        },
        bounds=worst,
        narrow_pairs={k: sum(map(len, v)) for k, v in near.items()},
    )
    (DEST / "motion-clearance.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    run()
