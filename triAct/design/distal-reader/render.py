"""Photograph the native controls and render the instrument cameras through the full assembly."""

from pathlib import Path
import sys
import bpy
from mathutils import Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build  # noqa: E402

D = P / "review"


def proof():
    sc = bpy.context.scene
    iris, beam = build.mechanisms()
    # Workbench re-evaluates the active frame at render time. Disable the donor's
    # tour actions in this unsaved capture process before posing the physical parts.
    for owner in list(bpy.data.objects) + list(bpy.data.shape_keys):
        animation = owner.animation_data
        if animation:
            animation.action = None
            for track in animation.nla_tracks:
                track.mute = True
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "FLAT"
    sh.color_type = "MATERIAL"
    sh.show_shadows = False
    sh.show_cavity = False
    sh.show_specular_highlight = False
    sh.show_object_outline = False
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x = 3264
    sc.render.resolution_y = 2448
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 97
    sc.render.image_settings.color_mode = "RGB"
    for i, (a, q, h) in enumerate(((-40, -1, -2), (0, 0, 0), (40, 1, 2))):
        iris.height(h)
        iris.pose(a)
        beam.pose(q)
        for st in ("beam", "iris"):
            sc.camera = bpy.data.objects[build.PRE + st + " calibrated view"]
            sc.render.filepath = str(D / f"{st}-camera-{i}.jpg")
            bpy.ops.render.render(write_still=True)


def beauty():
    osc = bpy.context.scene
    iris, beam = build.mechanisms()
    iris.height(0)
    iris.pose(0)
    beam.pose(-0.5)
    for st, pos, target, scale in [
        ("iris", (86, -173, 63), (12, -67, 86), 150),
        ("beam", (133, -198, 319), (46, -55, 264), 156),
    ]:
        sc = bpy.data.scenes.new(st + " optics installation")
        sc.render.engine = "CYCLES"
        sc.cycles.samples = 22
        sc.cycles.use_denoising = True
        sc.world = bpy.data.worlds.new(st + " softbox")
        sc.world.use_nodes = True
        bg = sc.world.node_tree.nodes["Background"]
        bg.inputs[0].default_value = (0.73, 0.80, 0.84, 1)
        bg.inputs[1].default_value = 0.62
        hosts = {
            "iris": (
                "Abbe condenser",
                "Condenser carrier",
                "Aperture iris lever",
                "Aperture lever tip",
                "Substage •",
                "Condenser top lens",
                "Base • lamp housing",
            ),
            "beam": (
                "Trinocular prism chamber",
                "Phototube beam selector",
                "Selector grip",
                "Photo tube",
                "Phototube •",
                "Trinocular photo",
                "Binocular • common",
            ),
        }
        for o in osc.objects:
            if o.type != "MESH" or o.hide_render:
                continue
            if (
                o.name.startswith(build.PRE + st + " | ")
                or o.name.startswith(hosts[st])
                or (
                    st == "iris"
                    and o.name.startswith("Iris drive | ")
                    and any(
                        k in o.name
                        for k in ("Band ", "Condenser collar", "Front ", "Tip ")
                    )
                )
                or (
                    st == "beam"
                    and o.name.startswith("AX08 | ")
                    and any(
                        k in o.name
                        for k in (
                            "B06 ",
                            "B07 ",
                            "B08 ",
                            "B09 ",
                            "B10 ",
                            "B11 ",
                            "B12 ",
                            "Photo sleeve",
                            "Collar M3",
                            "Jaw M2",
                        )
                    )
                )
            ):
                copy = o.copy()
                copy.data = o.data
                M = o.matrix_world.copy()
                copy.parent = None
                copy.animation_data_clear()
                copy.matrix_world = M
                sc.collection.objects.link(copy)
        bpy.context.window.scene = sc
        sc.render.resolution_x = 1000
        sc.render.resolution_y = 740
        sc.render.resolution_percentage = 100
        sc.render.film_transparent = False
        cam = bpy.data.cameras.new("Macro " + st)
        cam.type = "ORTHO"
        cam.ortho_scale = scale
        ob = bpy.data.objects.new(cam.name, cam)
        sc.collection.objects.link(ob)
        ob.location = pos
        ob.rotation_euler = (
            (Vector(target) - ob.location).to_track_quat("-Z", "Y").to_euler()
        )
        sc.camera = ob
        for j, (offset, size, power) in enumerate(
            (
                ((-60, -70, 100), 85, 97000),
                ((70, -20, 35), 60, 45000),
                ((20, 75, 65), 60, 78000),
            )
        ):
            la = bpy.data.lights.new(st + str(j), "AREA")
            la.energy = power
            la.shape = "DISK"
            la.size = size
            light = bpy.data.objects.new(la.name, la)
            sc.collection.objects.link(light)
            light.location = Vector(target) + Vector(offset)
            light.rotation_euler = (
                (Vector(target) - light.location).to_track_quat("-Z", "Y").to_euler()
            )
        sc.render.filepath = str(D / f"{st}-assembly.png")
        bpy.ops.render.render(write_still=True)
        bpy.context.window.scene = osc


if __name__ == "__main__":
    args = (
        sys.argv[sys.argv.index("--") + 1 :]
        if "--" in sys.argv
        else ["proof", "beauty"]
    )
    if "proof" in args:
        proof()
    if "beauty" in args:
        beauty()
