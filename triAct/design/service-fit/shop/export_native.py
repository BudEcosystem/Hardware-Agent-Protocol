"""Extract fitted polymer blanks and keeper gauges from the current editable workstation."""

from pathlib import Path
import sys
import json
import hashlib
import math
import bpy
import bmesh
from mathutils import Matrix, Vector

out = Path(sys.argv[sys.argv.index("--") + 1])
out.mkdir(parents=True, exist_ok=True)
source = Path(bpy.data.filepath)
core = bpy.data.collections["Low-play | common 258-part cartridge"]
current = {o.get("service_fit_part"): o for o in core.all_objects}
original_scene = bpy.context.scene
original_scene.frame_set(350)
stations = {
    o.name: {
        "receiver": o["service_fit_variant"],
        "assembly": o.instance_collection.name,
    }
    for o in original_scene.objects
    if o.get("cartridge") == "shared rotary drive"
}
assert len(stations) == 9 and len(current) == 258
scene = bpy.data.scenes.new("Individual part inspection")
bpy.context.window.scene = scene
parts = {}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def part(key, src, lay="z", free=False):
    # Preserve evaluated source vertices and native local placement, then apply only
    # a rigid service-to-bed transform. The optional shape key is the free TPU article.
    o = src.copy()
    o.data = src.data.copy()
    scene.collection.objects.link(o)
    o.animation_data_clear()
    if free:
        o.data.shape_keys.key_blocks["Seated on nominal peak envelope"].value = 0
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    e = o.evaluated_get(graph)
    geo = e.to_mesh()
    geo.calc_loop_triangles()
    vertices = [e.matrix_world @ v.co for v in geo.vertices]
    faces = [tuple(t.vertices) for t in geo.loop_triangles]
    e.to_mesh_clear()
    bpy.data.objects.remove(o, do_unlink=True)
    rot = Matrix.Rotation(
        {"z": 0, "-z": math.pi, "x": math.pi / 2, "y": math.pi / 2}[lay],
        4,
        "X" if lay in ("-z", "y") else "Y",
    )
    points = [rot @ v for v in vertices]
    lo = Vector([min(v[i] for v in points) for i in range(3)])
    hi = Vector([max(v[i] for v in points) for i in range(3)])
    offset = Vector((-(hi.x + lo.x) / 2, -(hi.y + lo.y) / 2, -lo.z))
    geo = bpy.data.meshes.new(key)
    geo.from_pydata([v + offset for v in points], [], faces)
    geo.update()
    obj = bpy.data.objects.new(key, geo)
    scene.collection.objects.link(obj)
    bm = bmesh.new()
    bm.from_mesh(geo)
    bm.normal_update()
    open_edges = sum(not e.is_manifold for e in bm.edges)
    volume = bm.calc_volume(signed=False)
    bm.free()
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    path = out / (key + ".stl")
    bpy.ops.wm.stl_export(
        filepath=str(path),
        export_selected_objects=True,
        use_scene_unit=False,
        forward_axis="Y",
        up_axis="Z",
    )
    parts[key] = {
        "source_object": src.name,
        "triangles": len(faces),
        "raw_nonmanifold_edges": open_edges,
        "mesh_volume_mm3": round(volume, 4),
        "bed_xyz_mm": [round(float(q), 4) for q in hi - lo],
        "rotation_to_bed": lay,
        "bed_translation_after_rotation_mm": [round(float(q), 5) for q in offset],
        "free_cuff": free,
        "stl_sha256": sha(path),
    }
    bpy.data.objects.remove(obj, do_unlink=True)


for name, key, lay in [
    ("Housing • warm pearl jacket", "E01-common-jacket", "z"),
    ("Housing • undercut service bezel", "E02-service-bezel", "z"),
    ("Cartridge | Seat with four-way lead comb", "E03-current-piloted-motor-deck", "z"),
    ("Cartridge | Removable thumb cap", "E04-clutch-thumb-cap", "x"),
    ("Release • recessed escutcheon", "E05-clutch-escutcheon", "x"),
    ("Housing • rear parting seal", "E06-rear-seal", "z"),
    ("Housing • dial reveal", "E07-dial-reveal", "z"),
    ("Stay • body key", "R01-body-key", "z"),
    ("Stay • slotted rail -1", "R02-rail-profile", "x"),
    ("Stay • cross tie", "R03-cross-tie", "z"),
    ("Stay • compliant shoe", "R04-compliant-shoe", "z"),
    ("Stay • captive rail guide", "R05-clamp-guide", "z"),
    ("Stay • clamp washer", "R06-clamp-washer", "z"),
]:
    part(key, current[name], lay)
part("E01C-AX09-two-hole-jacket", bpy.data.objects["CL | two-hole stationary jacket"])
for kind, co in (
    ("small", "Cup.Small | Cup"),
    ("fine", "Pod | Cup"),
    ("coarse", "Cup.Coarse | Cup"),
):
    objs = {o.name.split(" • ", 1)[1]: o for o in bpy.data.collections[co].all_objects}
    # Keep fork, tongue and thumb pad as separate mating references. The pressed
    # stop and spring-ball package are bought/fitted hardware, not plastic prints.
    for role, label in [
        ("ribbed cuff", "free-cuff"),
        ("integral keyed cup", "body"),
        ("captive fork", "keeper"),
        ("pull tongue", "tongue"),
        ("keeper pull", "grip"),
    ]:
        src = next(v for n, v in objs.items() if n == role or n.startswith(role + "."))
        part("C-" + kind + "-" + label, src, free=(role == "ribbed cuff"))
(out / "native-index.json").write_text(
    json.dumps(
        {
            "source": source.name,
            "source_sha256": sha(source),
            "stations": stations,
            "parts": parts,
        },
        indent=2,
    )
    + "\n"
)
