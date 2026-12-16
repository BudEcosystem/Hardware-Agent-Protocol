"""Assemble the two NorComp halves, service lead and revised boot in the docked workstation."""

import hashlib
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout as design
from wiring import wire_schedule

BASE = HERE.parent / "reader-dock/review/Reader-dock.blend"
NATIVE = HERE / "review/Stand-umbilical.blend"
assert (
    hashlib.sha256(BASE.read_bytes()).hexdigest()
    == "74ee6d8d0bf91ee843dd3236b83dfc39d10846b52bcc7df1e62c361919b4dbab"
)
cache = Path(sys.argv[sys.argv.index("--") + 1])
catalog = json.loads((cache / "geometry.json").read_text())
bpy.ops.wm.open_mainfile(filepath=str(BASE))
scene = bpy.context.scene
scene.name = "Docked reader and microscope service lead"
scene.frame_set(350)
old = [
    o
    for o in bpy.data.objects
    if o.name
    in {
        "Axis loom • fan-in trunk relief",
        "Axis loom • stand marking",
        "FG | metal flange bonding tab",
        "J1 | NorComp HD44 flange",
        "HD44 | contact dielectric",
        "HD44 | keyed mating shell",
    }
    or o.name.startswith("HD44 | female screwlock")
    or (o.name.startswith("HD44 | contact ") and o.name.rsplit(" ", 1)[1].isdigit())
]
assert len(old) == 52, len(old)
for o in old:
    bpy.data.objects.remove(o, do_unlink=True)
root = bpy.data.collections.new("Stand cable • service assembly")
scene.collection.children.link(root)


def material(name, rgb, metal=0):
    m = bpy.data.materials.new("Stand cable • " + name)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = m.diffuse_color
    bs.inputs["Roughness"].default_value = 0.32 if metal else 0.52
    bs.inputs["Metallic"].default_value = metal
    return m


nickel = material("Satin nickel", (0.40, 0.46, 0.45), 0.78)
thread = material("Zinc plated fastener", (0.25, 0.28, 0.28), 0.75)
shell = material("Black PBT", (0.037, 0.041, 0.040))
gold = material("Contact", (0.57, 0.39, 0.13), 0.76)
pvc = material("Light gray PVC", (0.38, 0.42, 0.41))
rubber = material("Moulded boot", (0.096, 0.112, 0.107))


def put(obj, name):
    for col in list(obj.users_collection):
        col.objects.unlink(obj)
    root.objects.link(obj)
    obj.name = "Stand lead | " + name
    return obj


def imported(name, index, label):
    bpy.ops.wm.stl_import(
        filepath=str(cache / f"{name}-{index:02}.stl"),
        global_scale=1.0,
        forward_axis="Y",
        up_axis="Z",
    )
    ob = put(bpy.context.object, label)
    ob.matrix_world = Matrix(design.connector_matrix(name).tolist())
    ob["source_part"] = catalog[name]["filename"]
    ob["source_SHA256"] = catalog[name]["sha256"]
    if name == "male":
        # Trim the soldered through-hole tails to project 1.25 mm past the rear of the PCB.
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        result = bmesh.ops.bisect_plane(
            bm,
            geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
            dist=1e-5,
            plane_co=(0, 0, -8.9554),
            plane_no=(0, 0, 1),
            clear_inner=True,
        )
        rim = [
            e
            for e in result["geom_cut"]
            if isinstance(e, bmesh.types.BMEdge) and e.is_boundary
        ]
        bmesh.ops.holes_fill(bm, edges=rim)
        bm.to_mesh(ob.data)
        bm.free()
        ob.data.update()
    ob.data.materials.append(
        nickel if name != "hood" or index in [0, 1, 2, 3, 10] else thread
    )
    if name in ["male", "socket"]:
        ob.data.materials.append(shell)
        ob.data.materials.append(gold)
        xy = np.array(catalog[name]["contact_xy_mm"])
        for face in ob.data.polygons:
            x, y, z = face.center
            if (x - 26.5049) ** 2 < 20**2 and abs(y - 6.2992) < 4.0:
                if np.min((xy[:, 0] - x) ** 2 + (xy[:, 1] - y) ** 2) < (
                    0.32 if name == "male" else 0.68
                ) ** 2 and (z > 0.05 or z < -5):
                    face.material_index = 2
                elif z > -0.15 or z < -0.95:
                    face.material_index = 1
    return ob


# The source PCB display was a solid silhouette. Drill all J1 pads from the
# routed PCB's registered coordinates before inserting the actual trimmed solder tails.
board = bpy.data.objects["HD44 | routed board"]
installed = next(
    it.matrix_world.copy()
    for it in bpy.context.evaluated_depsgraph_get().object_instances
    if it.object.original == board and it.matrix_world.translation.x > 200
)
conversion = board.matrix_world @ installed.inverted()
j1 = json.loads((HERE.parent / "hub-chassis/board-datums.json").read_text())[
    "hub-interface"
]["parts"]["J1"]
cutter_mesh = bmesh.new()
for label, u, v, drill in j1["pads"]:
    world = Matrix.Translation((332 - u, 29.1, 133.3 - v)) @ Matrix.Rotation(
        math.pi / 2, 4, "X"
    )
    bmesh.ops.create_cone(
        cutter_mesh,
        cap_ends=True,
        cap_tris=False,
        segments=36,
        radius1=drill / 2,
        radius2=drill / 2,
        depth=4.0,
        matrix=conversion @ world,
    )
mesh = bpy.data.meshes.new("KiCad pad drills")
cutter_mesh.to_mesh(mesh)
cutter_mesh.free()
tool = bpy.data.objects.new("KiCad pad drills", mesh)
scene.collection.objects.link(tool)
# The original board may be instanced, with no editable instance on the view layer.
# Apply in its native local coordinates via a temporary scene-visible duplicate.
display = board.copy()
display.data = board.data.copy()
scene.collection.objects.link(display)
mod = display.modifiers.new(
    "Forty-four contact holes and two screwlock holes", "BOOLEAN"
)
mod.operation = "DIFFERENCE"
mod.solver = "EXACT"
mod.object = tool
bpy.context.view_layer.objects.active = display
bpy.ops.object.modifier_apply(modifier=mod.name)
board.data = display.data
bpy.data.objects.remove(tool, do_unlink=True)
bpy.data.objects.remove(display, do_unlink=True)
male = imported("male", 0, "Fixed PCB • 180-M44-113R001")
sock = imported("socket", 0, "Removable • 180-M44-203L001")
names = [
    "Lower casting",
    "Upper casting",
    "Unused entry clamp",
    "Cable clamp",
    "Parked clamp screw A",
    "Parked clamp screw B",
    "Cable clamp screw A",
    "Cable clamp screw B",
    "4-40 jack screw R",
    "4-40 jack screw L",
    "Opposite entry cover",
    "Housing screw R",
    "Housing screw L",
]
for i, name in enumerate(names):
    ob = imported("hood", i, name)
    if i in [3, 6, 7]:
        ob.location.z -= (
            2.55  # Working clamp setting, 0.05 mm floor allowance in the vendor shell.
        )
        ob["clamp_travel_from_vendor_step_mm"] = 2.55


def tube(name, path, radii, mat, segments=36, inside=0):
    path = np.array(path)
    radii = np.broadcast_to(radii, (len(path),))
    t = np.gradient(path, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    normal = (
        np.array([0.0, 0.0, 1.0])
        if np.max(abs(t[:, 2])) < 0.96
        else np.array([0.0, 1.0, 0.0])
    )
    b = np.cross(t, normal)
    b /= np.linalg.norm(b, axis=1)[:, None]
    c = np.cross(t, b)
    angles = np.arange(segments) * 2 * math.pi / segments
    ring = (
        b[:, None, :] * np.cos(angles)[None, :, None]
        + c[:, None, :] * np.sin(angles)[None, :, None]
    )
    vertices = (path[:, None, :] + radii[:, None, None] * ring).reshape(-1, 3).tolist()
    faces = []
    n = len(path)
    for i in range(n - 1):
        for j in range(segments):
            k = (j + 1) % segments
            faces.append(
                [
                    i * segments + j,
                    i * segments + k,
                    (i + 1) * segments + k,
                    (i + 1) * segments + j,
                ]
            )
    if inside:
        m = len(vertices)
        vertices.extend((path[:, None, :] + inside * ring).reshape(-1, 3).tolist())
        faces.extend([tuple(m + k for k in reversed(f)) for f in list(faces)])
        for i in [0, n - 1]:
            off = i * segments
            for j in range(segments):
                k = (j + 1) % segments
                f = [off + j, off + k, m + off + k, m + off + j]
                faces.append(f if i == n - 1 else list(reversed(f)))
    else:
        faces.extend(
            [
                tuple(reversed(range(segments))),
                tuple(range((n - 1) * segments, n * segments)),
            ]
        )
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(mat)
    mesh.update()
    return put(bpy.data.objects.new(name, mesh), name)


# Shims and M4-sized markings are not interchangeable with the 4-40 screw threads.
# One bent eyelet reaches the existing chassis bond lead. Its 6.4 mm eye
# retains material all around the 3.12 mm through-hole; the strip is 0.70 mm.
x0 = 276.4792
outline = [(256.5, -1.5), (269.0, -1.5), (273.0, -3.2), (x0, -3.2)]
outline.extend(
    (x0 + 3.2 * math.cos(t), 3.2 * math.sin(t))
    for t in np.linspace(-math.pi / 2, math.pi / 2, 41)[1:]
)
outline.extend([(273.0, 3.2), (269.0, 1.5), (256.5, 1.5)])
rawpts = [
    (x, 34.2 + np.clip((x - 264.0) / 4.0, 0.0, 1.0) * 0.3434 + offset, 123 + z)
    for offset in (0.0, 0.7)
    for x, z in outline
]
n = len(outline)
faces = [tuple(range(n)), tuple(reversed(range(n, 2 * n)))] + [
    (i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)
]
mesh = bpy.data.meshes.new("Bond strap")
mesh.from_pydata(rawpts, [], faces)
mesh.update()
mesh.materials.append(nickel)
strap = put(bpy.data.objects.new("Bond strap", mesh), "Formed chassis bond eyelet")
# Correct manifold orientation before drilling the nickel sheet.
bm = bmesh.new()
bm.from_mesh(mesh)
bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
bm.to_mesh(mesh)
bm.free()
bpy.ops.mesh.primitive_cylinder_add(
    vertices=72,
    radius=1.56,
    depth=3,
    location=(x0, 35, 123),
    rotation=(math.pi / 2, 0, 0),
)
tool = bpy.context.object
mod = strap.modifiers.new("4-40 eyelet bore", "BOOLEAN")
mod.operation = "DIFFERENCE"
mod.object = tool
bpy.context.view_layer.objects.active = strap
bpy.ops.object.modifier_apply(modifier=mod.name)
bpy.data.objects.remove(tool, do_unlink=True)
for x in [x0, 323.5208]:

    def sleeve(name, lo, hi, r, inner, facets=48):
        return tube(name, [[x, lo, 123], [x, hi, 123]], r, thread, facets, inner)

    sleeve("4-40 register shim", design.PANEL, design.PANEL + design.SHIM, 2.88, 1.49)
    sleeve(
        "SFSO4403NR • 3/16 AF",
        design.PANEL + design.SHIM,
        design.SOCKET,
        0.187 * 25.4 / math.sqrt(3),
        1.18,
        6,
    )
    sleeve(
        "4-40 panel shaft",
        design.PANEL + design.SHIM - 8.9,
        design.PANEL + design.SHIM,
        1.415,
        0,
    )
    shoulder = 34.5434 if x == x0 else 35.2434
    sleeve("Internal flat washer", shoulder - 0.50, shoulder, 2.9, 1.49)
    sleeve(
        "Internal 4-40 nut",
        shoulder - 2.08,
        shoulder - 0.50,
        0.187 * 25.4 / math.sqrt(3),
        1.17,
        6,
    )
boot = design.BOOT_BASE
tube(
    "Oblique overmoulded relief",
    boot + np.array([0, 5, 10, 15, 18])[:, None] * design.BOOT_AXIS,
    [7.85, 7.83, 7.15, 6.12, 5.75],
    rubber,
)
pts, _, _ = design.bezier(design.REST, np.linspace(0, 1, 241))
jacket = tube("1401A • exposed jacket", pts, design.OD / 2, pvc)
jacket["jacket_OD_mm"] = design.OD
jacket["terminated_contact_count"] = len([x for x in wire_schedule() if x[2]])
root["pin_map"] = "review/pin-to-pair.csv"
root["jacket_form"] = (
    "Unloaded study shape; verify real sag, bending and clamp compression."
)
root["fixed_and_removable"] = json.dumps(
    {
        "male_datum": design.MALE,
        "socket_datum": design.SOCKET,
        "hood_datum": design.HOOD,
        "span_mm": design.SPAN,
    }
)
scene.frame_set(350)
scene.render.filepath = ""
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(NATIVE), compress=True)
