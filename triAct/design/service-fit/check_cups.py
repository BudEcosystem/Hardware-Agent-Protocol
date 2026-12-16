"""Check the full cutter-free insertion, keeper/pin access and rotation of all three docked cup families."""

import hashlib, json, sys
from pathlib import Path
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent))
from cup_interface import Shape, check

scene = bpy.context.scene
active = list(scene.objects)
shaft = Shape.from_object(bpy.data.objects["Spindle | 01 Integral output spindle"])
core = {
    o.name: Shape.from_object(o)
    for o in active
    if o.type == "MESH"
    and o.name.startswith(
        ("Stay •", "Housing •", "Release • clutch selector", "Cable port")
    )
}
# Existing test splits the male nose and head into two records. Both now belong to one solid.
core["Output • positive drive hex"] = shaft
core["Output • headed keeper post"] = shaft
fine = bpy.data.collections.new("Temporary assembled fine cup subset")
for o in active:
    if o.get("assembly_group") == "Cup" and o.type == "MESH":
        fine.objects.link(o)
assert fine.all_objects
results = {}
try:
    for k, c in [
        ("fine", fine),
        ("small", bpy.data.collections["Cup.Small"]),
        ("coarse", bpy.data.collections["Cup.Coarse"]),
    ]:
        scene.collection.children.link(c)
        bpy.context.view_layer.update()
        results[k] = check(c, core, k)
        scene.collection.children.unlink(c)
finally:
    bpy.data.collections.remove(fine)
file = Path(bpy.data.filepath)
(P / "review/three-cups.json").write_text(
    json.dumps(
        dict(
            native_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
            changed_shaft_tested_in_full=True,
            fixed_casing_and_port_objects=len(core) - 2,
            families=results,
        ),
        indent=2,
    )
    + "\n"
)
print("THREE CUPS", results)
