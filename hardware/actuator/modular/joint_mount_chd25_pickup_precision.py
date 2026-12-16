"""Estimate incremental pickup-mouth motion from socket, foundation and arm compliance."""

from hashlib import sha256
from itertools import product
import json
import numpy as np
import mujoco

from joint_mount_chd25_layout import Fitted25, OUT
from joint_mount_chd25_mcp import FittedPlant, bearing_bounds
from joint_mount_chd25_precision import BEARING_Z
from joint_mount_chd_arrangement_screen import sampled_pose
from joint_mount_chd_precision import project, matrix
from joint_mount_chd_trial import foundation_matrices
from kit import ROOT, EXITS, transform
from twin import CLEARANCE_M

DEST = OUT / "pickup"


class Compliance:
    def __init__(self, plant):
        self.plant = plant
        self.foundation = foundation_matrices()
        self.adapters = {
            name: matrix(OUT, name) for name in ("stator-carrier", "rotor-adapter")
        }
        fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
        assert (
            sha256((ROOT / "generated/elbow.step").read_bytes()).hexdigest()
            == fe["step_sha256"]["elbow"]
        )
        self.elbow = np.asarray(fe["parts"]["elbow"][-1]["compliance"])
        socket = json.loads((DEST / "socket-compliance.json").read_bytes())
        assert (
            socket["step_sha256"]
            == sha256(
                (ROOT / "workcell/direct_access/mechanical/pickup.step").read_bytes()
            ).hexdigest()
        )
        self.socket = np.asarray(socket["meshes"][-1]["compliance"])
        self.signs = np.array(list(product((-1, 1), repeat=6)))

    def sample(self, q):
        p = self.plant
        d = p.state(q)
        frames, flange = p.layout.frames(q)
        mouth = flange @ transform(z=50)
        tip = mouth[:3, 3]
        np.testing.assert_allclose(p.load_point(d) * 1000, tip, atol=1e-6)
        C = sum(project(f, tip, c) for f, c in self.foundation) + project(
            mouth, tip, self.socket
        )
        gears = []
        angles = iter(q)
        for (kind, _), frame in zip(p.layout.modules, frames, strict=True):
            end = frame @ EXITS[kind]
            if kind == "elbow":
                C += project(end, tip, self.elbow)
            else:
                end = end @ transform(roll_z=next(angles))
                C += project(end, tip, self.adapters["rotor-adapter"]) + project(
                    frame @ transform(z=132), tip, self.adapters["stator-carrier"]
                )
                lever = tip - frame[:3, 3] - BEARING_Z * frame[:3, 2]
                j = np.cross(frame[:3, :3].T, lever)
                gears.append(j[2])
                C += j[:2].T @ j[:2] / 125e6 + np.outer(j[2], j[2]) / 13e6
        jac = np.empty((3, 6))
        mujoco.mj_jacSite(p.model, d, jac, None, p.model.site("work_point").id)
        np.testing.assert_allclose(np.array(gears).T / 1000, jac, atol=1e-9)
        lateral = flange[:3, :2].T
        _, eigvec = np.linalg.eigh(C)
        lateral_C = lateral @ C
        U, s, V = np.linalg.svd(lateral_C, full_matrices=False)
        np.testing.assert_allclose(np.linalg.norm(lateral_C @ V[0]), s[0], atol=1e-12)
        encoder = (
            1000
            * np.pi
            / 65536
            * np.linalg.norm(self.signs @ jac.T @ lateral.T, axis=1).max()
        )
        limits = bearing_bounds(p, d)
        return dict(
            pose_deg=np.asarray(q).tolist(),
            mouth_mm=tip.tolist(),
            force_axis_world=V[0].tolist(),
            lateral_mm_per_n=float(s[0]),
            total_mm_per_n=float(np.linalg.norm(C @ eigvec[:, -1])),
            encoder_lateral_mm=float(encoder),
            clearance_mm=1000 * p.clearance(d),
            holding_nm=float(max(p.holding_demands(d, 0))),
            bearing_nm=float(max(limits[0])),
            bearing_n=float(max(limits[1])),
        )


def run():
    plant = FittedPlant(Fitted25.read(DEST / "assembly.json"))
    model = Compliance(plant)
    rows = [model.sample(q) for q in sampled_pose(6)]
    clear = [r for r in rows if r["clearance_mm"] >= 1000 * CLEARANCE_M]
    eligible = [
        r
        for r in clear
        if r["holding_nm"] <= 63 and r["bearing_nm"] <= 100 and r["bearing_n"] <= 1000
    ]

    def report(records):
        extreme = max(records, key=lambda r: r["lateral_mm_per_n"])

        def force(r):
            return (0.25 - r["encoder_lateral_mm"]) / r["lateral_mm_per_n"]

        weakest = min(records, key=force)
        return dict(
            poses=len(records),
            maximum_lateral_10n_mm=10 * extreme["lateral_mm_per_n"],
            maximum_total_10n_mm=10 * max(r["total_mm_per_n"] for r in records),
            maximum_encoder_lateral_mm=max(r["encoder_lateral_mm"] for r in records),
            force_n_covering_sample_with_encoder_bound=force(weakest),
            worst=extreme,
            force_limiting_pose=weakest,
            counts_within_025mm_including_encoder={
                str(n): sum(
                    n * r["lateral_mm_per_n"] + r["encoder_lateral_mm"] <= 0.25
                    for r in records
                )
                for n in (1, 2, 5, 10)
            },
        )

    result = dict(
        layout=plant.layout.identity,
        poses_considered=len(rows),
        geometrically_clear=report(clear),
        within_load_screens=report(eligible),
    )
    (DEST / "precision.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
