"""Compose the sealed transfer-dock study with the compact stage rack; verify and render separately."""

import importlib.util
import hashlib
import json
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from native import PREFIX, build, digest  # noqa: E402

D = P / "docked"
DONOR = P.parent / "transfer-dock/review/Transfer-dock.blend"
MODEL = D / "Compact-docked-workstation.blend"
FRAMES = (
    1,
    295,
    298,
    312,
    314,
    320,
    350,
    431,
    803,
    1532,
    1596,
    1660,
    1830,
    1845,
    1860,
    1890,
    1920,
    1930,
    1950,
)


def linear_curves(id_block):
    animation = id_block.animation_data
    if not animation:
        return ()
    assert not animation.drivers and not animation.nla_tracks
    return animation.action.fcurves if animation.action else ()


def value_range(curve):
    assert curve.extrapolation == "CONSTANT" and not curve.modifiers
    assert all(k.interpolation == "LINEAR" for k in curve.keyframe_points)
    values = [k.co.y for k in curve.keyframe_points]
    return min(values), max(values)


def x_interval(obj):
    # Shape vertices are in local coordinates, including their actual basis position.
    assert obj.type == "MESH" and not obj.modifiers
    m = np.asarray(obj.matrix_world)
    keys = obj.data.shape_keys
    shapes = [key.data for key in keys.key_blocks] if keys else [obj.data.vertices]
    if keys:
        assert len(shapes) == 2 and keys.use_relative
        for fc in linear_curves(keys):
            lo, hi = value_range(fc)
            assert 0 <= lo <= hi <= 1.0
    xs = []
    for coords in shapes:
        vertices = np.empty(len(coords) * 3, dtype=np.float32)
        coords.foreach_get("co", vertices)
        xs.extend(vertices.reshape(-1, 3) @ m[0, :3] + m[0, 3])
    low, high = min(xs), max(xs)
    member = obj
    while member:
        assert not member.constraints and member.parent_type == "OBJECT"
        # The local translation precedes R,S in matrix_basis; a parent inverse acts on it.
        parent_basis = (
            (
                np.asarray(member.parent.matrix_world)
                @ np.asarray(member.matrix_parent_inverse)
            )
            if member.parent
            else np.eye(4)
        )
        for fc in linear_curves(member):
            assert fc.data_path == "location"
            ax = fc.array_index
            values = np.asarray(value_range(fc))
            projected = (values - member.location[ax]) * parent_basis[0, ax]
            low += min(projected)
            high += max(projected)
        member = member.parent
    return float(low), float(high)


def compare_scene():
    spec = importlib.util.spec_from_file_location(
        "compact_scene_check", P / "verify.py"
    )
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    fit = D / "fit.json"
    check.donor_verifier.open_stage(DONOR)
    source_motion = animation_fingerprint()
    check.run(DONOR, MODEL, digest(DONOR), FRAMES, fit)
    assert animation_fingerprint() == source_motion
    dependencies = [lib.filepath for lib in bpy.data.libraries]
    dependencies += [
        im.filepath
        for im in bpy.data.images
        if im.filepath and im.users and not im.packed_file
    ]
    assert not dependencies, dependencies
    scene = bpy.context.scene
    scene.frame_set(350)
    kit = [o for o in scene.objects if o.get("dock_group")]
    rack = [o for o in scene.objects if o.name.startswith(PREFIX)]
    assert kit and len(rack) == 8
    bounds = {o.name: x_interval(o) for o in kit + rack}
    east = max(kit, key=lambda o: bounds[o.name][1]).name
    west = min(rack, key=lambda o: bounds[o.name][0]).name
    gap = bounds[west][0] - bounds[east][1]
    assert gap > 0
    data = json.loads(fit.read_text())
    data["retained_animation"] = source_motion
    data["external_blender_libraries_or_unpacked_textures"] = dependencies
    data["dock_to_rack"] = dict(
        extent_axis="world X",
        dock_solids=len(kit),
        rack_solids=len(rack),
        limiting_rack=west,
        limiting_dock=east,
        rack_minimum_x_mm=round(bounds[west][0], 3),
        dock_maximum_x_mm=round(bounds[east][1], 3),
        lower_bound_mm_over_entire_animation=round(gap - 0.002, 3),
        method="Conservative interval sum of every nested linear translation against individual mesh vertices across both shape-key extremes. Does not rely on frame sampling.",
    )
    fit.write_text(json.dumps(data, indent=2) + "\n")


def animation_fingerprint():
    """Fingerprint every action's curve addresses, authored keyframes and handles."""
    sha = hashlib.sha256()
    keyframes, curves = 0, 0
    for action in sorted(bpy.data.actions, key=lambda a: a.name):
        sha.update(action.name.encode() + b"\x00")
        for fc in sorted(action.fcurves, key=lambda f: (f.data_path, f.array_index)):
            curves += 1
            points = [
                (
                    tuple(k.co),
                    tuple(k.handle_left),
                    tuple(k.handle_right),
                    k.interpolation,
                    k.easing,
                    k.handle_left_type,
                    k.handle_right_type,
                )
                for k in fc.keyframe_points
            ]
            keyframes += len(points)
            sha.update(
                json.dumps(
                    [fc.data_path, fc.array_index, fc.extrapolation, points],
                    separators=(",", ":"),
                ).encode()
                + b"\n"
            )
    return dict(
        actions=len(bpy.data.actions),
        fcurves=curves,
        keyframes=keyframes,
        keyframe_content_sha256=sha.hexdigest(),
    )


def render():
    sc = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = sc
    sc.frame_set(350)
    sc.camera = bpy.data.objects["Complete installation | operator"]
    sc.render.resolution_x, sc.render.resolution_y = 2000, 1320
    sc.render.resolution_percentage = 100
    sc.cycles.samples = 36
    sc.render.image_settings.file_format = "PNG"
    png = D / "Workstation.png"
    sc.render.filepath = str(png)
    bpy.ops.render.render(write_still=True)
    sc.render.image_settings.file_format = "WEBP"
    sc.render.image_settings.quality = 88
    web = D / "Workstation.webp"
    bpy.data.images["Render Result"].save_render(str(web), scene=sc)
    (D / "render.json").write_text(
        json.dumps(
            {
                "native_sha256": digest(MODEL),
                "camera": sc.camera.name,
                "frame": 350,
                "resolution_px": [2000, 1320],
                "outputs_sha256": {v.name: digest(v) for v in (png, web)},
            },
            indent=2,
        )
        + "\n"
    )


def operator_access():
    sys.path.insert(0, str(P.parent))
    import combined_access as access

    sc = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = sc
    with tempfile.TemporaryDirectory() as tmp:
        hand = access.pad_tests([350], Path(tmp))[0]
    eye = access.eye_test(sc, 350)
    optics = access.old_readers(sc, [350])[0]
    assert len(hand["stations"]) == 9
    assert all(s["clear"] for m in hand["stations"].values() for s in m.values())
    assert all(s["conservative_gap_mm"] > 0 for s in eye["eyes"].values())
    assert not any(optics["complete_optical_quiet_zone_blockers"].values())
    assert not optics["seated_specimen_label_camera"]["occluders"]
    report = dict(
        native_sha256=digest(MODEL),
        frame=350,
        hand=hand,
        ocular=eye,
        reader_optics=optics,
    )
    (D / "operator-access.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


def transfer_contacts():
    """Run released contact checkers on this scene, comparing numerical and mesh receipts."""
    folder = DONOR.parents[1]
    sys.path[:0] = [str(P.parents[1]), str(P.parents[1] / "stage-datum")]
    records = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "design/rotor-reader/transfer-dock"
        (work / "review").mkdir(parents=True)
        for script, result in (
            ("contact_review.py", "contact.json"),
            ("check_fit.py", "quick-fit.json"),
        ):
            dest = work / script
            shutil.copyfile(folder / script, dest)
            sys.argv = [str(dest), "--quick"]
            runpy.run_path(str(dest), run_name="__main__")
            actual = json.loads((work / "review" / result).read_text())
            source = json.loads((folder / "review" / result).read_text())
            assert actual.pop("native_sha256") == digest(MODEL)
            assert source.pop("native_sha256") == digest(DONOR)
            assert actual == source, "Dock evidence changed: " + result
            records[result] = actual
    measures = records["quick-fit.json"]["registered_seat_case_mm"]
    poses = records["contact.json"]["poses"]
    report = dict(
        native_sha256=digest(MODEL),
        donor_sha256=digest(DONOR),
        equal_contact_survey_frames=len(poses),
        equal_native_fit_frames=len(records["quick-fit.json"]["frames"]),
        glass_seated_295=poses["295"],
        jaws_released_298=poses["298"],
        pin_engaged_1860=measures["1860"],
        pin_blocked_1950=measures["1950"],
        donor_receipts_sha256={n: digest(folder / "review" / n) for n in records},
        method="Exact equality of complete numerical and named-mesh contact receipts, excluding native identity.",
    )
    (D / "transfer.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    mode = sys.argv[sys.argv.index("--") + 1]
    expected = json.loads((D / "source.json").read_text())["dock_sha256"]
    assert digest(DONOR) == expected, (
        "Transfer dock donor differs from reviewed release"
    )
    if mode == "build":
        bpy.ops.wm.open_mainfile(filepath=str(DONOR))
        build(expected, MODEL)
    elif mode == "verify":
        compare_scene()
    elif mode == "render":
        bpy.ops.wm.open_mainfile(filepath=str(MODEL))
        render()
    elif mode == "access":
        bpy.ops.wm.open_mainfile(filepath=str(MODEL))
        operator_access()
    elif mode == "transfer":
        bpy.ops.wm.open_mainfile(filepath=str(MODEL))
        transfer_contacts()
    else:
        raise ValueError(mode)
