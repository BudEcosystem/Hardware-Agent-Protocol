"""Sweep the signed scanner trajectory against a box enclosing the new foundation."""

import json
from types import SimpleNamespace

import fcl
import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from assembly_scan.scan_motion.carriage_bounds import Bounds
from assembly_scan.scan_motion.carriage_cell import TRIM_ALLOWANCE
from assembly_scan.scan_motion.positioner import Geometry
from assembly_scan.scan_motion.carriage_camera_release import HEAD, encoded
from assembly_scan.scan_motion.carriage_camera_survey import camera_cell
from joint_mount_chd_commission import MESH, COMM
from joint_mount_chd_layout import OUT, digest


def run():
    folder = OUT / "foundation"
    survey = COMM / "acquisition"
    file = survey / "positions.npy"
    pin = (COMM / "enrollment-pin.txt").read_text().strip()
    enrollment = json.loads((survey / "enrollment.json").read_bytes())
    signed = json.loads((survey / "signature.json").read_bytes())
    assert pin == digest(survey / "enrollment.json") == signed["payload"]["enrollment"]
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(enrollment["public"])).verify(
        bytes.fromhex(signed["signature"]), encoded(signed["payload"])
    )
    assert digest(file) == signed["payload"]["artifacts"]["positions.npy"]
    x = np.load(file, mmap_mode="r")
    with np.load(folder / "installation-mesh.npz") as parts:
        vertices = np.concatenate([parts[n] for n in parts if n.endswith(" v")])
    lo, hi = vertices.min(axis=0) - 0.25, vertices.max(axis=0) + 0.25
    assert np.allclose(lo, [-90.25, -90.25, -29.85]) and hi[2] > 17
    machine, _ = camera_cell(MESH, HEAD)
    # This is an additional obstacle-only check of the measured trajectory.
    # The signed evidence already covers self clearance and other installed solids.
    machine.cell.walls = [
        SimpleNamespace(
            obj=fcl.CollisionObject(fcl.Box(*(hi - lo)), fcl.Transform((lo + hi) / 2))
        )
    ]
    machine.cell.low = lo[None, :]
    machine.cell.high = hi[None, :]
    bounds = Bounds(machine)
    keep = np.array([n != "travel" for n in bounds.names])
    labels = np.array(bounds.names)[keep]
    radii = bounds.radius[keep]
    delta = np.diff(x, axis=0)
    dist = np.vstack(
        (
            np.zeros(x.shape[1] - 2),
            np.cumsum(
                np.column_stack(
                    (1000 * np.linalg.norm(delta[:, :3], axis=1), abs(delta[:, 3:]))
                ),
                axis=0,
            ),
        )
    )
    closest = [np.inf, None, None]
    proofs = []

    def sample(i):
        g = bounds.ext(x[i])[keep]
        k = int(g.argmin())
        if g[k] < closest[0]:
            closest[:] = [float(g[k]), i, str(labels[k])]
        return g

    def visit(i, j, a, b):
        travel = dist[j] - dist[i]
        gap = float(np.min(np.minimum(a, b) - 0.5 * (travel[0] + radii @ travel[1:])))
        if gap >= 25 or j == i + 1:
            if gap < 3:
                raise ValueError(
                    f"scanner-to-footing bound {gap} mm between ticks {i} and {j}"
                )
            proofs.append((i, j, gap))
            return
        k = (i + j) // 2
        m = sample(k)
        visit(i, k, a, m)
        visit(k, j, m, b)

    visit(0, len(x) - 1, sample(0), sample(len(x) - 1))
    assert sum(j - i for i, j, _ in proofs) == len(x) - 1
    assert closest[2] == "head"
    # Reconstruct the witness from the independent MuJoCo site coordinates.
    machine.statics(x[closest[1]])
    tcp = machine.d.site("arm-tcp")
    orientation = tcp.xmat.reshape(3, 3)
    eye = tcp.xpos * 1000 + 65 * orientation[:, 2]
    camera = machine.cell.head.obj
    camera.setTransform(fcl.Transform(orientation, eye))

    def distance(other):
        return fcl.distance(camera, other, fcl.DistanceRequest(), fcl.DistanceResult())

    check = distance(machine.cell.walls[0].obj)
    assert abs(check - TRIM_ALLOWANCE - closest[0]) < 1e-5
    exact = {}
    with np.load(folder / "installation-mesh.npz") as data:
        for key in data.files:
            if key.endswith(" v"):
                name = key[:-2]
                part = Geometry([(name, data[key], data[name + " f"])])
                exact[name] = distance(part.obj)
    assert min(exact.values()) >= check - 1e-5
    camera_parts = json.loads((HEAD / "mesh.json").read_bytes())
    point = np.array(next(iter(camera_parts.values()))["vertices"][0]) - [0, 0, 65]
    moved = eye + orientation @ point
    probe = fcl.CollisionObject(fcl.Box(2, 2, 2), fcl.Transform(moved))
    assert fcl.collide(camera, probe, fcl.CollisionRequest(), fcl.CollisionResult())
    result = dict(
        witness=dict(
            box_gap_before_trim_mm=check,
            nearest_fixture_component=min(exact, key=exact.get),
            component_gap_before_trim_mm=min(exact.values()),
            all_component_gaps_mm=exact,
            injected_2mm_probe_detected=True,
        ),
        enrollment=pin,
        positions_sha256=digest(file),
        fixture_mesh_sha256=digest(folder / "installation-mesh.npz"),
        enclosing_box_mm=[lo.tolist(), hi.tolist()],
        ticks=len(x),
        range_s=[0, 0.002 * (len(x) - 1)],
        checked_intervals=len(proofs),
        unique_poses=bounds.evaluated_poses,
        minimum_continuous_bound_mm=min(p[2] for p in proofs),
        closest_evaluated_gap_mm=closest[0],
        closest_evaluated_tick=closest[1],
        closest_evaluated_body=closest[2],
        per_pose_query_cap_mm=100,
        bodies=labels.tolist(),
    )
    (folder / "scanner-clearance.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result, flush=True)


if __name__ == "__main__":
    run()
