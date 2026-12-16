"""Check the saved Blender review without regenerating or saving geometry.

blender -b review/TriAct.blend --python-exit-code 1 -P verify.py
Append -- --require-stills to require every full-resolution PNG render.
Writes kinematics.json beside the loaded blend only after all requested checks pass.
"""

import hashlib
import json
import math
import struct
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cassette_check  # noqa: E402
import extension_check  # noqa: E402
import interaction  # noqa: E402
import manual_access  # noqa: E402
import mount_check  # noqa: E402

ROLES = (
    "Focus • fine",
    "Focus • coarse",
    "Stage X",
    "Stage Y",
    "Nosepiece index",
    "Illumination level",
    "Aperture iris",
    "Optical path selector",
    "Condenser height",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def near(actual, expected, what, tol=0.001):
    error = (Vector(actual) - Vector(expected)).length
    require(
        error <= tol,
        f"{what}: {error:.4f} mm error; expected {tuple(expected)}, observed {tuple(actual)}",
    )


def layer(library, name):
    bpy.context.window.scene = library
    bpy.context.window.view_layer = library.view_layers[name]
    bpy.context.view_layer.update()


def curve_ends(obj):
    points = obj.data.splines[0].bezier_points
    return (obj.matrix_world @ points[0].co, obj.matrix_world @ points[-1].co)


def in_part(point, obj, why, tolerance=0.05):
    # All terminal reliefs are round cylinders. Test axial extent AND radius.
    p = obj.matrix_world.inverted() @ point
    verts = [v.co for v in obj.data.vertices]
    radial = math.hypot(p.x, p.y)
    require(
        min(v.z for v in verts) - tolerance
        <= p.z
        <= max(v.z for v in verts) + tolerance
        and radial <= max(math.hypot(v.x, v.y) for v in verts) + tolerance,
        why,
    )


def couplings(pod, mounted):
    base = {
        o
        for o in pod.all_objects
        if o.type == "MESH" and o.get("assembly_group") != "Cup"
    }
    require(len(base) > 20, "Rotary source core is incomplete")
    result = {}
    for i, name in enumerate(ROLES):
        mount = mounted.all_objects[name]
        parts = mount.instance_collection
        kind = "fine" if i == 0 else "coarse" if i == 1 else "small"
        if kind == "fine":
            require(parts == pod, "Fine focus lost its source collection")
        else:
            core = parts.children["Installed • shared drive core"]
            require(
                {o for o in core.all_objects if o.type == "MESH"} == base,
                name + " lost shared mesh objects",
            )
            receiver = parts.objects["Installed • " + kind + " cup"]
            require(
                receiver.instance_collection
                == bpy.data.collections["Cup." + kind.capitalize()],
                name + " has incorrect cup",
            )
        result[name] = kind
    import cuff_fit

    return {
        "installed_roles": result,
        "shared_core_mesh_objects": len(base),
        "cuff_fit": cuff_fit.measure(pod, mounted, result),
    }


def box_endpoint(point, obj, description, tolerance=0.01):
    local = np.asarray(obj.matrix_world.inverted() @ point)
    bounds = np.asarray(obj.bound_box)
    require(
        np.all(local >= bounds.min(0) - tolerance)
        and np.all(local <= bounds.max(0) + tolerance),
        description,
    )


def cable_bend_radius(wire):
    """Sample the analytic curvature of the saved cubic centreline every 1%."""
    knots = wire.data.splines[0].bezier_points
    t = np.linspace(0, 1, 101)[:, None]
    maximum = 0.0
    for a, b in zip(knots, knots[1:]):
        v = 3 * np.diff(np.asarray([a.co, a.handle_right, b.handle_left, b.co]), axis=0)
        acc = 2 * np.diff(v, axis=0)
        d = (1 - t) ** 2 * v[0] + 2 * t * (1 - t) * v[1] + t * t * v[2]
        dd = (1 - t) * acc[0] + t * acc[1]
        speed = np.linalg.norm(d, axis=1)
        require(speed.min() > 1.0e-5, wire.name + " has a cusp")
        maximum = max(
            maximum, (np.linalg.norm(np.cross(d, dd), axis=1) / speed**3).max()
        )
    return 1 / maximum


def socket_fit(pin, pin_matrix, socket, socket_matrix, axis, clearance, engagement):
    """Measure pin and sleeve along their actual world axis."""
    axis = np.asarray(axis)

    def vertices(obj, matrix):
        m = np.asarray(matrix)
        return (
            np.asarray([tuple(v.co) for v in obj.data.vertices]) @ m[:3, :3].T
            + m[:3, 3]
        )

    sleeve = vertices(socket, socket_matrix)
    origin = np.asarray(socket_matrix.translation)

    def cylindrical(xyz):
        offset = xyz - origin
        u = offset @ axis
        return u, np.linalg.norm(offset - u[:, None] * axis, axis=1)

    s, bore = cylindrical(sleeve)
    p, r = cylindrical(vertices(pin, pin_matrix))
    gap = bore.min() - r.max()
    overlap = min(p.max(), s.max()) - max(p.min(), s.min())
    require(
        abs(gap - clearance) < 0.002 and abs(overlap - engagement) < 0.004,
        pin.name + " misaligned or unmated to " + socket.name,
    )
    return float(overlap)


def loom_routes(allowed):
    active = bpy.context.window.scene
    try:
        parts, _ = mount_check.world_parts()
        minimum_z = math.inf
        for path, permitted in allowed.items():
            candidates = [p for p in parts if p.name == path]
            require(len(candidates) == 1, "Harness route count: " + path)
            p = candidates[0]
            minimum_z = min(minimum_z, p.low[2])
            contacts = set()
            for q in parts:
                if p is q or not mount_check.in_range(p, q):
                    continue
                if mount_check.surface(p).overlap(mount_check.surface(q)):
                    contacts.add(q.name)
                elif np.all(q.low >= p.low) and np.all(q.high <= p.high):
                    require(
                        not mount_check.contains_center(
                            mount_check.surface(p), q.xyz[0], q.xyz[0]
                        ),
                        p.name + " encloses " + q.name,
                    )
                elif np.all(p.low >= q.low) and np.all(p.high <= q.high):
                    require(
                        not mount_check.contains_center(
                            mount_check.surface(q), p.xyz[0], p.xyz[0]
                        ),
                        q.name + " encloses " + p.name,
                    )
            require(
                contacts == permitted,
                f"{path}: expected {permitted}, observed {contacts}",
            )
        require(minimum_z > 0, "Cable breaches the work surface")
        return round(float(minimum_z), 2)
    finally:
        bpy.context.window.scene = active


def hub_unplug():
    """Rigid pull envelope after loosening both captive screws; cable flex omitted."""
    active = bpy.context.window.scene
    try:
        parts, _ = mount_check.world_parts()
        prefixes = tuple(
            "Axis loom • " + s
            for s in (
                "socket ",
                "plug D shell",
                "connector insert",
                "tapered plug hood",
                "hood ",
                "captive screw",
                "thumb nut",
                "bored screw eye",
                "screw ear",
            )
        )
        plug = [p for p in parts if p.name.startswith(prefixes)]
        require(len(plug) >= 55, "Incomplete axis plug in installed view")
        low = np.min([p.low for p in plug], axis=0)
        high = np.max([p.high for p in plug], axis=0)
        stroke = 8.0
        end = high + [0, stroke, 0]
        center = (low + end) / 2
        for p in parts:
            if (
                p.name.startswith((*prefixes, "Axes · "))
                or p.name == "Axis loom • common jacket"
            ):
                continue
            if np.any(p.low > end) or np.any(p.high < low):
                continue
            require(
                not mount_check.triangle_intersects_box(p.xyz[p.faces], low, end)
                and not mount_check.contains_center(
                    mount_check.surface(p), center, center
                ),
                "Blocked axis plug withdrawal: " + p.name,
            )
        mates = [
            p
            for p in parts
            if p.name.startswith(
                ("Axes · pin ", "Axes · polarized shroud", "Axes · screw post")
            )
        ]
        released = float(low[1] + stroke - max(p.high[1] for p in mates))
        require(released > 4, "Axis plug still engaged after withdrawal")
        ext = [
            p
            for p in parts
            if p.name in {"Hub extension • plug", "Hub extension • moulded boot"}
        ]
        return {
            "straight_pull_mm": stroke,
            "axial_space_after_release_mm": round(released, 2),
            "lateral_gap_to_extension_plug_mm": round(
                float(min(p.low[0] for p in ext) - high[0]), 2
            ),
            "scope": "Rigid plug envelope after loosening captive screws. Cable flex, hand clearance and required pull force need bench checks.",
        }
    finally:
        bpy.context.window.scene = active


def axis_loom(mounted, hub):
    objects = mounted.all_objects
    receptacle = hub.instance_collection.all_objects
    require(
        not any(
            o.name.startswith("AX") and "keyed connector face" in o.name
            for o in receptacle
        ),
        "Obsolete individual connectors remain",
    )
    require(
        sum(o.name.startswith("Axes · pin ") for o in receptacle) == 44
        and sum(o.name.startswith("Axis loom • socket ") for o in objects) == 44,
        "Incorrect contact population",
    )
    all_pins = set()
    circuits = set()
    branches = {}
    allowed = {}
    hub_axis = hub.matrix_world.to_quaternion() @ Vector((0, 1, 0))
    core = bpy.data.collections["Pod"].all_objects
    pod_pins = [
        o for o in core if o.name.startswith("Cable port • keyed signal/power pin")
    ]
    require(len(pod_pins) == 6, "Unexpected cartridge header")
    junction = objects["Reference • interlock junction"]
    for i, name in enumerate((*ROLES[:8], "Focus limits")):
        wire = objects[name + " • loom branch"]
        start, end = curve_ends(wire)
        pins = list(wire["contacts"])
        port = objects[name + " • fan-in relief"]
        in_part(end, port, name + " fan-in cable endpoint")
        require(list(port["contacts"]) == pins, "Fan-in circuit mismatch")
        if i < 8:
            origin = objects[name + " • tail relief"]
            in_part(start, origin, name + " pod cable endpoint")
            mount = objects[name]
            require(len(pins) == 5, name + " lost a driver circuit")
        else:
            origin = junction
            box_endpoint(start, junction, "Limit branch misses its junction")
            require(pins == [41, 42, 43, 44], "Limit loop allocation")
        allowed[wire.name] = {port.name, origin.name}
        for j, number in enumerate(pins):
            require(number not in all_pins, "Duplicated loom conductor")
            all_pins.add(number)
            pin = receptacle[f"Axes · pin {number:02d}"]
            socket = objects[f"Axis loom • socket {number:02d}"]
            expected = (
                f"AX{i + 1:02d}.{j + 1}"
                if i < 8
                else ("DATUM", "CEILING")[j // 2] + f".{j % 2 + 1}"
            )
            require(
                pin.get("circuit") == socket.get("circuit") == expected
                and expected not in circuits,
                "Mismatched connector circuits",
            )
            circuits.add(expected)
            socket_fit(
                pin,
                hub.matrix_world @ pin.matrix_local,
                socket,
                socket.matrix_world,
                hub_axis,
                0.08,
                1.70,
            )
            if i < 8:
                terminal = objects[name + f" • plug contact {j + 1}"]
                require(
                    terminal["contact_number"] == number, "Wrong cartridge termination"
                )
                angle = math.pi / 6 + j * math.pi / 3
                nearest = min(
                    pod_pins,
                    key=lambda p: (
                        p.location
                        - Vector((2 * math.cos(angle), 0, 32 + 2 * math.sin(angle)))
                    ).length,
                )
                socket_fit(
                    nearest,
                    mount.matrix_world @ nearest.matrix_local,
                    terminal,
                    terminal.matrix_world,
                    mount.matrix_world.to_quaternion() @ Vector((0, 1, 0)),
                    0.04,
                    0.83,
                )
        knots = wire.data.splines[0].bezier_points
        final_tangent = (knots[-1].co - knots[-1].handle_left).normalized()
        outward = port.matrix_world.to_quaternion() @ Vector((0, 0, 1))
        require(
            final_tangent.dot(-outward) > 0.9999,
            name + " cable misses the straight entry at its fan-in boot",
        )
        if i < 8:
            launch = (knots[0].handle_right - knots[0].co).normalized()
            require(
                launch.dot(origin.matrix_world.to_quaternion() @ Vector((0, 0, 1)))
                > 0.9999,
                name + " cable leaves pod boot at an angle",
            )
        minimum = cable_bend_radius(wire)
        require(
            minimum > 5 * wire.data.bevel_depth,
            name + " branch centreline bend tighter than the review geometry",
        )
        branches[name] = {
            "pins": pins,
            "minimum_sampled_bend_radius_mm": round(minimum, 2),
        }
    trunk = objects["Axis loom • common jacket"]
    require(
        set(trunk["contacts"]) == all_pins == set(range(1, 45)),
        "Missing trunk circuits",
    )
    start, end = curve_ends(trunk)
    a, b = (
        objects["Axis loom • fan-in trunk relief"],
        objects["Axis loom • hood trunk relief"],
    )
    in_part(start, a, "Jacket at cradle")
    in_part(end, b, "Jacket at hood")
    allowed[trunk.name] = {a.name, b.name}
    for i, label in enumerate(("datum", "ceiling")):
        wire = objects[label + " • interlock tail"]
        case = objects[label + " • limit switch case"]
        start, end = curve_ends(wire)
        box_endpoint(start, case, "Limit wire at switch")
        box_endpoint(end, junction, "Limit wire at junction")
        require(
            list(wire["contacts"]) == [41 + i * 2, 42 + i * 2],
            "Limit pair crosses at junction",
        )
        allowed[wire.name] = {case.name, junction.name}
    radius = cable_bend_radius(trunk)
    require(
        radius > 59 and abs(trunk.data.bevel_depth * 2 - 12.6) < 0.001,
        "Trunk bend or jacket diameter",
    )
    return {
        "hub_axis_disconnects": 1,
        "hub_plug_service": hub_unplug(),
        "independent_hub_axis_channels": 8,
        "independent_limit_pairs": 2,
        "mapped_pins": len(all_pins),
        "unassigned_pod_position": 6,
        "branches": branches,
        "jacket_od_mm": 12.6,
        "jacket_minimum_sampled_bend_radius_mm": round(radius, 2),
        "installed_routes_screened": len(allowed),
        "minimum_route_surface_z_mm": loom_routes(allowed),
        "scope": "Nominal connector engagement, unique conductor allocation, cable endpoint seating and route surfaces in the installed frame. Wires within the overmould and common jacket are represented by their pin map. Electrical continuity, insulation, current, voltage, shielding, switch stopping distance, fatigue and connector ratings require hardware tests.",
    }


def connections(mounted, loader):
    objects = mounted.all_objects
    hub = objects["Desktop motion hub"]
    aux = objects["Loader AUX • boot"]
    harness = axis_loom(mounted, hub)
    terminals = hub.instance_collection.all_objects
    for label, cable, plugname in (
        ("Camera", "Camera host lead", "Camera lead • host connector"),
        ("Power", "DC power lead", "DC lead • right angle plug"),
    ):
        plug = objects[plugname]
        box_endpoint(
            hub.matrix_world @ terminals[label + " · opening"].matrix_local.translation,
            plug,
            label + " jack at hub",
            0.1,
        )
        start, end = curve_ends(objects[cable])
        if label == "Camera":
            box_endpoint(
                start, objects["Camera USB plug"], "Camera endpoint at instrument"
            )
            box_endpoint(end, plug, "Camera endpoint at hub")
        else:
            box_endpoint(start, plug, "DC endpoint at hub")
            box_endpoint(
                end,
                objects["Power supply • insulated housing"],
                "DC endpoint at adapter",
            )
    require("Host · opening" in terminals, "Host data port missing")
    adjuncts = {
        "Camera host lead": {"Camera USB plug", "Camera lead • host connector"},
        "DC power lead": {
            "DC lead • right angle plug",
            "Power supply • insulated housing",
            "Power supply • strain relief",
        },
        "Condenser height • expansion link": {
            "Condenser height • tail relief",
            "Loader AUX • boot",
        },
        "Clip servo • service loom": {
            "Clip servo • plug",
            "Loader clip servo • moulded plug",
        },
    }
    clip_start, clip_end = curve_ends(objects["Clip servo • service loom"])
    box_endpoint(clip_start, objects["Clip servo • plug"], "Servo lead at drive")
    in_part(
        clip_end,
        objects["Loader clip servo • moulded plug"],
        "Servo lead at loader",
        0.2,
    )
    start, end = curve_ends(objects["Condenser height • expansion link"])
    in_part(
        start, objects["Condenser height • tail relief"], "Condenser cable endpoint"
    )
    # The cable begins just outside the AUX boot end with a half-mm overlap
    # between the cable jacket's cross section and the boot end radius.
    in_part(end, aux, "Auxiliary cable does not meet boot end", 0.6)
    near(
        objects["Loader AUX • jack"].location, (-250, -39, 12), "Auxiliary rear socket"
    )
    link = loader.all_objects
    umbilical = link["Slide station • hub umbilical"]
    evaluated = umbilical.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        cable_floor = min((evaluated.matrix_world @ v.co).z for v in mesh.vertices)
    finally:
        evaluated.to_mesh_clear()
    require(cable_floor >= -0.001, "Loader umbilical penetrates table plane")
    start, end = curve_ends(umbilical)
    in_part(start, link["Local controller • moulded boot"], "Extension cable at loader")
    in_part(end, link["Hub extension • moulded boot"], "Extension cable at hub")
    ext = hub.instance_collection.all_objects["EXT · peripheral bus jack"]
    in_part(
        hub.matrix_world @ ext.matrix_local.translation,
        link["Hub extension • plug"],
        "Extension plug/jack fit",
    )
    for label in ("datum", "ceiling"):
        require(
            objects[label + " • limit switch case"].type == "MESH"
            and objects[label + " • follower"].type == "MESH"
            and objects[label + " • interlock tail"].type == "CURVE",
            "Missing limit model " + label,
        )
    return {
        "axis_loom": harness,
        "dedicated_routes": {
            "minimum_surface_z_mm": loom_routes(adjuncts),
            "screened": list(adjuncts),
            "host_port_retained": True,
        },
        "loader_extension_route": extension_check.evaluate_route(),
        "loader_link_minimum_z_mm": round(cable_floor, 6),
        "extension_axes_checked": ["Condenser height"],
        "hub_to_station_link": True,
        "modeled_limit_assemblies": ["datum", "ceiling"],
        "scope": "Connector positions, cable end locations and limit assembly presence. Electrical continuity, switch actuation and stopping distance require separate tests.",
    }


def extents_x(obj):
    coords = [(obj.matrix_world @ Vector(c)).x for c in obj.bound_box]
    return min(coords), max(coords)


def exchange(scene, mounted, loader):
    # Both collections must be active in the same dependency graph.
    active = bpy.context.view_layer.layer_collection.children[loader.name]
    active.exclude = False
    bpy.context.view_layer.update()
    glass = mounted.all_objects["Glass slide"]
    retainer = mounted.all_objects["Slide retainer flexure"]
    shelf = loader.all_objects["Cassette • removable floor"]
    jaw = loader.all_objects["Slide jaw near"]
    other_jaw = loader.all_objects["Slide jaw far"]
    # x/y glass centre, x/y commanded carriage offsets, jaw opening per side, clip Y offset.
    poses = {
        1: (0, -32, 0, 0, 0, -1.4),
        55: (-174, -32, -174, 0, 0, 0),
        90: (-174, -144, -174, -112, 0, 0),
        130: (-80, -144, -80, -112, 0, 0),
        164: (-80, -144, -174, -112, 2, 0),
        292: (0, -32, 0, 0, 0, -1.4),
        312: (0, -32, -12, 0, 2, 0),
    }
    min_clearance = math.inf
    sampled = 0
    slides = {}
    for f in sorted(set(poses) | set(range(55, 91)) | set(range(223, 249))):
        scene.frame_set(f)
        if f in poses:
            x, y, dx, dy, open_mm, clip = poses[f]
            near(glass.matrix_world.translation, (x, y, 156), f"Glass at frame {f}")
            near(
                loader.all_objects["Slide transfer X"].location,
                (dx, 0, 0),
                f"X at frame {f}",
            )
            near(
                loader.all_objects["Slide transfer Y"].location,
                (0, dy, 0),
                f"Y at frame {f}",
            )
            near(jaw.location, (0, -open_mm, 0), f"Near jaw at frame {f}")
            near(other_jaw.location, (0, open_mm, 0), f"Far jaw at frame {f}")
            near(retainer.location, (0, clip, 0), f"Retainer at frame {f}")
            slides[str(f)] = [round(v, 3) for v in glass.matrix_world.translation]
        if 55 <= f <= 90 or 223 <= f <= 248:
            min_clearance = min(
                min_clearance, extents_x(shelf)[0] - extents_x(glass)[1]
            )
            sampled += 1
    require(
        abs(min_clearance - 16) < 0.001, "Slide-to-cassette lateral clearance changed"
    )
    return {
        "glass_centre_mm": slides,
        "lateral_frames_sampled": sampled,
        "minimum_projected_x_clearance_glass_to_cassette_floor_mm": round(
            min_clearance, 3
        ),
        "scope": "One dry reference slide and cassette slot 04. Selected poses, jaw and retainer offsets, and two lateral intervals. Grip strength and complete swept-volume interference remain untested.",
    }


def installed_envelope():
    """World-space extrema of the meshes as instanced in the presentation scene."""
    scene = bpy.data.scenes["02 · Installed workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(1)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    local_vertices = {}
    minimum = np.full(3, np.inf)
    maximum = np.full(3, -np.inf)
    count = 0
    for instance in depsgraph.object_instances:
        obj = instance.object
        if (
            not instance.is_instance
            or obj.type not in {"CURVE", "FONT", "MESH"}
            or obj.hide_render
        ):
            continue
        # The evaluated object pointer can be recycled during instance iteration.
        key = obj.original.as_pointer()
        if key not in local_vertices:
            mesh = obj.to_mesh()
            try:
                xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
                mesh.vertices.foreach_get("co", xyz)
                local_vertices[key] = xyz.reshape(-1, 3)
            finally:
                obj.to_mesh_clear()
        if not len(local_vertices[key]):
            continue
        transform = np.asarray(instance.matrix_world)
        xyz = local_vertices[key] @ transform[:3, :3].T + transform[:3, 3]
        minimum = np.minimum(minimum, xyz.min(axis=0))
        maximum = np.maximum(maximum, xyz.max(axis=0))
        count += 1
    require(
        count > 0 and minimum[2] >= -0.001, "Installed geometry crosses the bench plane"
    )
    return {
        "frame": 1,
        "evaluated_instances": count,
        "minimum_xyz_mm": minimum.round(3).tolist(),
        "maximum_xyz_mm": maximum.round(3).tolist(),
        "span_xyz_mm": (maximum - minimum).round(3).tolist(),
        "scope": "Installed geometry with cables at the stage handoff. The photographic floor, cameras and studio lights are excluded.",
    }


def render_inventory(directory, cameras, required):
    inventory = {}
    for name in sorted(cameras):
        scene = bpy.data.scenes[name]
        path = directory / (name.replace(" · ", "-").replace(" ", "-").lower() + ".png")
        if not path.is_file() and not required:
            continue
        data = path.read_bytes()
        require(
            data[:8] == b"\x89PNG\r\n\x1a\n"
            and data[12:16] == b"IHDR"
            and data[-12:] == bytes.fromhex("0000000049454e44ae426082"),
            str(path) + " incomplete PNG",
        )
        w, h = struct.unpack(">II", data[16:24])
        if required:
            require(
                (w, h) == (scene.render.resolution_x, scene.render.resolution_y),
                str(path) + " size mismatch",
            )
        inventory[path.name] = {
            "size_px": [w, h],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return inventory


def presentation(directory, require_stills):
    cameras = {}
    for sc in bpy.data.scenes:
        if not sc.name[:2].isdigit():
            continue
        require(sc.camera and sc.camera.type == "CAMERA", sc.name + " missing camera")
        cameras[sc.name] = sc.frame_end
    require(
        {sc[:2] for sc in cameras}.issuperset({f"{i:02d}" for i in range(1, 11)}),
        "Missing product review camera",
    )
    require(
        cameras["08 · Manual takeover"] == 120
        and cameras["05 · Slide exchange"] == 312,
        "Motion scene frame ranges differ from checks",
    )
    macro = bpy.data.scenes["03 · Rotary actuator"]
    require(
        macro.render.film_transparent
        and macro.render.image_settings.color_mode == "RGBA",
        "Rotary cutout scene lost transparency",
    )
    report = {"cameras": list(sorted(cameras)), "cutout_configured": True}
    cup_view = bpy.data.scenes["10 · Interchangeable cups"]
    loose = cup_view.objects["Coarse cup · replaceable cuff"].instance_collection
    bare = cup_view.objects["Coarse cup · grip seat"].instance_collection
    source = bpy.data.collections["Cup.Coarse"]
    fitted_cuff = next(
        o for o in source.all_objects if o.get("interface_role") == "grip cuff"
    )
    (loose_cuff,) = list(loose.all_objects)
    require(
        fitted_cuff not in list(bare.all_objects)
        and loose_cuff.data.shape_keys != fitted_cuff.data.shape_keys
        and loose_cuff.data.shape_keys.key_blocks[
            "Seated on nominal peak envelope"
        ].value
        == 0
        and fitted_cuff.data.shape_keys.key_blocks[
            "Seated on nominal peak envelope"
        ].value
        == 1,
        "The cup detail must show the free cuff and unlined carrier independently of the installed fit",
    )
    report["loose_cuff_shown_in_free_shape"] = True
    report["still_files"] = render_inventory(directory, cameras, require_stills)
    image_path = directory / "03-rotary-actuator.png"
    if image_path.is_file():
        image = bpy.data.images.load(str(image_path), check_existing=False)
        rgba = np.empty(len(image.pixels), dtype=np.float32)
        image.pixels.foreach_get(rgba)
        w, h = image.size
        alpha = rgba[3::4].reshape(h, w)
        require(
            alpha.max() > 0.99
            and np.all(alpha[[0, -1], :] < 0.01)
            and np.all(alpha[:, [0, -1]] < 0.01),
            "Rendered cutout is empty, opaque at its frame edge or clipped",
        )
        report["cutout_png"] = {
            "size_px": [w, h],
            "sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
        }
        bpy.data.images.remove(image)
    return report


def main():
    blend = Path(bpy.data.filepath)
    require(
        blend.is_file() and blend.suffix == ".blend",
        "Open the saved review .blend with -b",
    )
    library = bpy.data.scenes["Library · Editable components"]
    mounted = bpy.data.collections["Installed system"]
    loader = bpy.data.collections["Slide transfer station"]
    motion = bpy.data.collections["Pod.Interaction"]
    layer(library, motion.name)
    drive = interaction.check_motion(motion)
    layer(library, mounted.name)
    fittings = couplings(bpy.data.collections["Pod"], mounted)
    slide = exchange(library, mounted, loader)
    indexed = cassette_check.check_cassette(library, mounted, loader)
    library.frame_set(1)
    wiring = connections(mounted, loader)
    access = manual_access.measure()
    for path in (
        "left_eyepiece",
        "right_eyepiece",
        "fine_wheel_side_approach_80mm",
        "fine_wheel_face_sweep_90deg",
    ):
        require(
            access[path].get("conservative_gap_mm", -1) > 0,
            f"Obstructed nominal approach: {path}",
        )
    access["scope"] = (
        "Spherical probes at the single installed pose. The direct front path to fine focus intersects the stage hardware. Human comfort, alternate poses and IPD range require physical assessment."
    )
    contents = {
        "blend": blend.name,
        "sha256": hashlib.sha256(blend.read_bytes()).hexdigest(),
        "blender_version": bpy.app.version_string,
        "couplings": fittings,
        "connections": wiring,
        "manual_takeover": drive,
        "manual_access": access,
        "stay_mounts": mount_check.check(),
        "slide_exchange": slide,
        "cassette_indexing": indexed,
        "installed_envelope": installed_envelope(),
        "presentation": presentation(blend.parent, "--require-stills" in sys.argv),
        "scope": "Sampled CAD geometry and visual kinematics. Physical fit, endurance, optics, electrical operation and system-level safety require further qualification.",
    }
    dest = blend.with_name("kinematics.json")
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=dest.parent, delete=False
    ) as output:
        json.dump(contents, output, indent=2, ensure_ascii=False)
        output.write("\n")
    Path(output.name).chmod(0o644)
    Path(output.name).replace(dest)
    print("Saved verified review evidence to", dest)


if __name__ == "__main__":
    main()
