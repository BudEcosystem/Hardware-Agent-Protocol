"""Conservative continuous swept volumes of the service tool against the saved workstation triangles."""

import hashlib
import json
import sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from slide_path import local_mesh, triangle_intersects_box, contains_center  # noqa: E402

F = HERE / "review/Immersion-service.blend"
PARK = -120.0
BEAM = -29.877
TRAVEL = BEAM - PARK
CHANNEL = {"glass": -14.0, "oil": 0.0, "lens": 14.0}
CONTACT = {
    "glass": ("Wet | glass fresh down-facing lens paper", "Coverslip"),
    "lens": ("Wet | lens fresh up-facing paper", "Wet | conditional front face"),
}


def read():
    out = []
    cache = {}
    seen = set()
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        q = inst.object
        if (
            q.type not in ("MESH", "CURVE", "FONT")
            or q.name.startswith("Studio")
            or q.hide_render
            and not q.name.startswith("Wet | ")
        ):
            continue
        m = np.asarray(inst.matrix_world)
        k = q.original.as_pointer(), m.tobytes()
        if k in seen:
            continue
        seen.add(k)
        v, f = local_mesh(q, cache)
        if not len(f):
            continue
        v = v @ m[:3, :3].T + m[:3, 3]
        owner = q.original
        stage = False
        while owner is not None:
            if owner.get("wet_stage_member"):
                stage = True
            owner = owner.parent
        out.append(
            dict(
                stage=stage,
                name=q.name,
                g=q.original.get("service_group"),
                v=v,
                f=f,
                lo=v.min(0),
                hi=v.max(0),
            )
        )
    return out


def tree(p):
    if "tree" not in p:
        p["tree"] = BVHTree.FromPolygons(p["v"], p["f"], all_triangles=True)
    return p["tree"]


def hit(p, lo, hi):
    if np.any(lo > p["hi"]) or np.any(hi < p["lo"]):
        return False
    return triangle_intersects_box(p["v"][p["f"]], lo, hi) or contains_center(tree(p), lo, hi)


def boxgap(a, b, c, d):
    return np.linalg.norm(np.maximum(np.maximum(a - d, c - b), 0.0))


def ray(p, q, env):
    v = np.asarray(q) - p
    dist = np.linalg.norm(v)
    u = Vector(v / dist)
    p = Vector(p)
    hits = []
    for t in env:
        if np.any(np.minimum(p, q) > t["hi"]) or np.any(np.maximum(p, q) < t["lo"]):
            continue
        loc, _, _, d = tree(t).ray_cast(p, u, dist - 0.008)
        if loc:
            hits.append([t["name"], round(d, 4)])
    return sorted(hits, key=lambda t: t[1])


def main():
    parts = read()
    old = [p for p in parts if p["g"] in (None, "gauge")]
    new = [p for p in parts if p["g"] not in (None, "gauge", "ocular")]
    group = {p["name"]: p for p in parts}
    lo = np.array([p["lo"] for p in old])
    hi = np.array([p["hi"] for p in old])
    collisions = []
    nchecks = 0
    nbroad = 0
    rows = []
    minpad = 0.2

    def test(phase, p, a, b, tool=None):
        nonlocal nchecks, nbroad
        a = p["lo"] + np.array(a) - minpad
        b = p["hi"] + np.array(b) + minpad
        mask = np.where(np.all(lo <= b, axis=1) & np.all(hi >= a, axis=1))[0]
        nchecks += len(old)
        nbroad += len(mask)
        for i in mask:
            t = old[i]
            if tool in CONTACT and (p["name"], t["name"]) == CONTACT[tool]:
                continue
            # The paper bears on the outer cover; buried etched features can be
            # nearer than the rigid clearance guard. Still test physical intersection.
            buried = (
                tool == "glass"
                and p["name"] == CONTACT["glass"][0]
                and t["name"].startswith("Calibration target")
            )
            if hit(t, a + (minpad if buried else 0), b - (minpad if buried else 0)):
                collisions.append([phase, p["name"], t["name"]])

    # Selector re-index and cross strokes at the dock; every point over the full X range.
    for p in new:
        if p["g"] == "fixed":
            test("stationary contacts", p, [0] * 3, [0] * 3)
        else:
            test("tool index", p, [-16, 0, 0], [18, 0, 0])
    for tool, x in CHANNEL.items():
        zwork = {"oil": -0.6, "glass": -2.0, "lens": 1.04}[tool]
        span = {"oil": 0.0, "glass": 3.5, "lens": 1.6}[tool]
        a = -x
        for p in new:
            if p["g"] in ("fixed", "selector"):
                continue
            active = p["g"] == tool
            # Transit is horizontal above the closed spring retainer at neutral tool Z.
            test(tool + " transit", p, (a, 0, 0), (a, TRAVEL if active else 0.0, 0))
            # Once the tip has passed the retainer, approach, wipe and lift within this box.
            yy = TRAVEL if active else 0
            test(
                tool + " local service",
                p,
                (a - span, yy - (span if active else 0), min(0, zwork)),
                (a + span, yy + (span if active else 0), max(0, zwork)),
                tool,
            )
        rows.append(
            dict(
                tool=tool,
                selector_x_mm=a,
                insert_mm=TRAVEL,
                local_radius_mm=span,
                contact_z_shift_mm=zwork,
            )
        )
    # Parked dry-to-wet index uses the exact sinusoidal minimum of every lens vertex.
    pivot = bpy.data.objects["Revolving nosepiece"].matrix_world.translation
    axis = np.asarray(
        (bpy.data.objects["Turret bearing"].matrix_world.translation - pivot).normalized()
    )
    pivot = np.asarray(pivot)
    zglass = group["Coverslip"]["hi"][2]
    lensrows = []
    for lens in ("4x", "10x", "40x", "100x", "conditional reach gauge"):
        v = np.concatenate(
            [
                q["v"]
                for q in parts
                if (
                    q["g"] == "gauge"
                    if lens == "conditional reach gauge"
                    else q["name"].startswith(lens + " • ")
                )
            ]
        )
        r = v - pivot
        par = np.outer(r @ axis, axis)
        a = (r - par)[:, 2]
        b = np.cross(axis, r)[:, 2]
        minz = np.min(pivot[2] + par[:, 2] - np.hypot(a, b))
        lensrows.append(
            dict(
                lens=lens,
                full_turn_lower_height_mm=float(minz),
                parked_glass_clearance_mm=float(minz - zglass),
            )
        )
    for kind, (pn, tn) in CONTACT.items():
        part, face = group[pn], group[tn]
        if kind == "glass":
            clear = part["lo"][2] - 2.0 - face["hi"][2]
        else:
            clear = face["lo"][2] - (part["hi"][2] + 1.04)
        assert abs(clear) < 0.002, (kind, clear)
    environment = [p for p in parts if p["g"] not in ("ocular",)]
    rays = {}
    for name, camera, target, z, radius in (
        ("glass", (48, -114, 169), "Coverslip", zglass + 0.02, 2.5),
        ("lens", (53, -112, 150.4), "Wet | conditional front face", 157.63, 2.4),
    ):
        blockers = []
        for x, y in ((0, 0), (radius, 0), (-radius, 0), (0, radius), (0, -radius)):
            path = ray(
                camera,
                (x, BEAM + y, z),
                [
                    p
                    for p in environment
                    if p["name"] != target
                    and not p["name"].startswith(
                        ("Wet | glass meniscus", "Wet | front-lens reflection")
                    )
                ],
            )
            if path:
                blockers.append([x, y, path[:4]])
        rays[name] = dict(camera=camera, sample_radius_mm=radius, blocked=blockers)
    # Inspect the barrel token in its own tangent plane (the glass and lens use XY).
    failures = []
    for x, z in ((0, 0), (1.8, 1.8), (-1.8, -1.8), (1.8, -1.8), (-1.8, 1.8)):
        h = ray(
            (64, -151, 198),
            (x, -38.18, 190 + z),
            [p for p in environment if not p["name"].startswith("Wet | objective token")],
        )
        if h:
            failures.append([x, z, h])
    rays["objective_token"] = dict(camera=[64, -151, 198], sample_radius_mm=1.8, blocked=failures)
    # Raise the registered glass and stage only with every tool returned.
    # Existing hard-limit study establishes baseline stage motion; here check all added hardware.
    rising = [p for p in old if p["stage"]]
    stage_hits = []
    for st in rising:
        for wet in new + [
            p for p in parts if p["g"] == "gauge" and p["name"].startswith("Wet | conditional")
        ]:
            guard = 0 if wet["g"] == "gauge" else 0.2
            # Relative to the moving stage, stationary accessory sweeps downwards.
            if hit(st, wet["lo"] - [guard, guard, 4.75 + guard], wet["hi"] + guard):
                stage_hits.append([st["name"], wet["name"]])
    collisions += [["stage imaging approach", *pair] for pair in stage_hits]
    # The service actuator cannot make the original modeled 100x reach oil.
    front = group["100x • front element"]["lo"][2]
    ref = group["Wet | conditional front face"]["lo"][2]
    report = dict(
        schema="triact.immersion-clearance/1",
        sha256=hashlib.sha256(F.read_bytes()).hexdigest(),
        source_sha256=bpy.context.scene["baseline_sha256"],
        stage_service_top_mm=zglass,
        source_indexed_front_mm=front,
        original_gap_at_upper_trip_mm=front - (zglass + 6),
        conditional_front_mm=ref,
        conditional_gap_at_image_pose_mm=ref - (zglass + 4.75),
        all_turret_sweeps=lensrows,
        services=rows,
        host_members=len(old),
        service_members=len(new),
        cartesian_member_intervals=nchecks,
        triangulated_narrow_phase=nbroad,
        continuous_guard_per_axis_mm=minpad,
        collisions=collisions,
        inspection_sightlines=rays,
        contact_pairs=CONTACT,
        scope="Continuous accessory bounding prisms against actual workstation surfaces at the registered neutral XY and -4 mm service pose, plus full-turn minimum against the glass plane. Selected wipe/face tangent is intentional. Optical cameras are tested by five rays per face; these are not an optical resolution calibration.",
    )
    report["pass_fit"] = (
        not collisions
        and not any(q["blocked"] for q in rays.values())
        and min(x["parked_glass_clearance_mm"] for x in lensrows) > 0.4
    )
    (HERE / "review/fit.json").write_text(json.dumps(report, indent=2, default=float) + "\n")
    print("fit", report["pass_fit"], collisions[:25], rays)
    if not report["pass_fit"]:
        raise RuntimeError("See fit.json")


if __name__ == "__main__":
    main()
