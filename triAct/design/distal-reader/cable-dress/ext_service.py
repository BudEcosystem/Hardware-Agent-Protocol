"""Continuous two-plug EXT sweep against reopened, dressed workstation solids."""

import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import audit  # noqa: E402
import route as new  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "retained_ext", P.parents[1] / "loader-cable-guide/route.py"
)
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def nearest(body, points):
    tree = audit.native.mounts.surface(body)
    # A true upper bound is supplied by one surface query. AABB distance lower
    # bounds safely remove every farther sample at once.
    boxdist = np.linalg.norm(
        np.maximum(np.maximum(body.low - points, points - body.high), 0), axis=1
    )
    rough = int(boxdist.argmin())
    upper = tree.find_nearest(Vector(points[rough]))[3]
    best = (upper, rough)
    for i in np.flatnonzero(boxdist <= upper + 0.0002):
        d = tree.find_nearest(Vector(points[i]), best[0] + 0.001)[3]
        if d is not None and d < best[0]:
            best = (d, i)
    return best[0], points[best[1]].tolist()


def check():
    profile = ext.angle()
    native = Path(bpy.data.filepath)
    assert native.resolve() == (P / "review/Dressed-distal-workstation.blend").resolve()
    actual = bpy.data.objects["EXT LAPP 0031322 · jacket"]
    saved = np.array([p.co[:3] for p in actual.data.splines[0].points])
    assert np.max(abs(saved - ext.path(profile, step=0.65))) < 0.0001
    assert abs(actual.data.bevel_depth - ext.OD / 2) < 0.0001
    parts, _ = audit.native.gather()
    mine = [q for q in parts if q.name.startswith("Reader loom | ")]
    assert len({q.name for q in mine}) == len(mine)
    byname = {q.name: q for q in mine}
    native_min = np.min([q.low for q in mine], axis=0)
    for q in parts:
        if q.name == actual.name:
            assert np.allclose(q.matrix, np.eye(4))
    # x < -100 cannot approach this harness. Remainder consists of the spatially
    # fixed bow, main turn and initial hub straight, of which withdrawal only
    # removes a portion. Its height shares the same arcs' arc-length shift (-h).
    cut = -100.0
    assert ext.LEFT + ext.R_LOADER < cut and ext.TRAY[0] < cut
    external_x_lower = native_min[0] - cut - ext.OD / 2
    assert external_x_lower > 25
    step = 0.16
    coordinates, ss, _, hub, mid, tray = ext.path(profile, step=step, stations=True)
    local = coordinates[:, 0] >= cut - 1
    points = coordinates[local]
    # Horizontal arclength is sampled at <=step; global quintic derivative bound
    # is 15/8. For arbitrary s there is a station within half a sample in 3-D.
    pitch_bound = (15 / 8) * (
        (ext.HUB[2] - ext.LOW_Z) / 485
        + (ext.TRAY[2] - ext.LOW_Z) / 220
        + ext.GUIDE_LIFT / 135
    )
    half = step / 2 * math.hypot(1, pitch_bound)
    assert np.linalg.norm(np.diff(coordinates, axis=0), axis=1).max() / 2 <= half
    # For x >= cut, even the longest forward reach lies at least this far
    # (projected onto X) from the leftmost tangent start of the tray's 220 mm rise.
    # Tray-side tangent is at x=left+R_LOADER, and motion only shifts it farther left.
    tray_rise_lower = (cut - 1) - (ext.LEFT + ext.R_LOADER)
    assert tray_rise_lower > 220 and min(tray - ss[local]) > tray_rise_lower
    sample_rows = []
    for h, t in [(0, 0), (0, 16), (16, 0), (16, 16), (7.5, 13.75)]:
        p, s, _, hub_s, mid_s, tray_s = ext.path(
            profile, h, t, step=step, stations=True
        )
        # Every X>=-101 main right segment is the same path traced from a shifted
        # arclength origin; eliminate the shortened entry by starting at hub_s.
        ks = (p[:, 0] >= cut - 1) & (s >= hub_s) & (s <= mid_s + 0.01)
        k0 = (coordinates[:, 0] >= cut - 1) & (ss >= hub) & (ss <= mid + 0.01)
        assert np.max(abs(p[ks] - coordinates[k0])) < 0.00001
        sample_rows.append(
            dict(
                hub_mm=h,
                tray_mm=t,
                minimum_tray_tangent_distance_in_near_zone_mm=float(
                    np.min(tray_s - s[p[:, 0] >= cut - 1])
                ),
            )
        )
    tessellation = 0.08  # nominal round jackets vs polygon, axes' bend sagitta and STL tessellation
    consume = ext.OD / 2 + half + tessellation + 0.0005
    rows = []
    for q in mine:
        dist, pt = nearest(q, points)
        rows.append(
            dict(
                name=q.name,
                lower_bound_mm=min(dist - consume, external_x_lower),
                nearest_EXT_center_mm=pt,
            )
        )
    rows.sort(key=lambda row: row["lower_bound_mm"])
    # Direct source coordinates but measure the installed triangle mesh cropped
    # on the full straight span actually secured between the two saddles.
    usb = byname["Reader loom | iris USB"]
    v = usb.xyz[usb.faces]
    axis = new.unit(np.array(new.CROSSING_END) - new.CROSSING_START)
    a = np.array([new.SADDLE_X[0], new.LAMP_SADDLE_Y])
    b = (
        np.asarray(new.CROSSING_START)
        + axis * (new.SADDLE_X[1] - new.CROSSING_START[0]) / axis[0]
    )
    curve = usb.xyz.reshape(-1, 16, 3).mean(axis=1)
    i, j = (
        int(np.argmin(np.linalg.norm(curve - [*xy, new.CROSSING_Z], axis=1)))
        for xy in (a, b)
    )
    assert (
        i < j
        and np.linalg.norm(curve[i] - [*a, new.CROSSING_Z]) < 0.7
        and np.linalg.norm(curve[j] - [*b, new.CROSSING_Z]) < 0.7
    )
    path_len = new.length(
        np.vstack(([*a, new.CROSSING_Z], curve[i + 1 : j], [*b, new.CROSSING_Z]))
    )
    mask = (np.max(usb.faces // 16, axis=1) >= i - 1) & (
        np.min(usb.faces // 16, axis=1) <= j + 1
    )
    assert mask.sum() > 100
    span = audit.W.bounds("supported USB", usb.xyz, usb.faces[mask])
    span.low = v[mask].min(axis=(0, 1))
    span.high = v[mask].max(axis=(0, 1))
    crossing_dist, cross_point = nearest(span, points)
    span_lo = min(crossing_dist - consume, span.low[0] - cut - ext.OD / 2)
    printed = {}
    slice_record = json.loads((P / "cad/slice.json").read_text())
    for idx, (part, centre, direction) in enumerate(
        [
            ("lamp-crossing-saddle", a, np.array([0.0, 1.0])),
            ("desk-crossing-saddle", b, axis),
        ],
        1,
    ):
        mesh = byname[f"Reader loom | Crossing saddle {idx}"]
        with np.load(P / "cad" / (part + ".npz")) as cad:
            verts, faces = cad["v"], cad["f"]
        normal = np.array([-direction[1], direction[0]])
        xy = centre + verts[:, 0, None] * normal + (verts[:, 2, None] - 4.5) * direction
        expected = np.column_stack((xy, verts[:, 1] + new.SADDLE_BASE_Z[idx - 1]))
        error = np.abs(mesh.xyz - expected).max()
        assert error < 0.0001 and np.array_equal(mesh.faces, faces)
        stepf = P / "cad" / (part + ".step")
        stlf = P / "cad" / (part + ".stl")
        assert (
            sha(stlf) == slice_record[part]["sha256"] and slice_record[part]["manifold"]
        )
        printed[part] = dict(
            max_native_coordinate_error_mm=error,
            triangles=len(faces),
            STEP_sha256=sha(stepf),
            STL_sha256=sha(stlf),
        )

    # Enclose every keyed body and the independently spinning coupling ring in
    # a radial cylinder bounding box, extruded through its entire 16 mm stroke.
    plugs = {}
    for group, axis_idx, radial, dir_sign, origin in [
        ("Hub male plug", 1, (0, 2), 1, np.array(ext.HUB)),
        ("Tray female plug", 0, (1, 2), -1, np.array(ext.TRAY)),
    ]:
        members = []
        for q in parts:
            o = bpy.data.objects.get(q.name)
            if o and any(c.name == "EXT · " + group for c in o.users_collection):
                members.append(q)
        assert members
        vs = np.concatenate([q.xyz for q in members])
        rad = np.linalg.norm(vs[:, radial] - origin[list(radial)], axis=1).max()
        lo = origin.copy()
        hi = origin.copy()
        for i in radial:
            lo[i] -= rad
            hi[i] += rad
        lo[axis_idx] = vs[:, axis_idx].min() + min(0, 16 * dir_sign)
        hi[axis_idx] = vs[:, axis_idx].max() + max(0, 16 * dir_sign)
        gap = min(
            np.linalg.norm(np.maximum(np.maximum(q.low - hi, lo - q.high), 0))
            for q in mine
        )
        assert gap > 15
        plugs[group] = dict(
            swept_AABB_mm=[lo.tolist(), hi.tolist()],
            full_rotation_and_16mm_draw_clearance_lower_mm=float(gap),
        )
    previous = json.loads((P / "comparison/EXT-before.json").read_text())
    assert previous["native_sha256"] == sha(P / "comparison/Dressed-before-raise.blend")
    budget = dict(
        USB_excess_radius_mm=0.25,
        EXT_excess_radius_mm=0.25,
        relative_dress_or_seating_mm=1.0,
        relative_sag_or_hose_motion_mm=2.0,
    )
    net = rows[0]["lower_bound_mm"] - sum(budget.values())
    result = dict(
        native_sha256=sha(native),
        optical_parent_sha256=audit.A.SHA,
        previous_native_sha256=previous["native_sha256"],
        previous_sampled_gap_mm=previous[
            "minimum_jacket_gap_less_0p025mm_at_sampled_states_mm"
        ],
        guided_EXT_route_sha256=sha(Path(ext.__file__)),
        actual_saved_EXT_centerline_verified=True,
        native_harness_solids=len(mine),
        printed_saddles=printed,
        continuous_independent_hub_and_tray_stroke_mm=[0, 16],
        floating_left_hairpin_and_loader_zone_X_below_mm=cut,
        excluded_zone_gap_lower_mm=external_x_lower,
        minimum_projected_arc_distance_to_tray_height_term_mm=tray_rise_lower,
        near_region_examples=sample_rows,
        covered_centerline_spacing_mm=step,
        centerline_sample_half_cover_bound_mm=half,
        rounding_and_surface_reserve_mm=tessellation + 0.0005,
        minimum_all_native_surfaces_mm=rows[0],
        smallest_ten=rows[:10],
        rigid_plug_envelopes=plugs,
        supported_span=dict(
            centres_mm=[[*a, new.CROSSING_Z], [*b, new.CROSSING_Z]],
            chord_mm=float(np.linalg.norm(b - a)),
            developed_between_saddles_mm=path_len,
            allowed_relative_span_sag_mm=10.0,
            after_10mm_sag_and_1p5mm_remaining_stack_mm=span_lo - 11.5,
            minimum_jacket_gap_mm=span_lo,
            nearest_EXT_center_mm=cross_point,
        ),
        saddle_bodies=[row for row in rows if "Crossing saddle" in row["name"]],
        assumed_relative_dispersion=budget,
        all_surfaces_after_assumptions_mm=net,
        pass_all=bool(net > 2 and span_lo > 11.5 + 2),
        method="Full new solid surfaces versus nominal EXT cylinder radius under a continuous arc-length coverage bound. For X≥−100 the fixed bow and right turn have invariant planar coordinates and relative height stations, and hub retraction only shortens its initial straight. Shifted hairpin and moving loader leg remain to the left. Minima include both connector envelopes and all crossing support meshes. The budget is an installation acceptance envelope and requires measurement.",
    )
    (P / "review/EXT-service.json").write_text(json.dumps(result, indent=2) + "\n")
    print("continuous EXT", rows[:3], "bridge", span_lo, "net", net, flush=True)
    assert result["pass_all"], result


if __name__ == "__main__":
    check()
