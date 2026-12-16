"""Place the assembled CHD arm at three readback poses and verify the saved Blender scene."""

from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
DEST = ROOT / "arrangement-screen/mount-cone/microscope/recovery"
CASE = DEST / "park/indexed-offset-bright"
LABELS = ("Seated at focus", "Withdrawn", "Parked")


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def placements():
    from joint_mount_chd_arm import placement
    from joint_mount_chd_layout import CandidateLayout

    layout = CandidateLayout.read(ROOT / "simulation/13000/layout.json")
    src = CASE / "recovery.json"
    rec = read(src)
    assert (
        rec["state"] == "parked"
        and layout.identity == read(CASE / "result.json")["assembly"]
    )
    keys = list(
        dict.fromkeys(key for _, key, _ in read(ROOT / "arm-placement.json")["chd-arm"])
    )
    rows = []
    for label, index in zip(LABELS, (1, 2, 4), strict=True):
        observed = rec["observations"][index]
        pose = observed["joints"]["value"]
        pieces = placement(layout, pose, keys)["assembled"]
        assert len(pieces) == 231
        rows.append(
            dict(
                label=label,
                joints_deg=pose,
                frame=observed["frames"][-1]["frame_id"],
                parts=pieces,
            )
        )
    data = dict(work_order_sha256=digest(src), assembly=layout.identity, poses=rows)
    (DEST / "cad-poses.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")


def render():
    import bpy
    from mathutils import Matrix, Vector

    bpy.ops.wm.open_mainfile(filepath=str(ROOT / "arm.blend"))
    scene = bpy.context.scene
    states = read(DEST / "cad-poses.json")
    assert states["work_order_sha256"] == digest(CASE / "recovery.json")
    cam = scene.camera
    axes = cam.matrix_world.to_3x3()
    points = []
    scene.frame_start, scene.frame_end = 1, 3
    scene["recovery_source_sha256"] = states["work_order_sha256"]
    for i, row in enumerate(states["poses"], 1):
        scene.frame_set(i)
        scene.timeline_markers.new(row["label"], frame=i)
        for label, key, world in row["parts"]:
            obj = scene.objects[label]
            matrix = np.asarray(world, dtype=float)
            matrix[:3, 3] *= 0.001
            obj.rotation_mode = "QUATERNION"
            obj.matrix_world = Matrix(matrix.tolist())
            for prop in ("location", "rotation_quaternion"):
                obj.keyframe_insert(data_path=prop, frame=i)
            points.extend(
                [
                    Vector(matrix[:3, :3] @ np.asarray(corner) + matrix[:3, 3])
                    for corner in obj.bound_box
                ]
            )
    for obj in scene.objects:
        if obj.type == "MESH":
            for curve in obj.animation_data.action.fcurves:
                for key in curve.keyframe_points:
                    key.interpolation = "CONSTANT"
    # The fixed camera covers all three positions at the same scale in rack coordinates.
    local = np.array([list(axes.transposed() @ p) for p in points])
    low, high = local.min(0), local.max(0)
    cam.location = axes @ Vector(((low + high) / 2).tolist()) + axes @ Vector((0, 0, 2))
    cam.data.ortho_scale = float(1.10 * max(high[0] - low[0], (high[1] - low[1]) * 1.5))
    scene.render.resolution_x, scene.render.resolution_y = 1050, 700
    scene.render.resolution_percentage = 100
    scene.cycles.samples = 10
    scene.frame_set(1)
    scene.render.filepath = "//recovery-pose-"
    bpy.context.preferences.filepaths.save_version = 0
    path = DEST / "recovery.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    scene = bpy.context.scene
    assert sum(o.type == "MESH" for o in scene.objects) == 231
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    for i in (1, 2):
        scene.frame_set(i)
        before = np.array([np.array(obj.matrix_world) for obj in meshes])
        scene.frame_set(i, subframe=0.5)
        np.testing.assert_array_equal(
            before, [np.array(obj.matrix_world) for obj in meshes]
        )
    errors = []
    with np.load(ROOT / "arm-mesh.npz") as geo:
        for i, row in enumerate(states["poses"], 1):
            scene.frame_set(i)
            err = 0.0
            for label, key, world in row["parts"]:
                obj = scene.objects[label]
                world = np.asarray(world)
                expected = geo[key + " vertices"] @ world[:3, :3].T + world[:3, 3]
                matrix = np.asarray(obj.matrix_world)
                coords = np.asarray([v.co[:] for v in obj.data.vertices])
                actual = 1000 * (coords @ matrix[:3, :3].T + matrix[:3, 3])
                err = max(err, float(np.linalg.norm(expected - actual, axis=1).max()))
            assert err < 0.001, (row["label"], err)
            errors.append(err)
            scene.render.filepath = str(DEST / f"pose-{i}.png")
            bpy.ops.render.render(write_still=True)
    (DEST / "cad-readback.json").write_text(
        json.dumps(
            dict(
                scene_sha256=digest(path),
                pose_source_sha256=digest(DEST / "cad-poses.json"),
                meshes_per_pose=231,
                maximum_mesh_position_error_mm=errors,
                renders_sha256=[digest(DEST / f"pose-{i}.png") for i in (1, 2, 3)],
            ),
            indent=2,
        )
        + "\n"
    )


def sheet():
    from PIL import Image, ImageDraw, ImageFont

    canvas = Image.new("RGB", (2100, 650), "#ffffff")
    draw = ImageDraw.Draw(canvas)
    regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    def label(x, y, text, size, heavy=False):
        draw.text(
            (x, y),
            text,
            font=ImageFont.truetype(bold if heavy else regular, size),
            fill="#172e35",
        )

    label(34, 16, "Four-axis CHD-20 arm after a simulated vision outage", 38, True)
    label(
        35,
        69,
        "Encoder readbacks in rack coordinates   ·   Common camera scale   ·   0.25 kg payload",
        22,
    )
    states = read(DEST / "cad-poses.json")
    for i, row in enumerate(states["poses"]):
        with Image.open(DEST / f"pose-{i+1}.png") as image:
            thumb = image.convert("RGBA").resize((665, 443), Image.Resampling.LANCZOS)
            canvas.paste(thumb, (i * 700 + 15, 107), thumb.getchannel("A"))
        label(i * 700 + 32, 552, row["label"], 27, True)
        label(
            i * 700 + 32,
            598,
            "J1–J4    " + "   ".join(f"{v:+.2f}°" for v in row["joints_deg"]),
            20,
        )
    canvas.save(DEST / "arm-positions.jpg", quality=94, subsampling=0)


if __name__ == "__main__":
    mode = sys.argv[-1]
    {"place": placements, "render": render, "sheet": sheet}[mode]()
