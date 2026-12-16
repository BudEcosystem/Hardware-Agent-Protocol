"""Install only AX07 on a compatible open low-play scene. World millimetres, frame-independent."""

from pathlib import Path
import importlib.util
import json, math, struct, sys
from zipfile import ZipFile
import bpy
from mathutils import Matrix, Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[1]))
sys.path.insert(0, str(P))
import height_path
import iris_geometry as geom


def module(path, label):
    spec = importlib.util.spec_from_file_location(label, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pod = module(P.parent / "beam/pod_motion.py", "iris_shared_pod_motion")
PREFIX = "Iris drive | "
COL = "AX07 | rear saddle and iris transmission"
ANCHOR = {
    "crank": (-54, 77, 150),
    "rlink": (-44, 74, 150),
    "rslider": (-44, 74, 136),
    "fslider": (29, -30, 92.5),
    "flink": (29, -30, 89.7),
    "lever": (0, -32, 117),
}
COLORS = {
    "mount": (0.10, 0.23, 0.235),
    "rubber": (0.065, 0.074, 0.070),
    "metal": (0.53, 0.59, 0.59),
    "bronze": (0.53, 0.30, 0.135),
    "sheath": (0.085, 0.12, 0.11),
}


def material(name):
    label = PREFIX + name
    mat = bpy.data.materials.get(label)
    if not mat:
        mat = bpy.data.materials.new(label)
        mat.diffuse_color = (*COLORS[name], 1)
        mat.use_nodes = True
        p = mat.node_tree.nodes.get("Principled BSDF")
        p.inputs["Base Color"].default_value = (*COLORS[name], 1)
        p.inputs["Metallic"].default_value = (
            0.67 if name in ("metal", "bronze") else 0.08
        )
        p.inputs["Roughness"].default_value = (
            0.34 if name in ("metal", "bronze") else 0.42
        )
    return mat


def add_mesh(name, vs, fs, mat):
    mesh = bpy.data.meshes.new(PREFIX + name)
    mesh.from_pydata(vs, [], fs)
    mesh.update()
    obj = bpy.data.objects.new(PREFIX + name, mesh)
    bpy.data.collections[COL].objects.link(obj)
    mesh.materials.append(material(mat))
    return obj


def from_stl(name, data, mat):
    points = {}
    faces = []
    for _, _, _, *v, _a in struct.iter_unpack("<12fH", data[84:]):
        face = tuple(
            points.setdefault(tuple(v[i : i + 3]), len(points)) for i in (0, 3, 6)
        )
        if len(set(face)) == 3:
            faces.append(face)
    return add_mesh(name, list(points), faces, mat)


def bezier(seg, u):
    a, b, c, d = map(Vector, seg)
    v = 1 - u
    return v**3 * a + 3 * v * v * u * b + 3 * v * u * u * c + u**3 * d


def tube_data(points, outer, inner):
    """Transport a ring along the centreline. Both mating faces are real and closed."""
    vs = []
    fs = []
    n = 24
    tangent = (points[1] - points[0]).normalized()
    normal = Vector((1, 0, 0)) - (Vector((1, 0, 0)).dot(tangent)) * tangent
    normal.normalize()
    for i, pt in enumerate(points):
        t = (points[min(i + 1, len(points) - 1)] - points[max(0, i - 1)]).normalized()
        normal = (normal - t * normal.dot(t)).normalized()
        side = t.cross(normal)
        for radius in ((outer, inner) if inner else (outer,)):
            for j in range(n):
                a = 2 * math.pi * j / n
                vs.append(
                    tuple(pt + radius * (normal * math.cos(a) + side * math.sin(a)))
                )
    stride = n * (2 if inner else 1)
    for i in range(len(points) - 1):
        for j in range(n):
            u = i * stride + j
            v = i * stride + (j + 1) % n
            fs.append((u, v, v + stride, u + stride))
            if inner:
                fs.append((u + n, u + n + stride, v + n + stride, v + n))
    e = stride * (len(points) - 1)
    if inner:
        for j in range(n):
            k = (j + 1) % n
            fs.extend(((j, j + n, k + n, k), (e + j, e + k, e + k + n, e + j + n)))
    else:
        fs.extend((tuple(reversed(range(n))), tuple(e + j for j in range(n))))
    return vs, fs


def tube(name, points, outer, inner, mat):
    vs, fs = tube_data(points, outer, inner)
    return add_mesh(name, vs, fs, mat)


def path_points(path):
    return [bezier(s, t / 100) for s in path for t in range(100)] + [
        Vector(path[-1][-1])
    ]


def anchor(tag):
    return bpy.data.objects[PREFIX + "pivot " + tag]


def attach(o, tag):
    o.parent = anchor(tag)
    o.matrix_parent_inverse = Matrix.Translation(-Vector(ANCHOR[tag]))


def apply():
    if bpy.data.collections.get(COL):
        raise ValueError("AX07 variant already installed")
    scene = bpy.context.scene
    col = bpy.data.collections.new(COL)
    scene.collection.children.link(col)
    # Keep the six-sided captured M4 nut, side guides, existing compliant pod shoe and host casting.
    superseded = [
        "iris • " + n
        for n in (
            "saddle",
            "bearing",
            "drive stub",
            "crank wheel",
            "crank shaft",
            "crank clevis",
            "inner cable",
            "cable stop",
            "low-friction cable sheath",
            "ferrule",
        )
    ]
    superseded += [
        "Iris ferrule bracket",
        "Iris clevis",
        "Rear strap • iris",
        "Rear reaction jaw • iris",
        "Aperture iris • nut carrier",
    ]
    superseded += [
        o.name
        for o in scene.objects
        if o.name.startswith(("Side clamp cheek", "Front clamping jaw"))
        and abs(o.matrix_world.translation.z - 150) < 0.01
    ]
    assert len(superseded) == 18, superseded
    for n in superseded:
        bpy.data.objects.remove(bpy.data.objects[n], do_unlink=True)
    for tag, point in ANCHOR.items():
        e = bpy.data.objects.new(PREFIX + "pivot " + tag, None)
        col.objects.link(e)
        e.empty_display_size = 1
        e.location = point
    bpy.context.view_layer.update()
    with ZipFile(P / "cad/parts.zip") as z:
        spec = json.loads(z.read("parts.json"))
        for name, row in spec.items():
            obj = from_stl(name, z.read(row["stl"]), row["material"])
            obj["process"] = row["process"]
            obj["link_motion"] = row["motion"]
            if row["motion"] != "fixed":
                attach(obj, row["motion"])
    for n in ("Aperture iris lever", "Aperture lever tip"):
        attach(bpy.data.objects[n], "lever")
    points = path_points(height_path.BASE)
    for name, outer, inner, material_name in [
        ("Fixed 2 mm sheath with 1.04 mm lumen", 1, 0.52, "sheath"),
        ("Continuous 0.8128 mm inner core", 0.4064, 0, "metal"),
    ]:
        obj = tube(name, points, outer, inner, material_name)
        obj.shape_key_add(name="Neutral")
        for h in (-2.0, 2.0):
            key = obj.shape_key_add(name=f"Condenser {h:+.1f} mm")
            coords, _ = tube_data(path_points(height_path.matched(h)), outer, inner)
            key.data.foreach_set("co", [v for xyz in coords for v in xyz])
    for name, ori in [("rear", (0, 0, 1)), ("front", (0, -1, 0))]:
        obj = tube(
            name + " translating end wire",
            [Vector((0, 0, 0)), Vector(ori)],
            0.4064,
            0,
            "metal",
        )
        obj.location = points[0] if name == "rear" else points[-1]
    lift = bpy.data.objects.new(PREFIX + "condenser Z", None)
    col.objects.link(lift)
    lift.empty_display_size = 2
    carried = [
        "Condenser carrier",
        "Abbe condenser",
        "Condenser top lens",
        "Condenser • removable carrier arm",
    ]
    for o in list(col.objects):
        local = o.name.removeprefix(PREFIX)
        if local.startswith(
            (
                "pivot f",
                "pivot lever",
                "Band ",
                "Condenser collar",
                "front translating",
                "Front guide",
                "Front housing",
            )
        ):
            carried.append(o.name)
    for n in carried:
        o = bpy.data.objects[n]
        assert o.parent is None, ("already parented", n)
        o.parent = lift
    pod.install("Aperture iris")
    pose(0)
    return col


def height(height_mm):
    if not -2.0 <= height_mm <= 2.0:
        raise ValueError("AX09 requires a registered position within ±2 mm")
    bpy.data.objects[PREFIX + "condenser Z"].location.z = height_mm
    for n in (
        "Fixed 2 mm sheath with 1.04 mm lumen",
        "Continuous 0.8128 mm inner core",
    ):
        keys = bpy.data.objects[PREFIX + n].data.shape_keys.key_blocks
        for extreme in (-2.0, 2.0):
            keys[f"Condenser {extreme:+.1f} mm"].value = max(0.0, height_mm / extreme)
    bpy.context.view_layer.update()
    return height_mm


def pose(angle_deg):
    pin, (_, rear) = geom.rear_positions(angle_deg)
    phi = geom.lever_angle_deg(angle_deg)
    tip, (_, front) = geom.front_positions(phi)
    anchor("crank").rotation_euler.y = math.radians(angle_deg)
    e = anchor("rlink")
    e.location.x = pin[0]
    e.location.z = pin[1]
    e.rotation_euler.y = -math.asin((-44 - pin[0]) / geom.REAR_LINK_MM)
    anchor("rslider").location.z = rear
    anchor("fslider").location.y = front
    e = anchor("flink")
    e.location.y = front
    e.rotation_euler.z = math.atan2(tip[0] - 29, front - tip[1])
    anchor("lever").rotation_euler.z = math.radians(phi)
    bpy.data.objects[PREFIX + "rear translating end wire"].scale.z = (
        rear - 28 + 4 - 100.2
    )
    bpy.data.objects[PREFIX + "front translating end wire"].scale.y = 2.1 - (
        front + 24 - 4
    )
    pod.pose("Aperture iris", angle_deg)
    bpy.context.view_layer.update()
    return dict(
        angle_deg=angle_deg,
        wire_travel_mm=geom.wire_travel_mm(angle_deg),
        lever_deg=phi,
    )


if __name__ == "__main__":
    apply()
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if argv:
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(
            filepath=str(Path(argv[0]).resolve()), compress=True
        )
