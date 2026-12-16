"""Reopen the exact complete native. Trace every triangle penetrating the physical viewing pyramid."""

from pathlib import Path
import sys, json, hashlib
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from continuous import collide

sys.path[:0] = [str(P.parents[2]), str(P.parent)]
from triAct.stage_datum.layout import FIXED, MOVING, EYE, HEIGHT
from slide_path import local_mesh
from types import SimpleNamespace as S


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def objects():
    dg = bpy.context.evaluated_depsgraph_get()
    cache = {}
    obs = []
    for inst in dg.object_instances:
        o = inst.object
        if o.type not in ("MESH", "CURVE", "FONT") or o.hide_render:
            continue
        m = np.asarray(inst.matrix_world)
        bb = np.array(o.bound_box) @ m[:3, :3].T + m[:3, 3]
        if np.any(bb.min(0) > [195, 125, 290]) or np.any(bb.max(0) < [0, -90, -10]):
            continue
        v, f = local_mesh(o, cache)
        if not len(f):
            continue
        v = v @ m[:3, :3].T + m[:3, 3]
        f = np.array(f)
        name = o.original.name
        obs.append(
            S(
                n=name,
                v=v,
                f=f,
                lo=v.min(0),
                hi=v.max(0),
                tree=None,
                g=o.original.get("datum_group"),
            )
        )
    return obs


def tree(o):
    if o.tree is None:
        o.tree = BVHTree.FromPolygons(o.v, o.f, all_triangles=True)
    return o.tree


def static(xs, station):
    out = set()
    for o in xs:
        for h in station:
            if np.any(o.hi < h.lo - 0.0001) or np.any(o.lo > h.hi + 0.0001):
                continue
            if tree(o).overlap(tree(h)):
                out.add((o.n, h.n))
    return sorted(out)


def pyramid(objects, x0, x1, y0, y1):
    a = np.array(EYE)
    z = HEIGHT
    base = np.array([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)])
    cent = (a + base.mean(0)) / 2
    # Drop only terminal 0.01 mm from optical surface to avoid its own coplanar mesh.
    ww = base + (a - base) * (0.01 / (a[2] - z))
    hull = np.vstack((a, ww))
    planes = [
        (ww[i], np.cross(ww[(i + 1) % 4] - ww[i], a - ww[i])) for i in range(4)
    ] + [(ww[0], np.array([0.0, 0.0, 1.0]))]
    H = []
    for p, n in planes:
        n = n / np.linalg.norm(n)
        if (cent - p) @ n < 0:
            n = -n
        H.append((p, n))
    hits = set()
    for o in objects:
        if np.any(o.lo > hull.max(0)) or np.any(o.hi < hull.min(0)):
            continue
        if o.n.startswith("XY datum | Optical window"):
            continue
        tri = o.v[o.f]
        D = np.stack([((tri - p) * n).sum(2) for p, n in H], axis=2)
        for f in tri[(D.max(1) >= -1e-7).all(1)]:
            poly = list(f)
            for p, n in H:
                q = []
                for u, v in zip(poly, poly[1:] + poly[:1]):
                    du, dv = (u - p) @ n, (v - p) @ n
                    if du >= 0:
                        q.append(u)
                    if (du >= 0) != (dv >= 0):
                        q.append(u + (v - u) * du / (du - dv))
                poly = q
                if not poly:
                    break
            if poly:
                hits.add(o.n)
                break
    return sorted(hits)


def coupling(name):
    if name.startswith(("Vernier graduation", "Stage X vernier")):
        return "xy"
    if name == "Stage Y carriage":
        return "y"
    return "fixed"


def sweep(moving, hosts):
    hits = {}
    for ob in moving:
        if "Calibrated ID" in ob.n:
            continue
        for h in hosts:
            if np.any(ob.lo - [9, 7, 0] > h.hi + 0.0001) or np.any(
                ob.hi + [9, 7, 0] < h.lo - 0.0001
            ):
                continue
            if h.n in ("Desk", "Ground", "Infinite ground") or h.n.startswith("Studio"):
                continue
            cp = coupling(h.n)
            for x in [0] if cp == "xy" else range(-9, 10):
                for y in [0] if cp != "fixed" else range(-7, 8):
                    d = np.asarray([x, y, 0.0])
                    if np.any(ob.hi + d < h.lo - 0.0001) or np.any(
                        ob.lo + d > h.hi + 0.0001
                    ):
                        continue
                    if tree(h).overlap(
                        BVHTree.FromPolygons(ob.v + d, ob.f, all_triangles=True)
                    ):
                        key = (ob.n, h.n)
                        if key not in hits:
                            hits[key] = [x, y]
    return [dict(part=a, host=b, first_at_mm=d) for (a, b), d in hits.items()]


def run():
    scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(350)
    obs = objects()
    fixed = [o for o in obs if o.g == "fixed"]
    moving = [o for o in obs if o.g == "moving"]
    host = [
        o
        for o in obs
        if not o.g
        and not o.n.startswith("Studio")
        and o.n not in ("Ground", "Infinite ground", "Desk")
    ]
    cones = {}
    for k, (x, y) in (FIXED | MOVING).items():
        bx, by = (9, 7) if k in MOVING else (0, 0)
        sx, sy = 3.85 + bx, 3.85 + by
        cones[k] = pyramid(host + fixed, x - sx, x + sx, y - sy, y + sy)
    deliberate = {
        ("XY datum | Rail end shoe and paired mark mast", "Stage X vernier"),
        ("XY datum | M1.6 flat tip clamp screw 47.0", "Stage X vernier"),
        ("XY datum | M1.6 flat tip clamp screw 49.75", "Stage X vernier"),
    }
    continuous = []
    for o in moving:
        for h in host + fixed:
            if (o.n, h.n) in deliberate:
                continue
            cp = coupling(h.n)
            dx = 0.0 if cp == "xy" else 9.0
            dy = 7.0 if cp == "fixed" else 0.0
            ij = collide(o, h, dx, dy)
            if ij is not None:
                continuous.append([o.n, h.n, ij])
    # Independently move all obvious older XY carriage, register, slide and clip service pieces
    # past the fixed camera fittings. Overestimate translation of the stage end of its flexible tail.
    for h in host:
        if coupling(h.n) == "fixed" and not h.n.startswith(
            (
                "Glass slide",
                "Stage holder •",
                "Slide register •",
                "Stage register •",
                "Clip servo •",
                "Slide retainer",
                "Coverslip",
                "Paper accession label",
            )
        ):
            continue
        for ob in fixed:
            ij = collide(h, ob, 0 if coupling(h.n) == "y" else 9, 7)
            if ij is not None:
                continuous.append([h.n, ob.n, ij])
    result = dict(
        native_sha256=sha(bpy.data.filepath),
        donor_sha256=sha(
            P.parent / "clutch-reader/revision-b/review/Clutch-reader-B.blend"
        ),
        frame=350,
        geometry_members=len(obs),
        continuous_sweep_unexpected=continuous,
        fixed_against_host=static(fixed, host),
        fixed_against_moving=sweep(moving, fixed),
        moving_against_host=sweep(moving, host),
        viewing_volume_intrusions=cones,
    )
    expected_fixed = {
        (
            f"XY datum | Fixed {key} structural bondline",
            "Mechanical stage • monolithic plate",
        )
        for key in FIXED
    }
    actual_fixed = {tuple(pair) for pair in result["fixed_against_host"]}
    actual_drive = {(hit["part"], hit["host"]) for hit in result["moving_against_host"]}
    result["unexpected_static_contacts"] = sorted(actual_fixed - expected_fixed)
    result["missing_intended_static_contacts"] = sorted(expected_fixed - actual_fixed)
    result["pass"] = (
        actual_fixed == expected_fixed
        and actual_drive == deliberate
        and not continuous
        and not result["fixed_against_moving"]
        and not any(cones.values())
    )
    target = (
        Path(sys.argv[sys.argv.index("--output") + 1])
        if "--output" in sys.argv
        else P / "review/geometry.json"
    )
    target.write_text(json.dumps(result, indent=2) + "\n")
    print("RESULT", json.dumps(result), flush=True)
    if not result["pass"]:
        raise AssertionError(
            "Stage witness failed static/swept or visibility checks: " + str(target)
        )


if __name__ == "__main__":
    run()
