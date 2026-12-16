"""Saved-workstation geometry for the label camera, full projection cone and six independent rendered labels."""

from pathlib import Path
import bpy, sys, re, json, hashlib, math
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from bpy_extras.object_utils import world_to_camera_view

D = Path(__file__).resolve().parent
OUT = D / "review"
DES = D.parents[1] / "design"
sys.path.insert(0, str(DES / "magazine-travel"))
from build import box, circle, boolean

sys.path.insert(0, str(DES))
from slide_path import local_mesh, contains_center

SOURCE = DES / "hub-chassis/review/Installed-workstation.blend"
MM = 25.4 / 600 * 10
TARGET = Vector((-26, -32, 156.635))
FRONT = Vector((-112, -84, 233))
AWAY = (FRONT - TARGET).normalized()
HOST = "Installed system"


def mesh(name, v, f):
    m = bpy.data.meshes.new(name)
    m.from_pydata(v, [], f)
    m.update()
    return m


def ob(name, data):
    o = bpy.data.objects.new(name, data)
    col.objects.link(o)
    return o


def material(name, color):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    return m


def assign(q, mat):
    for c in list(q.users_collection):
        c.objects.unlink(q)
    col.objects.link(q)
    q.data.materials.append(mat)
    q.color = mat.diffuse_color
    return q


def cube(name, p, sz, mat, rotate=False):
    q = box(
        "Reader | " + name, *[s for xyz, size in zip((0, 0, 0), sz) for s in (-size / 2, size / 2)]
    )
    q.location = p
    if rotate:
        q.rotation_euler = Vector((0, 0, 1)).rotation_difference(AWAY).to_euler()
    return assign(q, mat)


def drum(name, p, r, length, v, mat):
    q = circle("Reader | " + name, 0, 0, r, 0, length, 48)
    q.location = p
    q.rotation_euler = Vector((0, 0, 1)).rotation_difference(Vector(v)).to_euler()
    return assign(q, mat)


def geometry(q, mat):
    v = []
    f = []
    cell = D / "review/labels" / (q + ".svg")
    for x, y in re.findall(r"M(\d+) (\d+)h1v1h-1z", cell.read_text()):
        x = (int(x) - 14.5) * MM
        y = (14.5 - int(y)) * MM
        i = len(v)
        v.extend(((x, y, 0), (x + MM, y, 0), (x + MM, y - MM, 0), (x, y - MM, 0)))
        f.append((i, i + 3, i + 2, i + 1))
    m = mesh("Canonical cells " + q, v, f)
    m.materials.append(mat)
    return m


def tree(p):
    if "tree" not in p:
        p["tree"] = BVHTree.FromPolygons(p["v"], p["f"], all_triangles=True)
    return p["tree"]


def measure(sc, reg, fit_obs):
    data = []
    cache = {}
    seen = set()
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        q = inst.object
        if (
            q.type not in ("MESH", "CURVE", "FONT")
            or q.hide_render
            or q.name.startswith(("Studio", "Ground"))
        ):
            continue
        m = np.asarray(inst.matrix_world)
        key = q.original.as_pointer(), m.tobytes()
        if key in seen:
            continue
        seen.add(key)
        v, f = local_mesh(q, cache)
        if not len(v):
            continue
        w = v @ m[:3, :3].T + m[:3, 3]
        data.append(
            dict(
                name=q.name,
                v=w,
                f=f,
                lo=w.min(0),
                hi=w.max(0),
                new=q.original in set(col.objects) and q.name.startswith("Reader |"),
            )
        )
    others = [p for p in data if not p["new"]]
    fixed = [p for p in data if p["new"]]
    clash = []

    def crosses_or_contains(a, b):
        if tree(a).overlap(tree(b)):
            return True
        for outer, inner in ((a, b), (b, a)):
            vertices = inner["v"]
            sel = np.all((vertices > outer["lo"]) & (vertices < outer["hi"]), axis=1)
            if any(contains_center(tree(outer), v, v) for v in vertices[sel]):
                return True
        return False

    for item in fixed:
        for t in others:
            if np.any(item["lo"] > t["hi"]) or np.any(item["hi"] < t["lo"]):
                continue
            if crosses_or_contains(item, t):
                clash.append([item["name"], t["name"]])
    if not fit_obs:
        return len(others), clash, []
    # Every ray connecting a 3 mm square aperture to the complete 12.277 mm code fits inside this convex hull.
    # Rays are stopped just above the printed slide surface to exclude the intended target itself.
    a = np.array(
        [
            np.array(TARGET) + [x * 29 * MM / 2, y * 29 * MM / 2, 0.03]
            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    )
    u = Vector((1, 0, 0))
    u = (u - u.dot(AWAY) * AWAY).normalized()
    v = AWAY.cross(u)
    b = np.array(
        [
            np.array(FRONT + 1.5 * x * u + 1.5 * y * v)
            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    )
    import bmesh

    bm = bmesh.new()
    for p in np.vstack((a, b)):
        bm.verts.new(p)
    bmesh.ops.convex_hull(bm, input=list(bm.verts))
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.verts.index_update()
    vv = np.array([k.co[:] for k in bm.verts])
    ff = np.array([[k.index for k in fa.verts] for fa in bm.faces])
    bm.free()
    cone = BVHTree.FromPolygons(vv, ff, all_triangles=True)
    occluded = []
    for t in others + [p for p in fixed if "lens envelope" not in p["name"]]:
        if np.any(vv.min(0) > t["hi"]) or np.any(vv.max(0) < t["lo"]):
            continue
        candidates = t["v"][np.all((t["v"] > vv.min(0)) & (t["v"] < vv.max(0)), axis=1)]
        if (
            any(contains_center(cone, p, p) for p in candidates)
            or cone.overlap(tree(t))
            or (
                np.all(vv.mean(0) > t["lo"])
                and np.all(vv.mean(0) < t["hi"])
                and contains_center(tree(t), vv.mean(0), vv.mean(0))
            )
        ):
            occluded.append(t["name"])
    return len(others), clash, occluded


def main():
    global col
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    s = bpy.context.scene
    s.frame_set(312)
    col = bpy.data.collections.new("Slide identity station")
    s.collection.children.link(col)
    # Register a terminal, seated glass and park the X carriage fully withdrawn.
    for name in (
        "Slide transfer X",
        "Slide transfer Y",
        "Slide jaw near",
        "Slide jaw far",
        "Slide retainer flexure",
        "Specimen slide on stage",
    ):
        q = bpy.data.objects[name]
        v = q.location.copy()
        q.animation_data_clear()
        q.location = v
    bpy.data.objects["Slide transfer X"].location.x = -174
    bpy.data.objects["Slide transfer Y"].location.y = 0
    bpy.data.objects["Slide identifier"].hide_render = True
    graphite = material("Reader graphite", (0.07, 0.10, 0.11))
    metal = material("Reader brushed metal", (0.45, 0.49, 0.49))
    teal = material("Reader mount", (0.14, 0.41, 0.46))
    white = material("Label stock", (0.95, 0.95, 0.94))
    black = material("Carbon transfer", (0.007, 0.007, 0.007))
    drum("Edmund 59-870 lens envelope", FRONT, 16.5, 40.5, AWAY, graphite)
    body = FRONT + 55.5 * AWAY
    cube("C3CMOS04100KPA body", body, (29, 29, 30), teal, True)
    cube("USB service envelope", FRONT + 81 * AWAY, (17, 14, 21), graphite, True)
    foot = cube("removable bench foot", (-162, -218, 5), (56, 50, 10), graphite)
    for x in (-182, -142):
        for y in (-235, -201):
            boolean(foot, circle("Bench M5 through drill", x, y, 2.75, -1, 11), "DIFFERENCE")
    cube("fixed mast", (-162, -218, 144), (16, 16, 268), metal)
    cube("cantilever", (-162, -182, 274), (16, 84, 12), metal)
    rotation = Vector((0, 0, 1)).rotation_difference(AWAY)

    def at(x, y, z):
        return body + rotation @ Vector((x, y, z))

    def rod(name, a, b, r, material):
        return drum(name, a, r, (b - a).length, (b - a).normalized(), material)

    lower = cube("camera saddle", at(0, -17, 0), (40, 4.6, 18), teal, True)
    top = cube("removable clamp cap", at(0, 17, 0), (40, 4.6, 18), teal, True)
    for sign in (-1, 1):
        post = cube("side clamp post", at(sign * 17.25, 0, 0), (5.0, 29.4, 18), teal, True)
        # Two M3 through bolts capture a 29 mm square camera against four thin liners.
        start = at(sign * 17.25, -23, 0)
        end = at(sign * 17.25, 23, 0)
        for part in (lower, post, top):
            boolean(part, rod("M3 clearance drill", start, end, 1.65, metal), "DIFFERENCE")
        rod("M3 clamp shoulder", at(sign * 17.25, -21, 0), at(sign * 17.25, 19.3, 0), 1.5, metal)
        rod("M3 clamp head", at(sign * 17.25, 19.3, 0), at(sign * 17.25, 21.5, 0), 2.75, metal)
        cube("compliant side shim", at(sign * 14.625, 0, 0), (0.25, 23, 14), graphite, True)
        cube("compliant face shim", at(0, sign * 14.6, 0), (23, 0.2, 14), graphite, True)
        rod("LED mount rail", at(sign * 23, 0, 0), at(sign * 23, 0, -32), 2.8, metal)
        cube("LED rail clamp", at(sign * 21, 0, 0), (7, 8, 8), teal, True)
        drum("cross polarized illumination", at(sign * 23, 0, -42), 4, 13, AWAY, metal)
    rod("camera positioning stem", Vector((-162, -142, 274)), at(0, -19.3, 0), 5.2, teal)
    # Print faces are at or below the previous diagram's human marking envelope.
    tokens = json.loads((OUT / "labels/tokens.json").read_text())
    ids = [t["uid"] for t in tokens]
    stage = bpy.data.objects["Specimen slide on stage"]
    backing = box(
        "Stage label quiet zone",
        -0.5 * 29 * MM,
        0.5 * 29 * MM,
        -0.5 * 29 * MM,
        0.5 * 29 * MM,
        0,
        0.018,
    )
    backing.location = (-26, 0, 0.616)
    backing.parent = stage
    backing.data.materials.append(white)
    for c in list(backing.users_collection):
        c.objects.unlink(backing)
    col.objects.link(backing)
    mset = {k: geometry(k, black) for k in ids}
    mark = ob("Stage UID mark", mset[ids[3]])
    mark.parent = stage
    mark.location = (-26, 0, 0.635)
    for q in list(bpy.data.objects):
        if q.name.startswith("Label • scan bars"):
            q.hide_render = True
    lift = bpy.data.objects["Magazine Z indexing carriage"]
    for idx, k in enumerate(ids):
        if idx == 3:
            continue
        board = backing.copy()
        board.data = backing.data.copy()
        col.objects.link(board)
        board.parent = lift
        board.location = (-26, 0, 156 + (idx - 3) * 7.5 + 0.531)
        block = ob("Shelved " + k, mset[k])
        block.parent = lift
        block.location = board.location + Vector((0, 0, 0.019))
    s.frame_set(1)
    bpy.context.view_layer.update()
    count, clash, occluded = measure(s, mark, True)
    print("STATIC", count, clash, "sight", occluded, flush=True)
    cam = bpy.data.cameras.new("Dedicated C-mount reader")
    cam.lens = 16
    cam.sensor_width = 7.795
    cam.sensor_fit = "HORIZONTAL"
    cam.clip_start = 95
    cam.clip_end = 470
    view = ob("Camera | Slide label", cam)
    view.location = FRONT + 24.42 * AWAY
    view.rotation_euler = (-AWAY).to_track_quat("-Z", "Y").to_euler()
    s.camera = view
    # Clip the camera's own housing at the entrance pupil; it is a separate physical model.
    for q in col.objects:
        if q.name.startswith(
            (
                "Reader | Edmund",
                "Reader | C3",
                "Reader | USB",
                "Reader | cross polarized",
                "Reader | camera positioning",
            )
        ):
            q.hide_render = True
    s.render.engine = "BLENDER_WORKBENCH"
    sh = s.display.shading
    sh.light = "FLAT"
    sh.color_type = "MATERIAL"
    sh.show_shadows = False
    sh.show_cavity = False
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "BW"
    s.render.resolution_x = 2688
    s.render.resolution_y = 1536
    s.render.resolution_percentage = 100
    s.display.render_aa = "5"
    s.view_settings.view_transform = "Standard"
    bpy.context.view_layer.update()
    coords = []
    for x, y in ((-1, 1), (1, 1), (1, -1), (-1, -1)):
        q = world_to_camera_view(s, view, TARGET + Vector((x * 10.5 * MM, y * 10.5 * MM, 0)))
        coords.append([q.x * 2688, (1 - q.y) * 1536])
    hardware_bounds = {
        q.name: [
            np.min([list(q.matrix_world @ Vector(v)) for v in q.bound_box], 0).tolist(),
            np.max([list(q.matrix_world @ Vector(v)) for v in q.bound_box], 0).tolist(),
        ]
        for q in col.objects
        if q.name.startswith("Reader |")
    }
    out = dict(
        hardware_bounds_mm=hardware_bounds,
        schema="triact.slide-station-fit/1",
        baseline_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        host_members=count,
        hardware_clashes=clash,
        full_label_cone_occluders=occluded,
        front_mm=list(FRONT),
        label_center_mm=list(TARGET),
        working_distance_mm=(FRONT - TARGET).length,
        angle_off_normal_deg=math.degrees(math.acos(AWAY.z)),
        shape=[1536, 2688],
        corners_px=coords,
        stage_frame=312,
        physical_limits="Native RAW capability, distortion, mount registration, polarized illumination, focus across the tilted field and arm stiffness require hardware qualification.",
    )
    (OUT / "station-fit.json").write_text(json.dumps(out, indent=2) + "\n")
    for uid in ids:
        mark.data = mset[uid]
        s.render.filepath = str(OUT / (uid + ".png"))
        bpy.ops.render.render(write_still=True)
    mark.data = mset[ids[3]]
    for q in col.objects:
        if q.name.startswith("Reader |"):
            q.hide_render = False
    layout = bpy.data.cameras.new("Reader layout review")
    layout.type = "ORTHO"
    layout.ortho_scale = 560
    layout.clip_end = 3000
    overview = ob("Camera | reader layout", layout)
    overview.location = (-450, -830, 535)
    overview.rotation_euler = (
        (Vector((-44, -84, 155)) - overview.location).to_track_quat("-Z", "Y").to_euler()
    )
    s.camera = overview
    s.render.image_settings.color_mode = "RGB"
    s.render.resolution_x = 1350
    s.render.resolution_y = 950
    s.display.shading.light = "STUDIO"
    s.display.shading.show_shadows = True
    s.display.shading.show_cavity = True
    s.render.filepath = str(OUT / "station-layout.png")
    bpy.ops.render.render(write_still=True)
    s.render.filepath = "//"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Slide-identity.blend"), compress=True)
    if clash or occluded:
        raise RuntimeError("See station-fit.json")


if __name__ == "__main__":
    main()
