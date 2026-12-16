"""Service-removable clip-on guides and adhesive feet anchored to measured surfaces."""

import numpy as np
import bpy
import route as r


def apply(A, ends):
    # Use the surviving AX05 loom as a dressing support. Read its actual saved
    # Bezier interpolation; both wires keep independent insulation channels.
    host = bpy.data.objects["Nosepiece index • loom branch"]
    pts = host.data.splines[0].bezier_points
    wire = []
    for a, b in zip(pts, pts[1:]):
        A0, B, C, D = [
            np.array(host.matrix_world @ v)
            for v in (a.co, a.handle_right, b.handle_left, b.co)
        ]
        for t in np.linspace(0, 1, 101)[:-1]:
            wire.append(
                (1 - t) ** 3 * A0
                + 3 * (1 - t) ** 2 * t * B
                + 3 * (1 - t) * t**2 * C
                + t**3 * D
            )
    wire = np.array(wire)
    beam = ends["beam"]["branch"]
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(beam, axis=0), axis=1))]
    T, V, W = r.frame(beam)
    for j, s in enumerate((128, 204, 267)):
        i = np.searchsorted(d, s)
        c = beam[i] + 0.7 * W[i]
        k = int(np.argmin(np.linalg.norm(wire - c, axis=1)))
        q = wire[k]
        v = r.unit(q - c)
        name = "Stand loom twin saddle " + str(j + 1)
        A.sleeve(name + " sensor side", c, T[i], 2.90, 2.60, "support", 2.6, "clip")
        A.sleeve(
            name + " existing loom side",
            q,
            r.unit(wire[k + 1] - wire[k - 1]),
            2.02,
            1.52,
            "support",
            2.6,
            "clip",
        )
        A.tube(
            name + " web", [c + 2.64 * v, q - 1.78 * v], 1.20, "support", role="clip"
        )
    # Both existing forward feet seat on the lamp; the two crossing guides
    # downstream are installed from their manufacturing solids.
    p = ends["iris"]["branch"]
    t, v, w = r.frame(p)
    for j, (aim, zbase) in enumerate(
        [
            ((-56, -37, 41), 38.5),
            ((-56, 0, 41), 38.5),
        ]
    ):
        i = int(np.argmin(np.linalg.norm(p - np.array(aim), axis=1)))
        c = p[i] + 0.70 * w[i]
        name = "Lamp stand-off " + str(j + 1)
        u = t[i]
        A.sleeve(name + " releasable strap", c, u, 2.88, 2.62, "support", 3.2, "clip")
        # One foot stands beside the bundle, clear of the moving loom.
        side = r.unit(np.cross([0, 0, 1], u))
        side[2] = 0
        foot = c + side * 4.5
        foot[2] = zbase + 0.45
        A.box(
            name + " adhesive base",
            foot,
            (8.0, 5.4, 0.9),
            "support",
            "clip",
            (u[0], u[1], 0),
            0.28,
        )
        peg = foot.copy()
        peg[2] = c[2]
        start = foot.copy()
        start[2] += 0.37
        if peg[2] - start[2] > 0.01:
            A.tube(name + " post", [start, peg], 0.94, "support", role="clip")
        A.tube(name + " throat", [peg, c + side * 2.68], 0.86, "support", role="clip")
    # Use the same sampled boundary as the STEP and support-free printed STL.
    for index, station in enumerate(r.SADDLE_X, 1):
        part = ("lamp-crossing-saddle", "desk-crossing-saddle")[index - 1]
        with np.load(A.P / "cad" / (part + ".npz")) as mesh:
            verts, faces = mesh["v"], mesh["f"].tolist()
        if index == 1:
            direction = np.array([0.0, 1.0])
            centre = np.array([station, r.LAMP_SADDLE_Y])
        else:
            direction = r.unit(np.array(r.CROSSING_END) - r.CROSSING_START)
            centre = np.array(r.CROSSING_START) + direction * (
                (station - r.CROSSING_START[0]) / direction[0]
            )
        normal = np.array([-direction[1], direction[0]])
        xy = centre + verts[:, 0, None] * normal + (verts[:, 2, None] - 4.5) * direction
        pts = np.column_stack((xy, verts[:, 1] + r.SADDLE_BASE_Z[index - 1]))
        obj = A.mesh(f"Crossing saddle {index}", pts, faces, "support", "clip")
        obj["part"] = part
        obj["adhesive_sole_mm"] = [18.0, 9.0]
    for j, (x, y) in enumerate(((160, 180), (263, 244))):
        c = np.array((x, y, r.Z))
        name = "Rear sleeve saddle " + str(j + 1)
        A.sleeve(name + " wrap", c, [1, 0, 0], 4.82, 4.20, "support", 3.6, "clip")
        A.box(
            name + " adhesive foot",
            c + [0, 0, -4.88],
            (9, 11, 1.9),
            "support",
            "clip",
            bev=0.35,
        )
