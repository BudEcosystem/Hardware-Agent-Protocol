"""Build a separate 3M cable trial on the complete, covered dry workstation."""

from hashlib import sha256
from pathlib import Path
import sys
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "stand-umbilical"))
import layout

SOURCE = HERE.parent / "loader-cover/review/Covered-field-workstation.blend"
EXPECTED = "0dca57e1dd8b86835d0877f846e6cc54402b1009b057901999f2ded64749dcfd"
assert sha256(SOURCE.read_bytes()).hexdigest() == EXPECTED
bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
collection = bpy.data.collections["Stand cable • service assembly"]
old = bpy.data.objects["Stand lead | 1401A • exposed jacket"]
old_boot = bpy.data.objects["Stand lead | Oblique overmoulded relief"]
rubber = old_boot.data.materials[0]
jacket = old.data.materials[0].copy()
jacket.name = "3M 3600B | beige PVC"
jacket.diffuse_color = (0.58, 0.49, 0.37, 1)
jacket.node_tree.nodes["Principled BSDF"].inputs[
    "Base Color"
].default_value = jacket.diffuse_color
nominal_r = 0.32 * 25.4 / 2
new = bpy.data.collections.new("3M 3600B • stand cable alternative")
bpy.context.scene.collection.children.link(new)


def tube(name, path, outer, material, inner=None):
    path = np.asarray(path)
    tangent = np.gradient(path, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    normal = [0, 0, 1] if np.max(np.abs(tangent[:, 2])) < 0.96 else [0, 1, 0]
    b = np.cross(tangent, normal)
    b /= np.linalg.norm(b, axis=1)[:, None]
    c = np.cross(tangent, b)
    sides = 72
    angle = np.arange(sides) * 2 * np.pi / sides
    radial = (
        b[:, None] * np.cos(angle)[None, :, None]
        + c[:, None] * np.sin(angle)[None, :, None]
    )

    def skin(radius):
        r = np.broadcast_to(radius, len(path))
        return (path[:, None] + r[:, None, None] * radial).reshape(-1, 3).tolist()

    vertices = skin(outer)
    faces = []
    for i in range(len(path) - 1):
        for j in range(sides):
            a = i * sides + j
            nxt = i * sides + (j + 1) % sides
            faces.append((a, nxt, nxt + sides, a + sides))
    last = (len(path) - 1) * sides
    if inner is None:
        faces.extend([tuple(reversed(range(sides))), tuple(range(last, last + sides))])
    else:
        offset = len(vertices)
        vertices.extend(skin(inner))
        faces.extend(tuple(offset + k for k in reversed(f)) for f in list(faces))
        for j in range(sides):
            nxt = (j + 1) % sides
            faces.extend(
                [
                    (nxt, j, offset + j, offset + nxt),
                    (last + j, last + nxt, offset + last + nxt, offset + last + j),
                ]
            )
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    new.objects.link(obj)
    return obj


for ob in (old, old_boot):
    bpy.data.objects.remove(ob, do_unlink=True)
points = layout.bezier(layout.REST, np.linspace(0, 1, 241))[0]
exposed = tube("3M trial | 3600B-50 exposed jacket", points, nominal_r, jacket)
exposed["supplier_OD_mm"] = [7.620, 8.128, 8.636]
tube(
    "3M trial | jacket inside 45 degree hood",
    [layout.END, layout.END + 16 * layout.FINAL_AXIS],
    nominal_r,
    jacket,
)
sleeve = tube(
    "3M trial | hood clamp elastomer sleeve",
    [layout.END, layout.END + 16 * layout.FINAL_AXIS],
    5.0,
    rubber,
    inner=nominal_r,
)
sleeve["dimension_mm"] = (
    "10 OD × 16 long. Select bore from measured incoming jacket, matching installed diameter. Assemble before soldering."
)
exit_path = layout.BOOT_BASE + np.array([0, 5, 10, 15, 17])[:, None] * layout.BOOT_AXIS
tube(
    "3M trial | moulded fan-in relief",
    exit_path,
    [7.85, 7.83, 7.15, 5.4, 4.8],
    rubber,
    inner=nominal_r,
)
tube("3M trial | jacket inside fan-in", exit_path[[0, -1]], nominal_r, jacket)
# An actual blind seat in the moulded fixed transition receives the jacket
# end; the relief's exterior remains locally embedded in the same overmould.
fan = bpy.data.objects["Axis loom • fixed fan-in"]
cutter = tube(
    "3M trial | temporary mould core",
    layout.BOOT_BASE + np.array([-0.25, 18])[:, None] * layout.BOOT_AXIS,
    4.38,
    rubber,
)
fan.data = fan.data.copy()
bpy.context.view_layer.objects.active = fan
for mod in list(fan.modifiers):
    bpy.ops.object.modifier_apply(modifier=mod.name)
bore = fan.modifiers.new("Incoming jacket seat", "BOOLEAN")
bore.operation = "DIFFERENCE"
bore.solver = "EXACT"
bore.object = cutter
bpy.ops.object.modifier_apply(modifier=bore.name)
bpy.data.objects.remove(cutter, do_unlink=True)
fan["trial_seat_diameter_mm"] = 8.76
new["unchanged_source_sha256"] = EXPECTED
new["working_drawing"] = "review/3M-pin-to-pair.csv"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(
    filepath=str(HERE / "review/3M-stand-trial.blend"), compress=True
)
