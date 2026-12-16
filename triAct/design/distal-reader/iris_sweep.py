"""Continuous lever/saddle vs collar/reference clearances using the reopened CAD triangle meshes."""

from pathlib import Path
import sys
import hashlib
import json
import math
import numpy as np

P = Path(__file__).resolve().parent
CACHE = Path(sys.argv[-1])
NAMES = (
    "Aperture iris lever",
    "Aperture lever tip",
    "Iris drive | Tip socket with lever-entry relief",
    "Iris drive | Tip radial clamp screw",
    "DR | iris | Lever spring saddle and flag",
    "DR | iris | Reference rail and collar shoe",
    "DR | iris | Removable collar adhesive film",
    "Condenser carrier",
    "Abbe condenser",
    "Iris drive | Condenser collar front half",
    "Iris drive | Condenser collar with guided termination",
    "Iris drive | Band nut +22.6",
    "Iris drive | Band tie +22.6",
    "Iris drive | Band nut -22.6",
    "Iris drive | Band tie -22.6",
)


def export():
    import bpy

    sys.path.insert(0, str(P))
    import build

    sys.path.insert(0, str(P.parent / "service-fit/workstation"))
    import check as w

    iris, _ = build.mechanisms()
    iris.height(0)
    iris.pose(0)
    parts, _ = w.gather()
    ds = {
        "source": np.array(
            hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
        )
    }
    for name in NAMES:
        x = next(p for p in parts if p.name == name)
        ds[name + " vertices"] = x.xyz.astype("<f8")
        ds[name + " faces"] = x.faces
    np.savez_compressed(CACHE, **ds)


def verify():
    import fcl

    sys.path.insert(0, str(P.parent))
    from iris_geometry import lever_angle_deg

    native = P / "review/Distal-reader-workstation.blend"
    digest = hashlib.sha256(native.read_bytes()).hexdigest()
    stationary = NAMES[5:]
    rotating = NAMES[:5]
    own = set(NAMES[4:7])
    axis = np.array([0.0, -32, 0.0])
    with np.load(CACHE) as data:
        assert str(data["source"]) == digest
        geom = {}
        radii = {}
        for name in NAMES:
            vs = data[name + " vertices"]
            fs = data[name + " faces"]
            shape = fcl.BVHModel()
            shape.beginModel(len(fs), len(vs))
            shape.addSubModel(vs, fs)
            shape.endModel()
            geom[name] = fcl.CollisionObject(shape)
            radii[name] = np.linalg.norm((vs - axis)[:, :2], axis=1).max()
    angles = np.radians(np.linspace(lever_angle_deg(40), lever_angle_deg(-40), 181))
    pairs = {
        (a, b): float("inf")
        for a in rotating
        for b in stationary
        if a in own or b in own
    }
    for t in angles:
        r = np.array(
            [[math.cos(t), -math.sin(t), 0], [math.sin(t), math.cos(t), 0], [0, 0, 1.0]]
        )
        transform = fcl.Transform(r, axis - r @ axis)
        for a in rotating:
            geom[a].setTransform(transform)
        for a, b in pairs:
            d = fcl.distance(
                geom[a], geom[b], fcl.DistanceRequest(), fcl.DistanceResult()
            )
            pairs[a, b] = min(pairs[a, b], float(d))
    rows = []
    for (a, b), gap in pairs.items():
        displacement = radii[a] * 2 * math.sin((angles[1] - angles[0]) / 4.0)
        lo = gap - displacement - 0.0001
        rows.append(
            dict(
                moving=a,
                fixed_on_condenser=b,
                minimum_sampled_mm=gap,
                nearest_pose_displacement_bound_mm=displacement,
                continuous_lower_mm=lo,
            )
        )
    rows.sort(key=lambda v: v["continuous_lower_mm"])
    print("LIMIT", rows[0])
    assert rows[0]["continuous_lower_mm"] > 0
    (P / "review/iris-sweep.json").write_text(
        json.dumps(
            dict(
                native_sha256=digest,
                source_meshes=len(geom),
                sampled_positions=181,
                lever_limits_deg=np.degrees(angles[[0, -1]]).tolist(),
                scope="Actual moving lever, shaft clip, cap and socket against fixed reference and collar components on common condenser lift. Full ±2 mm height cancels for these pairs.",
                pairs=rows,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    if "--export" in sys.argv:
        export()
    else:
        verify()
