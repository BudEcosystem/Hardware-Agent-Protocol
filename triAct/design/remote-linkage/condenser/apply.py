"""Patch the open low-play workstation, preserving all nine drive placements."""

from pathlib import Path
import importlib.util
from mathutils import Matrix
import math
import struct
import sys
import bpy

HERE = Path(__file__).resolve().parent
VARIANT = "Link | condenser short reaction stay"
FORK = "Condenser | integral short fork"
BRIDGE = "Condenser | yoke bridge and M4 seat"
KEEPER = "Condenser | lower yoke keeper"
SCREWS = ("Condenser | front yoke clamp M3", "Condenser | rear yoke clamp M3")
REMOVED = (
    "Stay • body key",
    "Stay • slotted rail -1",
    "Stay • slotted rail 1",
    "Stay • cross tie",
)
SHIFTED = (
    "Stay • compliant shoe",
    "Stay • clamp washer",
    "Stay • captive rail guide",
    "Stay • M4 clamping stud",
    "Stay • flush M4 cap",
)
HOST_REPLACED = (
    "Condenser • shoe support",
    "Condenser height • nut carrier",
    "Condenser height • captive M4 nut",
    "Condenser height • shoe guide",
    "Condenser height • shoe guide.001",
)


def from_stl(file, name, coll, material):
    stream = (HERE / "cad" / (file + ".stl")).read_bytes()
    count = struct.unpack_from("<I", stream, 80)[0]
    assert len(stream) == 84 + 50 * count, (file, count)
    points = {}
    faces = []
    for off in range(84, len(stream), 50):
        coords = struct.unpack_from("<9f", stream, off + 12)
        points3 = (coords[0:3], coords[3:6], coords[6:9])
        faces.append(tuple(points.setdefault(p, len(points)) for p in points3))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(list(points), [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    obj.data.materials.append(material)
    return obj


def drilled_jacket(source, group):
    # All machining is on the condenser-specific retrofit jacket.
    copy = source.copy()
    copy.data = source.data.copy()
    copy.name = "CL | two-hole stationary jacket"
    temp = bpy.context.scene.collection
    temp.objects.link(copy)
    tools = []
    for x in (-6.65, 6.65):
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=72,
            radius=1.12,
            depth=9,
            location=(x, -25.4, 24),
            rotation=(math.pi / 2, 0, 0),
        )
        cutter = bpy.context.object
        tools.append(cutter)
        op = copy.modifiers.new("Saddle M2 clearance", "BOOLEAN")
        op.operation = "DIFFERENCE"
        op.solver = "EXACT"
        op.object = cutter
    dg = bpy.context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(copy.evaluated_get(dg), depsgraph=dg)
    copy.modifiers.clear()
    copy.data = baked
    group.objects.link(copy)
    temp.objects.unlink(copy)
    for cutter in tools:
        bpy.data.objects.remove(cutter, do_unlink=True)
    return copy


def motion_model():
    name = "condenser_rotary_model"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, HERE.parent / "beam/pod_motion.py"
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def install_motion():
    """Wrap rotating objects of the *existing modified* AX09 station only."""
    station = "Condenser height"
    root = bpy.data.objects[station]
    if root.get("local_link_drive"):
        return
    variant = root.instance_collection
    assert variant.name == VARIANT
    motion = motion_model()
    out = bpy.data.collections.new(motion.label(station, "output parts"))
    motor = bpy.data.collections.new(motion.label(station, "input parts"))
    for group in list(variant.children):

        def receiver(part):
            name = part.get("service_fit_part", "")
            if name in motion.OUT or name.startswith(
                ("Handwheel •", "Sensor • code strip")
            ):
                return out
            if name in motion.MOTOR:
                return motor
            return None

        movers = [
            (obj, receiver(obj)) for obj in group.objects if receiver(obj) is not None
        ]
        if not movers:
            continue
        fixed = bpy.data.collections.new("CL fixed | " + group.name)
        moved = {o for o, _ in movers}
        for obj in group.objects:
            if obj not in moved:
                fixed.objects.link(obj)
        for obj, target in movers:
            target.objects.link(obj)
        variant.children.link(fixed)
        variant.children.unlink(group)
    assert len(motor.objects) == 3 and len(out.objects) == 39
    cups = [o for o in variant.objects if o.instance_collection]
    assert len(cups) == 1 and cups[0].name == "Installed • small cup"
    variant.objects.unlink(cups[0])
    out.objects.link(cups[0])
    for label, collection in (("output carrier", out), ("motor carrier", motor)):
        carrier = bpy.data.objects.new(motion.label(station, label), None)
        carrier.instance_type = "COLLECTION"
        carrier.instance_collection = collection
        carrier.empty_display_size = 1
        variant.objects.link(carrier)
    host = bpy.data.objects.new("Condenser | native height knob rotation", None)
    bpy.data.collections["Link | condenser bridge on gearbox yoke"].objects.link(host)
    host.empty_display_size = 1
    host.location = root.matrix_world.translation
    # X is the physical pinion axis. The condenser pod points along world -X.
    assert abs(root.matrix_world[0][2] + 1) < 1e-5
    for name in ("Condenser height • 16 mm grip", "Condenser • pinion shaft"):
        o = bpy.data.objects[name]
        assert not o.parent
        o.parent = host
        o.matrix_parent_inverse = Matrix.Translation(-host.location)
    root["local_link_drive"] = True
    pose(0.0)


def pose(angle_deg):
    """Set the physical AX09 output angle about pod +Z at its existing mount."""
    angle = float(angle_deg)
    if not math.isfinite(angle):
        raise ValueError("Finite condenser spindle angle required")
    install_motion()
    motion_model().pose("Condenser height", angle)
    bpy.data.objects[
        "Condenser | native height knob rotation"
    ].rotation_euler.x = -math.radians(angle)
    bpy.context.view_layer.update()
    return angle


def apply():
    pod = bpy.data.objects["Condenser height"]
    if pod.instance_collection.name == VARIANT:
        install_motion()
        return pod.instance_collection
    original = pod.instance_collection
    assert original.name == "Low-play | small receiver"
    source = original.children["Low-play | common 258-part cartridge"]
    variant = bpy.data.collections.new(VARIANT)
    for obj in original.objects:
        variant.objects.link(obj)
    group = bpy.data.collections.new("Link | condenser enclosure and stay")
    variant.children.link(group)
    for family in source.children:
        if "Enclosure, controls and stay" not in family.name:
            variant.children.link(family)
            continue
        seen = set()
        for part in family.objects:
            name = part["service_fit_part"]
            if name in REMOVED:
                seen.add(name)
            elif name == "Housing • warm pearl jacket":
                drilled_jacket(part, group)
            elif name in SHIFTED:
                copy = part.copy()
                copy.name = "CL | " + name
                copy.location.y += 15
                group.objects.link(copy)
                seen.add(name)
            else:
                group.objects.link(part)
        assert seen == set(REMOVED + SHIFTED)
    dark = bpy.data.objects["LP | Stay • slotted rail -1"].data.materials[0]
    bright = bpy.data.objects["LP | Stay • flush M4 cap"].data.materials[0]
    fork = from_stl("short-fork", FORK, group, dark)
    fork["assembly_group"] = "Mount"
    for file, name, mat in (
        ("nutplate", "Condenser | internal saddle nutplate", dark),
        ("m2-left", "Condenser | left saddle screw M2", bright),
        ("m2-right", "Condenser | right saddle screw M2", bright),
    ):
        from_stl(file, name, group, mat)["assembly_group"] = "Mount"
    pod.instance_collection = variant
    fixed = bpy.data.collections.new("Link | condenser bridge on gearbox yoke")
    bpy.context.scene.collection.children.link(fixed)
    from_stl("upper-bridge", BRIDGE, fixed, dark)
    from_stl("lower-keeper", KEEPER, fixed, dark)
    for name, file in zip(SCREWS, ("m3-front", "m3-rear")):
        from_stl(file, name, fixed, bright)
    for name in HOST_REPLACED:
        bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)
    bpy.context.view_layer.update()
    install_motion()
    return variant


if __name__ == "__main__":
    apply()
    if "--" in sys.argv:
        path = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
