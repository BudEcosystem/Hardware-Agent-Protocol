"""Check all nine installed stay interfaces in the saved Blender assembly.

Run from triAct/design with blender -b review/TriAct.blend --python-exit-code 1
-P mount_check.py. The check reads evaluated world meshes at installed frame 1.
"""

import hashlib
import json
import math
import sys
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cup_interface import key_probe  # noqa: E402
from slide_path import (
    contains_center,
    local_mesh,
    triangle_intersects_box,
)  # noqa: E402

SUPPORTS = {
    "Focus • fine": "fine • foot to stay",
    "Focus • coarse": "coarse • foot to stay",
    "Stage X": "Stage X • shoe riser",
    "Stage Y": "Stage Y • shoe riser",
    "Nosepiece index": "Turret • articulated support",
    "Illumination level": "Lamp • top return",
    "Aperture iris": "iris • saddle",
    "Optical path selector": "beam selector • saddle",
    "Condenser height": "Condenser • shoe support",
}


def world_parts():
    scene = bpy.data.scenes["02 · Installed workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(1)
    meshes, seen, parts, cartridges = {}, set(), [], {}
    for ins in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = ins.object
        if not ins.is_instance or obj.hide_render:
            continue
        matrix = np.asarray(ins.matrix_world)
        instance_path = [i for i in ins.persistent_id if i != 2147483647]
        instance_root = instance_path[-1]
        if obj.get("cartridge") == "shared rotary drive":
            cartridges[obj.name] = (instance_root, matrix)
        if obj.type not in {"MESH", "CURVE", "FONT"}:
            continue
        key = (obj.original.as_pointer(), matrix.tobytes())
        if key in seen:
            continue
        seen.add(key)
        local, faces = local_mesh(obj, meshes)
        if not len(faces):
            continue
        xyz = local @ matrix[:3, :3].T + matrix[:3, 3]
        parts.append(
            SimpleNamespace(
                name=obj.name,
                xyz=xyz,
                faces=faces,
                low=xyz.min(0),
                high=xyz.max(0),
                matrix=matrix,
                tree=None,
                instance_root=instance_root,
                group=obj.get("assembly_group"),
                motion=obj.get("cup_motion"),
            )
        )
    assert set(cartridges) == set(SUPPORTS)
    assert len({idx for idx, _ in cartridges.values()}) == len(SUPPORTS)
    return parts, cartridges


def surface(p):
    if p.tree is None:
        p.tree = BVHTree.FromPolygons(
            p.xyz.tolist(), p.faces.tolist(), all_triangles=True
        )
    return p.tree


def in_station(p, carrier):
    return (p.xyz - carrier.matrix[:3, 3]) @ carrier.matrix[:3, :3]


def in_range(a, b):
    return np.all(a.low <= b.high) and np.all(b.low <= a.high)


def nearest(parts, name, carrier):
    candidates = [p for p in parts if p.name == name]
    assert len(candidates) == len(SUPPORTS), name
    return min(
        candidates,
        key=lambda p: np.linalg.norm((p.low + p.high) / 2 - carrier.matrix[:3, 3]),
    )


def radius_at_height(p, m, height, angle):
    ray = m[:3, :3] @ np.array([math.cos(angle), math.sin(angle), 0])
    start = m[:3, 3] + height * m[:3, 2]
    _, _, face, dist = surface(p).ray_cast(start, ray, 15)
    assert face is not None, (p.name, height)
    return dist


def corridor(m, z0, z1, radius, parts, exclude):
    ring = [
        [radius * math.cos(a), radius * math.sin(a), z]
        for z in (z0, z1)
        for a in np.arange(48) * math.tau / 48
    ]
    xyz = np.asarray(ring) @ m[:3, :3].T + m[:3, 3]
    faces = [list(reversed(range(48))), list(range(48, 96))]
    faces.extend([i, (i + 1) % 48, (i + 1) % 48 + 48, i + 48] for i in range(48))
    tree = BVHTree.FromPolygons(xyz.tolist(), faces)
    box = SimpleNamespace(low=xyz.min(0), high=xyz.max(0))
    center = (box.low + box.high) / 2
    for p in parts:
        if p is exclude or not in_range(p, box):
            continue
        bvh = surface(p)
        assert not tree.overlap(bvh) and not contains_center(bvh, center, center), (
            p.name,
            "occupied screw or tool path",
            z0,
            z1,
        )
        # Catch an obstacle entirely contained inside the cylindrical probe.
        q = (p.xyz[0] - m[:3, 3]) @ m[:3, :3]
        assert not (z0 < q[2] < z1 and np.linalg.norm(q[:2]) < radius - 0.01), (
            p.name,
            "contained in corridor",
        )


def keeper_service(parts, cartridge, name):
    """Continuous swept AABBs, in the installed cartridge's coordinate frame."""
    instance_root, matrix = cartridge
    rotation, origin = matrix[:3, :3], matrix[:3, 3]
    drawer = [
        p for p in parts if p.instance_root == instance_root and p.motion == "keeper"
    ]
    assert len(drawer) == 6, (name, "incomplete keeper")
    stroke = 13.2
    pull = np.array([stroke, 0, 0])
    boxes = []
    for p in drawer:
        xyz = (p.xyz - origin) @ rotation
        lower, upper = xyz.min(0), xyz.max(0)
        boxes.append((p.name, lower, upper + pull))
        if p.name.endswith("keeper pull"):
            probe = key_probe((lower[0] + upper[0]) / 2)

    # Seated pin moves with the keeper. Enter/leave from +Y with the tip
    # initially at +36 mm. Screen both closed and open end positions.
    boxes.append(("pin on pull stroke", probe.lo, probe.hi + pull))
    approach = np.array([0, probe.hi[1] - probe.lo[1], 0])
    for end in (np.zeros(3), pull):
        boxes.append(
            ("straight pin insertion", probe.lo + end, probe.hi + end + approach)
        )

    for tag, lo, hi in boxes:
        # Broad phase in world axes, then test all candidate surface triangles
        # against the unshrunk swept box in cartridge axes, including enclosure.
        corners = np.array(list(product(*zip(lo, hi)))) @ rotation.T + origin
        bounds = SimpleNamespace(low=corners.min(0), high=corners.max(0))
        center = ((hi + lo) / 2) @ rotation.T + origin
        for p in parts:
            # cup_interface.py tests the six moving parts, mating cartridge and
            # pin against one another on their actual surfaces.
            if (p.instance_root == instance_root and p.group) or not in_range(
                p, bounds
            ):
                continue
            xyz = (p.xyz - origin) @ rotation
            if np.any(xyz.max(0) < lo) or np.any(xyz.min(0) > hi):
                continue
            assert not triangle_intersects_box(
                xyz[p.faces], lo, hi
            ) and not contains_center(surface(p), center, center), (
                name,
                tag,
                p.name,
                "occupied keeper service envelope",
            )
    return {
        "keeper_parts_screened": len(drawer),
        "closed_pin_x_mm": round(float((probe.lo[0] + probe.hi[0]) / 2), 2),
        "external_service_envelopes_clear": True,
    }


def check():
    parts, cartridges = world_parts()
    by_name = {p.name: p for p in parts}
    stations = {}
    for name, support in SUPPORTS.items():
        carrier = by_name[name + " • nut carrier"]
        m = carrier.matrix
        nut = by_name[name + " • captive M4 nut"]
        stud = nearest(parts, "Stay • M4 clamping stud", carrier)
        washer = nearest(parts, "Stay • clamp washer", carrier)
        head = nearest(parts, "Stay • flush M4 cap", carrier)
        pad = nearest(parts, "Stay • compliant shoe", carrier)
        s = in_station(stud, carrier)
        n = in_station(nut, carrier)
        h = in_station(head, carrier)
        assert np.allclose((s[:, :2].min(0) + s[:, :2].max(0)) / 2, 0, atol=0.005), name
        assert (
            abs(s[:, 2].min() + 4.8) < 0.005
            and abs(np.linalg.norm(s[:, :2], axis=1).max() - 2) < 0.005
        ), name
        assert abs(in_station(pad, carrier)[:, 2].min()) < 0.005, (name, "seat plane")
        assert abs(h[:, 2].min() - in_station(washer, carrier)[:, 2].max()) < 0.02, (
            name,
            "washer/head seating",
        )
        assert s[:, 2].max() >= h[:, 2].min() - 0.01, (name, "head/shank continuity")
        cap_top = h[:, 2].max()
        shaft_axis = m[:3, 2]
        start = m[:3, 3] + (cap_top + 0.1) * shaft_axis
        _, _, face, distance = surface(head).ray_cast(start, -shaft_axis, 4)
        assert face is not None and abs(distance - 0.1 - 1.94) < 0.01, (
            name,
            "hex socket depth",
        )
        for i in range(6):
            angle = (i + 0.5) * math.tau / 6
            assert abs(radius_at_height(head, m, cap_top - 0.5, angle) - 1.5) < 0.01, (
                name,
                "hex socket flats",
            )
        overlap = min(s[:, 2].max(), n[:, 2].max()) - max(s[:, 2].min(), n[:, 2].min())
        assert abs(overlap - 3.2) < 0.005 and abs(np.ptp(n[:, 0]) - 7) < 0.01, (
            name,
            "nut engagement",
        )
        assert abs(radius_at_height(carrier, m, -0.65, 0) - 2.25) < 0.01
        assert abs(radius_at_height(carrier, m, -5.3, 0) - 2.25) < 0.01
        for i in range(6):
            assert (
                abs(radius_at_height(carrier, m, -2.7, i * math.tau / 6) - 3.625) < 0.01
            )
            assert abs(radius_at_height(nut, m, -2.7, i * math.tau / 6) - 2.05) < 0.01
        contacts = []
        for p in parts:
            if p is carrier or not in_range(p, carrier):
                continue
            if surface(p).overlap(surface(carrier)):
                contacts.append(p.name)
        assert support in contacts, (name, "missing external support", contacts)
        allowed = {support, pad.name}
        assert all(
            n in allowed or n.startswith(name + " • shoe guide") for n in contacts
        ), (name, contacts)
        corridor(m, -4.79, -0.01, 1.999, parts, stud)
        tool_start = h[:, 2].max() + 0.15
        corridor(m, tool_start, tool_start + 25, 2.0, parts, None)
        stations[name] = {
            "bracket": support,
            "nominal_thread_overlap_mm": round(overlap, 2),
            "stud_beyond_nut_mm": round(n[:, 2].min() - s[:, 2].min(), 2),
            "keeper_service": keeper_service(parts, cartridges[name], name),
        }
    return {
        "stations": stations,
        "seat_to_stud_tip_mm": 4.8,
        "carrier_bore_mm": 4.5,
        "captive_nut_flats_mm": 7,
        "pocket_flats_mm": 7.25,
        "hex_socket_mm": {"across_flats": 3, "usable_depth": 1.94},
        "clear_driver_path_mm": {"diameter": 4, "length": 25},
        "keeper_service_mm": {
            "pin_diameter": 1.0,
            "pin_axis_y_when_engaged": [-2.7, 36],
            "straight_approach_from_positive_y": 38.7,
            "keeper_pull_along_positive_x": 13.2,
        },
        "scope": (
            "Installed frame 1 with the stopped cup clocked as drawn. Conservative "
            "swept boxes screen each keeper part and the straight release pin "
            "against surrounding installed geometry. The separate cup-interface "
            "audit checks the cartridge internals. Driver and release probes "
            "represent bare tool shafts. Operator hand clearance during service "
            "and complete cartridge withdrawal from the installed station were "
            "outside this check. M4×0.7 dimensions represent nominal thread "
            "envelopes. Helical flanks, tightening load, friction, pullout, bracket "
            "anchorage and print strength need physical qualification."
        ),
    }


if __name__ == "__main__":
    result = check()
    blend = Path(bpy.data.filepath)
    result["sha256"] = hashlib.sha256(blend.read_bytes()).hexdigest()
    dest = (
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else blend.with_name("stay-mounts.json")
    )
    dest.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
