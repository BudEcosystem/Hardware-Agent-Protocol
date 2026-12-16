"""Fit a fixed-length cable between two axial clamp ports using circular bends.

The tangent polygon has three fillets. Its middle vertex can slide radially in
a frame following half the relative joint rotation. This preserves cable length
while keeping the two clamp exits tangent to their bores.
"""

import numpy as np
from joint_mount_chd25_power_spans import OD, geometry, control_directions

R = 48.0
Z = np.array([0.0, 0.0, 1.0])


def ports(span, branch, clocks, q, exit_deg=90):
    g = geometry(span, *clocks, branch, q, exit_deg)
    source, target = g[-2:]
    left, right = control_directions(g)
    return (
        np.broadcast_to(source, target.shape),
        target,
        np.broadcast_to(left, target.shape),
        right,
    )


def rounded(vertices, radius=R):
    edges = np.diff(vertices, axis=-2)
    lengths = np.linalg.norm(edges, axis=-1)
    unit = edges / np.maximum(lengths[..., None], 1e-12)
    left, right = unit[..., :-1, :], unit[..., 1:, :]
    cosine = np.clip((left * right).sum(axis=-1), -1, 1)
    angle = np.arccos(cosine)
    take = radius * np.tan(angle / 2)
    straight = lengths.copy()
    straight[..., :-1] -= take
    straight[..., 1:] -= take
    total = straight.sum(axis=-1) + radius * angle.sum(axis=-1)
    return total, straight, unit, angle, take


def polygon(ports, radial, parameters, offset):
    start, end, source_dir, target_dir = ports
    h1, h2, middle_z = parameters
    source_corner = start + np.asarray(h1)[..., None] * source_dir
    target_corner = end + np.asarray(h2)[..., None] * target_dir
    mid = (
        (source_corner + target_corner) / 2
        + np.asarray(middle_z)[..., None] * Z
        + offset[..., None] * radial
    )
    return np.stack([start, source_corner, mid, target_corner, end], axis=-2)


def radial_direction(yaw, q):
    theta = np.radians(yaw + q / 2)
    return np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=-1)


def fixed_length(port, radial, parameters, length, iterations=32, radius=R):
    # Bracket on the outward branch. Feasibility and the final length residual
    # must both be checked; an invalid fillet can yield a spurious length.
    low = np.full(port[0].shape[:-1], 40.0)
    high = np.full_like(low, length)
    for _ in range(iterations):
        mid = (low + high) / 2
        total = rounded(polygon(port, radial, parameters, mid), radius)[0]
        low, high = (
            np.where(total < length, mid, low),
            np.where(total < length, high, mid),
        )
    return polygon(port, radial, parameters, (low + high) / 2)


def sample(vertices, n, radius=R):
    _, straight, directions, angles, takes = rounded(vertices, radius)
    bends = vertices[..., 1:-1, :]
    left, right = directions[..., :-1, :], directions[..., 1:, :]
    before = bends - takes[..., None] * left
    after = bends + takes[..., None] * right
    inward = right - np.cos(angles)[..., None] * left
    inward /= np.maximum(np.linalg.norm(inward, axis=-1, keepdims=True), 1e-12)
    t = np.linspace(0, 1, n + 1)[:, None]
    pts = []
    begin = vertices[..., 0, :]
    for k in range(3):
        entry = before[..., k, :]
        pts.append(begin[..., None, :] + (entry - begin)[..., None, :] * t[:-1])
        theta = angles[..., k, None, None] * t[:-1]
        pts.append(
            entry[..., None, :]
            + radius
            * (
                np.sin(theta) * left[..., k, None, :]
                + (1 - np.cos(theta)) * inward[..., k, None, :]
            )
        )
        begin = after[..., k, :]
    pts.append(begin[..., None, :] + (vertices[..., -1, :] - begin)[..., None, :] * t)
    cover = np.maximum(straight.max(axis=-1), radius * angles.max(axis=-1)) / (2 * n)
    return np.concatenate(pts, axis=-2), cover


def body_gap(world, frames, cover):
    gap = np.full(len(world), np.inf)
    for axis in range(6):
        f = frames[:, axis]
        local = (world - f[:, None, :3, 3]) @ f[:, :3, :3]
        rho = np.linalg.norm(local[..., :2], axis=-1)
        z = local[..., 2]
        for radius, z0, z1 in (
            (45, 32.2, 132),
            (76, 132, 139),
            (76, 0, 10),
            (48, 150, 160),
        ):
            d = np.hypot(
                np.maximum(rho - radius, 0), np.maximum(0, np.maximum(z0 - z, z - z1))
            )
            gap = np.minimum(gap, d.min(axis=1) - cover - OD / 2)
    return gap


def end_arcs(span, branch, clocks, q, n, exit_deg=90):
    g = geometry(span, *clocks, branch, q, exit_deg)
    a, b, outward_a, outward_b, end_z, bend, *_ = g
    angle = np.linspace(0, bend, n + 1)[:, None]
    source = a + R * (np.sin(angle) * Z + (1 - np.cos(angle)) * outward_a)
    target = b[:, None, :] + R * (
        -np.sin(angle) * end_z[:, None, :] + (1 - np.cos(angle)) * outward_b[:, None, :]
    )
    return np.broadcast_to(source, (len(q), *source.shape)), target[:, ::-1]


def full_curve(span, branch, clocks, q, design, n=64):
    length, yaw, h1, h2, middle_z = design
    port = ports(span, branch, clocks, q)
    v = fixed_length(port, radial_direction(yaw, q), (h1, h2, middle_z), length)
    pts, cover = sample(v, n)
    ends = end_arcs(span, branch, clocks, q, n)
    return (
        np.concatenate([ends[0][:, :-1], pts, ends[1][:, 1:]], axis=1),
        np.maximum(cover, R * np.pi / (4 * n)),
        v,
    )


def extra_hardware_gap(world, frames, cover, candidate, clocks, n):
    """Conservative additional bounds for posts, carrier bosses/ribs and clamp banks.

    The first and last quarter circles are rigid in their own clamp frames.
    Their fit in those respective banks is checked with the native solid model.
    """
    span, branch, ca, cb, *spec = candidate
    gap = np.full(len(world), 8.0)
    for joint in range(6):
        f = frames[:, joint]
        local = (world - f[:, None, :3, 3]) @ f[:, :3, :3]
        low, high = local.min(1), local.max(1)
        # All extra boxes and cylinders lie inside this joint-local box, at
        # any of the four allowed bank clocks. A skipped joint still has a
        # proven lower bound at least as large as the running minimum.
        outer = (
            np.linalg.norm(
                np.maximum(0, np.maximum(low - [77, 77, 139], [-77, -77, -7.6] - high)),
                axis=1,
            )
            - cover
            - OD / 2
        )
        idx = np.flatnonzero(outer < gap)
        if not len(idx):
            continue
        p = local[idx]
        val = gap[idx] + cover[idx] + OD / 2

        def box(pts, lo, hi):
            return np.linalg.norm(
                np.maximum(0, np.maximum(lo - pts, pts - hi)), axis=-1
            ).min(1)

        for sign_x in (-1, 1):
            for sign_y in (-1, 1):
                radial = np.array([sign_x, sign_y]) / np.sqrt(2)
                center = 68 * radial
                rho = np.linalg.norm(p[..., :2] - center, axis=-1)
                z = p[..., 2]
                for rad, z0, z1 in ((6, -7.6, 115.5), (8, 107, 132)):
                    dz = np.maximum(0, np.maximum(z0 - z, z - z1))
                    val = np.minimum(val, np.hypot(np.maximum(0, rho - rad), dz).min(1))
                in_rib = np.stack(
                    [
                        p[..., :2] @ radial,
                        p[..., :2] @ np.array([-radial[1], radial[0]]),
                        z,
                    ],
                    axis=-1,
                )
                val = np.minimum(
                    val, box(in_rib, np.array([46, -3, 117]), np.array([65, 3, 132]))
                )
        for off in (0, 2) if joint < 2 else (0,):
            # Clamp parts fit within the union of two measured bounding boxes.
            clock = clocks[joint] + off
            a = np.radians(clock * 90)
            xy = p[..., :2] @ np.array(
                [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
            )
            bank = np.concatenate([xy, p[..., 2:]], axis=-1)
            source_or_target_bank = off == (2 if branch < 3 else 0)
            end_samples = 3 * n if len(spec) == 1 else n
            if source_or_target_bank and joint == span - 1:
                bank = bank[:, end_samples:]
            if source_or_target_bank and joint == span:
                bank = bank[:, :-end_samples]
            val = np.minimum(
                val, box(bank, np.array([-62, 36, 57]), np.array([62, 68, 75]))
            )
            val = np.minimum(
                val, box(bank, np.array([-31, 64, 57]), np.array([31, 77, 75]))
            )
        gap[idx] = val - cover[idx] - OD / 2
    return gap
