"""Linear static tube-frame sensitivity with rigid joints and fixed feet, in N and mm."""

from itertools import product
import json

import numpy as np
from scipy.linalg import cho_factor, cho_solve, block_diag

from harness_elastic import inspect
from motor_harness import BASE, DEST, Layout, json_at
from rack_frame import ROOF, members

E = 200000.0
NU = 0.3
WEIGHT = 7850e-9 * 9.81


def element(start, end, outer, wall=3):
    v = end - start
    length = np.linalg.norm(v)
    x = v / length
    y = np.cross([0, 0, 1], x) if abs(x[2]) < 0.5 else np.cross([0, 1, 0], x)
    y /= np.linalg.norm(y)
    transform = block_diag(*[np.array([x, y, np.cross(x, y)])] * 4)
    width, height = outer
    a = width * height - (width - 2 * wall) * (height - 2 * wall)
    iy = (width * height**3 - (width - 2 * wall) * (height - 2 * wall) ** 3) / 12
    iz = (height * width**3 - (height - 2 * wall) * (width - 2 * wall) ** 3) / 12
    torsion = (
        4
        * ((width - wall) * (height - wall)) ** 2
        * wall
        / (2 * (width + height - 2 * wall))
    )
    k = np.zeros((12, 12))
    for ids, stiff in [
        ([0, 6], E * a / length),
        ([3, 9], E / (2 * (1 + NU)) * torsion / length),
    ]:
        k[np.ix_(ids, ids)] = stiff * np.array([[1, -1], [-1, 1]])
    for ids, inertia, sign in [([1, 5, 7, 11], iz, 1), ([2, 4, 8, 10], iy, -1)]:
        h = sign * length
        k[np.ix_(ids, ids)] = (
            E
            * inertia
            / length**3
            * np.array(
                [
                    [12, 6 * h, -12, 6 * h],
                    [6 * h, 4 * h * h, -6 * h, 2 * h * h],
                    [-12, -6 * h, 12, -6 * h],
                    [6 * h, 2 * h * h, -6 * h, 4 * h * h],
                ]
            )
        )
    # Consistent nodal forces and end moments for distributed gravity.
    density = transform[:3, :3] @ [0, 0, -a * WEIGHT]
    f = np.zeros(12)
    f[:3] = f[6:9] = density * length / 2
    f[4:6] = np.array([-density[2], density[1]]) * length**2 / 12
    f[10:12] = -f[4:6]
    return transform.T @ k @ transform, transform.T @ f


def offset_map(offset):
    x, y, z = offset
    m = np.eye(6)
    m[:3, 3:] = [[0, z, -y], [-z, 0, x], [y, -x, 0]]
    return m


class Frame:
    def __init__(self, anchors):
        self.anchors = np.array(anchors).reshape(-1, 3)
        parts = list(members(anchors))
        rail_centers = [
            (p.low[1] + p.high[1]) / 2
            for p in parts
            if p.label.startswith("cross-rail")
        ]
        self.nodes, beams, self.sockets = {}, [], []

        def node(xyz):
            return self.nodes.setdefault(tuple(xyz), len(self.nodes))

        def beam(a, b, outer, da=(0, 0, 0), db=(0, 0, 0)):
            beams.append((node(a), node(b), outer, np.array(da), np.array(db)))

        zc = ROOF + 40
        tops = {y: [-1000, 1000] for y in rail_centers}
        self.feet = []
        for x, y in product((-1000, 1000), repeat=2):
            self.feet.append(node((x, y, 0)))
            beam((x, y, 0), (x, y, zc), (40, 40), db=(0, 0, -40))
        for x in (-1000, 1000):
            stations = [-1000, *rail_centers, 1000]
            for y, yy in zip(stations, stations[1:]):
                beam((x, y, zc), (x, yy, zc), (40, 80))
        for i, (x, y, z) in enumerate(self.anchors):
            label = f"J{i // 2 + 1}-{('motor', 'feedback')[i % 2]}"
            drop = next(p for p in parts if p.label == label + "-drop")
            xx = (drop.low[0] + drop.high[0]) / 2
            yr = min(rail_centers, key=lambda r: abs(r - y))
            tops[yr].append(xx)
            # Rigid offsets join the faces of each tube to the shared centreline DOFs.
            bottom = (xx, y, z)
            beam(
                (xx, yr, zc),
                bottom,
                (30, 30),
                da=(0, y - yr, -40),
                db=(0, 0, drop.low[2] - z),
            )
            if xx != x:
                arm = next(p for p in parts if p.label == label + "-arm")
                beam(bottom, (x, y, z), (30, 30), db=(arm.high[0] - x, 0, 0))
            self.sockets.append(node((x, y, z)))
        for y, xs in tops.items():
            xs = sorted(set(xs))
            for x, xx in zip(xs, xs[1:]):
                beam(
                    (x, y, zc),
                    (xx, y, zc),
                    (80, 80),
                    da=(20 if x == -1000 else 0, 0, 0),
                    db=(-20 if xx == 1000 else 0, 0, 0),
                )
        xyz = np.array(list(self.nodes))
        K = np.zeros((len(xyz) * 6, len(xyz) * 6))
        self.gravity = np.zeros(len(K))
        for a, b, section, da, db in beams:
            k, load = element(xyz[a] + da, xyz[b] + db, section)
            offset = block_diag(offset_map(da), offset_map(db))
            idx = np.r_[a * 6 + np.arange(6), b * 6 + np.arange(6)]
            K[np.ix_(idx, idx)] += offset.T @ k @ offset
            self.gravity[idx] += offset.T @ load
        # Bound the unspecified swivel mass by a solid 32 mm steel block at each pivot.
        for socket in self.sockets:
            self.gravity[6 * socket + 2] -= 32**3 * WEIGHT
        constrained = np.array(self.feet)[:, None] * 6 + np.arange(6)
        self.free = np.setdiff1d(np.arange(len(K)), constrained)
        self.factor = cho_factor(K[np.ix_(self.free, self.free)])
        self.K = K

    def solve(self, forces):
        rhs = self.gravity.copy()
        for i, force in zip(self.sockets, forces):
            rhs[6 * i : 6 * i + 3] += force
        dof = np.zeros(len(rhs))
        dof[self.free] = cho_solve(self.factor, rhs[self.free])
        self.base_reactions = (self.K @ dof - rhs).reshape(-1, 6)[self.feet]
        reactions = self.base_reactions[:, :3].sum(axis=0)
        np.testing.assert_allclose(
            reactions + rhs.reshape(-1, 6)[:, :3].sum(axis=0), 0, atol=1e-7
        )
        return dof.reshape(-1, 6)[self.sockets, :3]


def main():
    from dataclasses import replace
    from motor_harness import Inspection

    out = DEST / "rack-f"
    material = json_at(out / "material-stations.json")
    layout = Layout.read(BASE / "six-axis-360-ace-rack-f.json")
    c = layout.harness
    frame = Frame(c["anchors_mm"])
    report = []
    force = json_at(out / "loaded-trial.json")["force_n"]
    for station in material["stations"]:
        q = station["joints_deg"]
        nominal = next(
            case
            for case in station["cases"]
            if (case["cable_ei_nmm2"], case["boot_modulus_mpa"]) == (5000, 8)
        )
        current = nominal
        delta = np.zeros((12, 3))
        for iteration in range(6):
            load = -np.array([r["end_support_on_cable_n"] for r in current["leads"]])
            next_delta = frame.solve(load)
            residual = np.max(np.linalg.norm(next_delta - delta, axis=1))
            if residual < 0.001:
                break
            delta = next_delta
            # A fresh private Layout owns its perturbed installation during this solve.
            displaced = replace(layout)
            assert displaced.harness is not c
            displaced.harness["anchors_mm"] = (
                (frame.anchors + delta).reshape(6, 2, 3).tolist()
            )
            current = inspect(displaced, q, 8, 5000, 8)
        assert residual < 0.001
        installed = Inspection(
            replace(layout, motor_harness=None),
            c["clocks"],
            (frame.anchors + delta).reshape(6, 2, 3),
            np.array(c["lengths_mm"]),
            force if station["station"] == "loaded" else np.zeros(3),
            True,
            c,
        )
        installed.sample(q)
        report.append(
            dict(
                station=station["station"],
                joint_deg=q,
                iterations=iteration + 1,
                closure_mm=residual,
                max_anchor_displacement_mm=np.linalg.norm(delta, axis=1).max(),
                displacement_mm=delta.tolist(),
                base_reactions=[
                    dict(
                        x_mm=x,
                        y_mm=y,
                        force_n=load[:3].tolist(),
                        moment_nm=(load[3:] / 1000).tolist(),
                    )
                    for (x, y), load in zip(
                        product((-1000, 1000), repeat=2), frame.base_reactions
                    )
                ],
                min_bend_mm=current["min_bend_mm"],
                max_support_n=current["max_support_n"],
                min_pair_mm=current["min_drop_to_drop_mm"],
                nominal_route=installed.result(),
            )
        )
    (out / "frame-compliance.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                steel_e_mpa=E,
                poisson=NU,
                density_kg_m3=7850,
                assumptions=[
                    "linear Euler-Bernoulli members",
                    "rigid beam joints and swivel centres",
                    "four fully fixed feet",
                    "tube self-weight, twelve solid-steel socket mass allowances and cable reactions",
                ],
                stations=report,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
