"""Detachable slide transfer station. Blender geometry in mm, installed world frame.

build_handling returns an unlinked collection ready for a collection instance.
Frame 1 is the stage handoff. animate_handling animates a round trip to slot 04
when the host scene includes the mounted model's specimen and retainer pivots.
"""

import math
import bpy
from mathutils import Vector

STAGE = (0, -32, 156)
SLOT = (-80, -144, 156)
RETRACT = -174
LANE_SHIFT = SLOT[1] - STAGE[1]
SLOT_PITCH = 7.5


class Station:
    def __init__(self):
        self.collection = bpy.data.collections.new("Slide transfer station")
        self.materials = {}
        self.parent = None

    def material(self, name, rgb, metal=0, rough=0.36):
        mat = bpy.data.materials.new("Transfer • " + name)
        mat.diffuse_color = (*rgb, 1)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*rgb, 1)
        shader.inputs["Metallic"].default_value = metal
        shader.inputs["Roughness"].default_value = rough
        self.materials[name] = mat

    def obj(self, name, data, position, material=None):
        obj = bpy.data.objects.new(name, data)
        self.collection.objects.link(obj)
        obj.parent = self.parent
        obj.location = position
        if material:
            obj.data.materials.append(self.materials[material])
        return obj

    def pivot(self, name, parent=None):
        self.parent = parent
        obj = self.obj(name, None, (0, 0, 0))
        obj.empty_display_size = 3
        obj.empty_display_type = "PLAIN_AXES"
        return obj

    def mesh(self, name, verts, faces, pos, material, bevel=0):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = self.obj(name, mesh, pos, material)
        if bevel:
            mod = obj.modifiers.new("Edge radius • mm", "BEVEL")
            mod.width = bevel
            mod.segments = 4
            mod.harden_normals = True
            mod = obj.modifiers.new("Machined face normals", "WEIGHTED_NORMAL")
            mod.keep_sharp = True
        return obj

    def extrusion(self, name, contour, z0, z1, material, bevel):
        n = len(contour)
        # Contour is counterclockwise from above.
        verts = [(x, y, z) for z in (z0, z1) for x, y in contour]
        faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
        faces.extend((i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n))
        return self.mesh(name, verts, faces, (0, 0, 0), material, bevel)

    def box(self, name, pos, size, material, bevel=0):
        w, d, h = [s / 2 for s in size]
        verts = [
            (x, y, z) for z in (-h, h) for x, y in [(-w, -d), (w, -d), (w, d), (-w, d)]
        ]
        faces = [
            (3, 2, 1, 0),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]
        return self.mesh(name, verts, faces, pos, material, bevel)

    def rod(self, name, start, end, radius, material, sides=40):
        a, b = Vector(start), Vector(end)
        length = (b - a).length
        verts = [
            (
                radius * math.cos(i * math.tau / sides),
                radius * math.sin(i * math.tau / sides),
                z,
            )
            for z in (-length / 2, length / 2)
            for i in range(sides)
        ]
        faces = [tuple(reversed(range(sides))), tuple(range(sides, 2 * sides))]
        faces.extend(
            (i, (i + 1) % sides, sides + (i + 1) % sides, sides + i)
            for i in range(sides)
        )
        obj = self.mesh(name, verts, faces, (a + b) / 2, material)
        obj.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
        for face in obj.data.polygons[2:]:
            face.use_smooth = True
        return obj

    def legend(self, name, text, pos, size, front=False, color="Graphite"):
        font = bpy.data.curves.new(name, "FONT")
        font.body = text
        font.size = size
        font.align_y = "CENTER"
        font.space_character = 1.1
        obj = self.obj(name, font, pos, color)
        if front:
            obj.rotation_euler.x = math.pi / 2
        return obj

    def screw(self, x, y, z):
        self.rod("Captive M3 • head", (x, y, z - 0.6), (x, y, z), 2.35, "Nickel")
        self.rod("Hex socket", (x, y, z), (x, y, z + 0.02), 1.1, "Graphite", 6)


def foundation(s):
    # Low, dogleg base gives the specimen holder and operator's hands room.
    footprint = [
        (-324, -105),
        (-154, -105),
        (-145, -159),
        (-130, -182),
        (-40, -182),
        (-34, -176),
        (-34, -135),
        (-43, -126),
        (-110, -126),
        (-121, -92),
        (-121, -47),
        (-130, -39),
        (-321, -39),
        (-331, -50),
        (-331, -95),
    ]
    s.extrusion("Workstation • floating sole", footprint, 3.5, 6.4, "Graphite", 0.9)
    s.extrusion("Workstation • sand shell", footprint, 6.2, 18, "Shell", 3.0)
    for x, y in [(-312, -58), (-310, -88), (-56, -167), (-137, -56)]:
        s.rod("Adjustable leveling foot", (x, y, 0.05), (x, y, 4.7), 7.5, "Grip")
    for x in (-310, -140):
        # Two separate, gently tapered uprights form a rigid open bridge.
        outline = [
            (x - 16, -89),
            (x + 15, -89),
            (x + 18, -85),
            (x + 18, -62),
            (x + 13, -57),
            (x - 13, -57),
            (x - 18, -63),
            (x - 18, -84),
        ]
        s.extrusion("Bridge • cast foot", outline, 17, 24, "Graphite", 2.1)
        s.box("Bridge • anodised upright", (x, -73, 71), (28, 23, 100), "Nickel", 3.8)
        s.box(
            "Bridge • recessed datum strip", (x, -85, 75), (6, 0.7, 82), "Graphite", 0.3
        )
    s.legend("Product mark", "TriAct   /   Transfer", (-284, -97, 18.1), 4.7)
    s.box("Status light bezel", (-213, -96, 18.3), (12, 2.4, 0.6), "Graphite", 0.28)
    s.box("Status • ready", (-213, -96, 18.65), (8, 1.1, 0.18), "Sea glass", 0.08)


def extension_bus(s):
    # Rear cable: fixed points on the table; connector boots clear the two chassis.
    s.box(
        "Motion controller • service lid",
        (-276, -72, 18.2),
        (81, 42, 0.9),
        "Nickel",
        0.42,
    )
    s.legend("Local port marking", "LINK", (-289, -48, 18.1), 2.6)
    s.legend("Auxiliary drive marking", "AX 09", (-256, -48, 18.1), 2.6)
    for x in (-312, -241):
        for y in (-87, -56):
            s.screw(x, y, 18.95)
    s.rod(
        "Local controller • link receptacle",
        (-284, -40, 12),
        (-284, -37.8, 12),
        5.5,
        "Graphite",
    )
    s.rod(
        "Local controller • keyed plug",
        (-284, -38.3, 12),
        (-284, -29.6, 12),
        4.6,
        "Nickel",
    )
    s.rod(
        "Local controller • moulded boot",
        (-284, -29.7, 12),
        (-284, -18, 12),
        3.45,
        "Grip",
    )
    # The hub is at (220,-20,0); the rear EXT port opens along +Y.
    s.rod("Hub extension • plug", (262, 24.8, 17.5), (262, 34.4, 17.5), 4.6, "Nickel")
    s.rod(
        "Hub extension • moulded boot",
        (262, 34.4, 17.5),
        (262, 46.4, 17.5),
        3.45,
        "Grip",
    )
    coords = [
        (-284, -18, 12),
        (-284, -4, 12),
        (-282, 31, 5),
        (-263, 75, 2.6),
        (-220, 114, 2.6),
        (-138, 142, 2.6),
        (-45, 156, 2.6),
        (39, 156, 2.6),
        (99, 150, 2.6),
        (128, 140.2, 12.6),
        (144.7, 135.7, 14.5),
        (158.1, 130.2, 12.3),
        (171.2, 122.9, 6.4),
        (184.8, 114.7, 2.6),
        (211.1, 104.3, 2.6),
        (233.6, 98, 4.3),
        (249.3, 88.3, 9.9),
        (256.1, 79.8, 13.5),
        (260.5, 68, 16.4),
        (262, 56.6, 17.5),
        (262, 46.4, 17.5),
    ]
    cable = bpy.data.curves.new("Jacket centreline", "CURVE")
    cable.dimensions = "3D"
    cable.bevel_depth = 2.6
    cable.bevel_resolution = 4
    cable.resolution_u = 12
    spline = cable.splines.new("BEZIER")
    spline.bezier_points.add(len(coords) - 1)
    # A cubic segment stays above the bench when its two control handles and
    # endpoints all clear the jacket radius. Retain tangent direction in plan.
    points = [Vector(xyz) for xyz in coords]
    for i, point in enumerate(spline.bezier_points):
        pos = points[i]
        before = pos - points[max(0, i - 1)]
        after = points[min(i + 1, len(points) - 1)] - pos
        tangent = (before.normalized() + after.normalized()).normalized()
        left = pos - tangent * (before.length / 3)
        right = pos + tangent * (after.length / 3)
        left.z = max(left.z, cable.bevel_depth)
        right.z = max(right.z, cable.bevel_depth)
        point.co = pos
        point.handle_left_type = point.handle_right_type = "FREE"
        point.handle_left = left
        point.handle_right = right
    s.obj("Slide station • hub umbilical", cable, (0, 0, 0), "Grip")


def bearing_block(s, name, pos, axis, length, bore, halfwidth, halfheight, material):
    """Rectangular bearing block with a through bore along a travel axis."""
    n = 48
    verts = []
    # Local angular basis and axial direction form a right-handed frame.
    for station, outside in [
        (-length / 2, False),
        (-length / 2, True),
        (length / 2, True),
        (length / 2, False),
    ]:
        for i in range(n):
            a = i * math.tau / n
            u, v = math.cos(a), math.sin(a)
            r = (
                min(halfwidth / max(abs(u), 1e-8), halfheight / max(abs(v), 1e-8))
                if outside
                else bore
            )
            if axis == "X":
                verts.append((station, u * r, v * r))
            elif axis == "Y":
                verts.append((-u * r, station, v * r))
            else:
                verts.append((u * r, v * r, station))
    faces = [
        (
            k * n + i,
            k * n + (i + 1) % n,
            ((k + 1) % 4) * n + (i + 1) % n,
            ((k + 1) % 4) * n + i,
        )
        for k in range(4)
        for i in range(n)
    ]
    return s.mesh(name, verts, faces, pos, material)


def x_belt(s, left, right, y, radius, thickness):
    """One manifold belt loop with tangent lands and wrapped ends."""
    count = 32
    loops = []
    for z, r in [
        (131.4, radius),
        (131.4, radius + thickness),
        (135.4, radius + thickness),
        (135.4, radius),
    ]:
        loop = []
        for x, start in [(right, -math.pi / 2), (left, math.pi / 2)]:
            for i in range(count + 1):
                a = start + math.pi * i / count
                loop.append((x + r * math.cos(a), y + r * math.sin(a), z))
        loops.append(loop)
    n = len(loops[0])
    faces = [
        (
            k * n + i,
            k * n + (i + 1) % n,
            ((k + 1) % 4) * n + (i + 1) % n,
            ((k + 1) % 4) * n + i,
        )
        for k in range(4)
        for i in range(n)
    ]
    belt = s.mesh(
        "X • continuous timing belt", sum(loops, []), faces, (0, 0, 0), "Grip"
    )
    belt["detail"] = "Continuous pitch envelope; individual belt teeth are suppressed."


def belt_pulley(s, x):
    # One flanged pulley pressed on its drive/idle journal. The waist sits
    # inside the smooth belt pitch envelope; the lips clear its edges in Z.
    profile = [
        (1.65, 131),
        (4.9, 131),
        (4.9, 131.35),
        (3.73, 131.35),
        (3.73, 135.43),
        (4.9, 135.43),
        (4.9, 135.78),
        (1.65, 135.78),
    ]
    n = 64
    verts = [
        (r * math.cos(i * math.tau / n), r * math.sin(i * math.tau / n), z)
        for r, z in profile
        for i in range(n)
    ]
    faces = [
        (
            j * n + i,
            j * n + (i + 1) % n,
            ((j + 1) % len(profile)) * n + (i + 1) % n,
            ((j + 1) % len(profile)) * n + i,
        )
        for j in range(len(profile))
        for i in range(n)
    ]
    return s.mesh("X • pulley land", verts, faces, (x, -73, 0), "Graphite")


def threaded_pair_part(s, name, center_y, length, female=False):
    """Single-start, 2 mm lead thread in a square nut or on the shaft.

    Sample the same trapezoid on both parts. The +Y screw rotation advances
    the travelling nut in +Y. Root and crest lands keep their profiles blunt.
    """
    pitch, root, height = 2.0, 1.25, 0.55
    n = 32
    slices = round(12 * length / pitch)
    verts, faces = [], []
    for k in range(slices + 1):
        y = center_y - length / 2 + length * k / slices
        for i in range(n):
            # Positive rotation about Y increases angle from +X towards -Z.
            angle = math.tau * i / n
            phase = ((y + 160) / pitch + i / n) % 1
            land = min(1.0, max(0.0, (0.38 - abs(phase - 0.5)) / 0.25))
            r = root + height * land + (0.21 if female else 0)
            verts.append((r * math.cos(angle), y - center_y, -r * math.sin(angle)))
    for k in range(slices):
        for i in range(n):
            face = (
                k * n + i,
                k * n + (i + 1) % n,
                (k + 1) * n + (i + 1) % n,
                (k + 1) * n + i,
            )
            faces.append(tuple(reversed(face)) if female else face)
    if female:
        # Square bronze nut housing and end faces. Its upper face seats on
        # the carriage platform. Internal helical bore is open at both ends.
        outer = len(verts)
        for y in (-length / 2, length / 2):
            for i in range(n):
                a = math.tau * i / n
                r = min(
                    2.65 / max(abs(math.cos(a)), 1e-8),
                    3.75 / max(abs(math.sin(a)), 1e-8),
                )
                verts.append((r * math.cos(a), y, -r * math.sin(a)))
        for i in range(n):
            j = (i + 1) % n
            faces.extend(
                (
                    (outer + i, outer + j, outer + n + j, outer + n + i),
                    (i, j, outer + j, outer + i),
                    (slices * n + j, slices * n + i, outer + n + i, outer + n + j),
                )
            )
    else:
        faces += [tuple(reversed(range(n))), tuple(slices * n + i for i in range(n))]
    obj = s.mesh(
        name,
        verts,
        faces,
        (-137, center_y, 150.5),
        "Nickel" if not female else "Bronze",
    )
    obj["lead_mm"] = pitch
    return obj


def coupled_rotation(part, axis, master, coordinate, scale):
    fcurve = part.driver_add("rotation_euler", axis)
    driver = fcurve.driver
    movement = driver.variables.new()
    movement.name, movement.type = "travel", "SINGLE_PROP"
    movement.targets[0].id = master
    movement.targets[0].data_path = f"location[{coordinate}]"
    driver.expression = f"travel*{scale:.12f}"


def x_drive(s):
    s.box(
        "X drive • common structural bed", (-226, -73, 120), (208, 37, 14), "Shell", 4
    )
    s.box(
        "X drive • separation line",
        (-226, -73, 127.2),
        (207, 36, 1.4),
        "Graphite",
        0.55,
    )
    s.box("X drive • rail plate", (-226, -73, 128.6), (207, 34, 2.5), "Nickel", 1)
    for y in (-84, -62):
        s.rod("X • hardened guide", (-326, y, 135), (-122, y, 135), 3.0, "Nickel", 48)
        for x in (-324, -124):
            bearing_block(
                s,
                "X • rail end support",
                (x, y, 135),
                "X",
                6,
                3.04,
                4.35,
                5.20,
                "Graphite",
            )
    # Both pulley axles are outboard of the carriage's hard travel stops.
    # The motor body and idler post each meet their own bracket at the bed end.
    left, right = -338, -114
    x_belt(s, left, right, -73, 3.75, 1.0)
    for x in (left, right):
        belt_pulley(s, x)
        s.rod(
            "X • axle journal", (x, -73, 126.55), (x, -73, 135.78), 1.65, "Nickel", 64
        )
        bearing_block(
            s,
            "X • outboard mounting ear",
            (x, -73, 128),
            "Z",
            2.6,
            1.76,
            4.0,
            5.5,
            "Nickel",
        )
        s.box(
            "X • outboard mounting ear • bridge",
            (x + (8.5 if x == left else -8.5), -73, 128),
            (9.1, 11, 2.6),
            "Nickel",
            0.55,
        )
    s.box("X • drive motor", (left, -73, 119.7), (14, 14, 14), "Graphite", 1.7)
    s.rod(
        "X • idler bearing cap",
        (right, -73, 126.4),
        (right, -73, 126.75),
        3.8,
        "Graphite",
    )
    for x in (-285, -152):
        s.screw(x, -89, 130)
    s.legend("Service face mark", "X    /    174", (-227, -91.65, 120), 3.6, front=True)


def magazine(s):
    # Local XY origin is the centre of a fully inserted 75 x 25 mm slide.
    # Slot 04 is at the 156 mm loading plane when carriage Z is zero.
    station = s.pivot("Magazine location")
    station.location = (SLOT[0], SLOT[1], 0)
    s.parent = station

    def annulus(name, pos, rings, material):
        """Swept closed section, with a real through-bore; loops are CCW in XY."""
        count = len(rings[0])
        verts = [p for ring in rings for p in ring]
        faces = []
        for i in range(len(rings)):
            a = i * count
            b = ((i + 1) % len(rings)) * count
            for j in range(count):
                k = (j + 1) % count
                faces.append((a + j, a + k, b + k, b + j))
        return s.mesh(name, verts, faces, pos, material)

    def circle(radius, z, n=48):
        return [
            (
                radius * math.cos(math.tau * i / n),
                radius * math.sin(math.tau * i / n),
                z,
            )
            for i in range(n)
        ]

    def sleeve(name, pos, inner, outer, lo, hi, material):
        return annulus(
            name,
            pos,
            [
                circle(outer, lo),
                circle(outer, hi),
                circle(inner, hi),
                circle(inner, lo),
            ],
            material,
        )

    def rounded_loop(w, d, r, z):
        points = []
        for i, (x, y) in enumerate(
            (
                (w / 2 - r, d / 2 - r),
                (-w / 2 + r, d / 2 - r),
                (-w / 2 + r, -d / 2 + r),
                (w / 2 - r, -d / 2 + r),
            )
        ):
            for j in range(9):
                angle = math.pi / 2 * (i + j / 8)
                points.append((x + r * math.cos(angle), y + r * math.sin(angle), z))
        return points

    # The motor and translating sleeve carriage operate inside an open mast.
    annulus(
        "Lift • base shroud",
        (4, -3, 0),
        [
            rounded_loop(57, 44, 5, 17.5),
            rounded_loop(57, 44, 5, 86),
            rounded_loop(51, 38, 2, 86),
            rounded_loop(51, 38, 2, 17.5),
        ],
        "Shell",
    )
    annulus(
        "Lift • top collar",
        (4, -3, 0),
        [
            rounded_loop(57, 44, 5, 85.8),
            rounded_loop(57, 44, 5, 88),
            rounded_loop(51, 38, 2, 88),
            rounded_loop(51, 38, 2, 85.8),
        ],
        "Graphite",
    )
    s.box("Lift • service cover", (4, -25.1, 53), (42, 1.8, 41), "Graphite", 0.84)
    s.box("Lift • drive motor", (4, -3, 28.5), (23, 22, 21), "Graphite", 2)
    for x in (-10.5, 18.5):
        s.box("Lift • guide anchor", (x, -3, 42), (18, 15, 4), "Nickel", 0.6)
    sleeve("Lift • spindle support bearing", (4, -3, 0), 4.18, 6.4, 40, 44, "Graphite")
    s.rod("Lift • screw coupling", (4, -3, 38.5), (4, -3, 45.2), 4.1, "Nickel")
    for side, x in (("left", -14), ("right", 22)):
        s.rod("Lift • guide " + side, (x, -3, 42), (x, -3, 106), 3.2, "Nickel", 48)

    lead = 2.0

    def thread_ring(z, clearance=0):
        # Trapezoidal single-start pitch. The nut carries the conjugate profile.
        ring = []
        for i in range(48):
            angle = math.tau * i / 48
            phase = (z / lead - i / 48) % 1
            flank = max(0, min(1, (phase - 0.125) * 4, (0.875 - phase) * 4))
            r = 2.0 + 0.75 * flank + clearance
            ring.append((r * math.cos(angle), r * math.sin(angle), z))
        return ring

    def threads(lo, hi, clearance=0):
        return [
            thread_ring(lo + i * lead / 16, clearance)
            for i in range(round((hi - lo) * 16 / lead) + 1)
        ]

    # A slim pilot bore closes the shaft's end faces and accepts the motor coupler.
    screw = annulus(
        "Lift • 2 mm lead screw",
        (4, -3, 0),
        threads(45, 105) + [circle(1.0, 105), circle(1.0, 45)],
        "Nickel",
    )
    lift = s.pivot("Magazine Z indexing carriage", station)
    screw["lead_mm"] = lead
    rotation = screw.driver_add("rotation_euler", 2).driver
    var = rotation.variables.new()
    var.name = "height"
    var.targets[0].id = lift
    var.targets[0].data_path = "location[2]"
    rotation.expression = "-pi*height"
    s.parent = lift
    for side, x in (("left", -14), ("right", 22)):
        sleeve("Lift • linear bushing " + side, (x, -3, 0), 3.25, 5.1, 65, 79, "Nickel")
    annulus(
        "Lift • threaded travel nut",
        (4, -3, 0),
        [circle(5.3, 65), circle(5.3, 79)] + list(reversed(threads(65, 79, 0.18))),
        "Graphite",
    )
    s.box("Lift • sleeve crosshead", (4, 2.62, 72), (45, 3.7, 9), "Nickel", 0.65)
    for x in (-8, 16):
        s.box("Lift • telescoping strut", (x, 2.6, 99.5), (6, 3.8, 56), "Nickel", 0.6)
    s.box("Lift • receiver carriage", (4, 0, 128), (76, 38, 4), "Graphite", 1.6)
    s.box("Cassette • removable floor", (0, 0, 130.8), (81, 38, 2), "Shell", 0.9)

    zslots = [156 + (i - 3) * SLOT_PITCH for i in range(6)]
    for sign in (-1, 1):
        relief = 7 if sign > 0 else 0
        rail_x = 9.5 + relief / 2
        rail_length = 58 - relief
        s.box(
            "Cassette • ribbed cheek",
            (9.2 + relief / 2, 17.3 * sign, 153.1),
            (59.6 - relief, 3, 44.4),
            "Graphite",
            0.9,
        )
        s.box(
            "Cassette • cream outer cheek",
            (16, 19.05 * sign, 154.3),
            (46, 0.9, 36),
            "Shell",
            0.42,
        )
        # Positive side and top restraints leave 0.50 mm side play and 0.65 mm
        # vertical play; grip only the label end. Lips clear the coverslip area.
        s.box(
            "Cassette • side guide",
            (rail_x, 14.65 * sign, 152.6),
            (rail_length, 3.3, 42),
            "Graphite",
            0.4,
        )
        for i, z in enumerate(zslots, 1):
            side = "near" if sign < 0 else "far"
            s.box(
                f"Slot {i:02d} • {side} seat",
                (rail_x, 13.2 * sign, z - 1.05),
                (rail_length, 8.2, 1.1),
                "Nickel",
                0.25,
            )
            s.box(
                f"Slot {i:02d} • {side} upper rail",
                (rail_x, 14.15 * sign, z + 1.65),
                (rail_length, 6.1, 1.0),
                "Graphite",
                0.2,
            )
    s.box("Cassette • distal stop", (39.1, 0, 153.2), (2.4, 34, 44.1), "Graphite", 0.75)
    s.box("Cassette • lift-out grip", (34, 0, 178), (13, 37, 4.4), "Shell", 1.9)
    s.box("Cassette • release", (26, 0, 178), (4.2, 15, 1.6), "Vermilion", 0.7)

    # Vertically sliding comb across the label ends. The short teeth block
    # outward motion; the +3.75 mm open stroke places teeth between slide planes.
    # The actuator, bearings and spring stay with the removable cassette.
    for z in (131.7, 172):
        s.box(
            "Comb guide • fixed support",
            (-16.7, 17, z),
            (11.5, 3.2, 2.0),
            "Graphite",
            0.3,
        )
    s.rod("Comb guide • pin", (-21, 17, 131.4), (-21, 17, 172.6), 1.1, "Nickel")
    sleeve(
        "Comb actuator • fixed coil",
        (-16.5, 17, 0),
        0.92,
        2.25,
        133.5,
        141.5,
        "Graphite",
    )
    s.box("Comb actuator • clamp", (-13.28, 17, 138), (2.6, 2.8, 1.6), "Nickel", 0.2)
    gate = s.pivot("Cassette • retaining comb", lift)
    s.parent = gate
    sleeve("Comb guide • sliding eye", (-21, 17, 0), 1.16, 2.0, 143, 149, "Nickel")
    s.box("Comb • vertical spine", (-24.5, 17.75, 152), (1.6, 1.7, 40.4), "Nickel", 0.2)
    s.box("Comb • guide tang", (-23.55, 17.3, 146), (2.1, 1.3, 1.6), "Nickel", 0.18)
    s.box("Comb • yoke", (-17.75, 17, 146), (3.9, 1.4, 1.4), "Nickel", 0.18)
    s.rod(
        "Comb actuator • plunger", (-16.5, 17, 134.7), (-16.5, 17, 146), 0.82, "Nickel"
    )
    for i, z in enumerate(zslots, 1):
        s.box(
            f"Slot {i:02d} • retaining tooth",
            (-37.97, 13.25, z),
            (0.50, 9.5, 0.85),
            "Nickel",
            0.15,
        )
        s.box(
            f"Slot {i:02d} • tooth return",
            (-31.12, 17.75, z),
            (14.12, 1.05, 0.85),
            "Nickel",
            0.15,
        )
    # During the shown round trip, stow all slides while the open gripper
    # retracts after deposit. Open again before it re-enters the magazine.
    for frame, height in (
        (1, 0),
        (80, 0),
        (90, 3.75),
        (145, 3.75),
        (155, 0),
        (166, 0),
        (176, 3.75),
        (222, 3.75),
        (233, 0),
        (312, 0),
    ):
        gate.location.z = height
        gate.keyframe_insert(data_path="location", frame=frame, group="Magazine latch")
    gate.location.z = 0
    s.parent = lift
    # A compression spring between the moving yoke and fixed support biases
    # every tooth back into its retaining position as actuator power is removed.
    s.box("Comb spring • fixed seat", (-14.5, 17, 162.5), (8, 4, 1), "Graphite", 0.25)
    s.parent = gate
    s.box(
        "Comb spring • moving seat", (-16.5, 17, 152.2), (3.8, 3.8, 1.1), "Nickel", 0.26
    )
    s.box("Comb • spring tie", (-16.5, 17, 148.9), (1.6, 1.6, 6.6), "Nickel", 0.21)
    s.parent = lift
    # Parametric helix compresses with the comb's measured Z travel.
    curve = bpy.data.curves.new("Comb return spring", "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = 0.22
    curve.bevel_resolution = 3
    spline = curve.splines.new("POLY")
    spline.points.add(120)
    for i, p in enumerate(spline.points):
        f = i / 120
        p.co = (
            1.24 * math.cos(math.tau * 5 * f),
            1.24 * math.sin(math.tau * 5 * f),
            9.25 * f,
            1,
        )
    spring = s.obj("Comb • return spring", curve, (-16.5, 17, 152.75), "Nickel")
    for channel, expr in (("location", "152.75+stroke"), ("scale", "1-stroke/9.25")):
        drv = spring.driver_add(channel, 2).driver
        v = drv.variables.new()
        v.name = "stroke"
        v.targets[0].id = gate
        v.targets[0].data_path = "location[2]"
        drv.expression = expr

    for i, z in enumerate(zslots, 1):
        s.legend("Slot index", f"{i:02d}", (0.5, -19.57, z), 3.1, front=True)
        if i == 4:
            continue
        s.box(f"Stored slide {i:02d}", (0, 0, z), (75, 25, 1), "Glass", 0.18)
        s.box(
            "Frosted label field", (-26, 0, z + 0.515), (19, 24.3, 0.03), "Frost", 0.01
        )
        for k, w in enumerate((1.4, 0.65, 0.8, 1.1)):
            s.box(
                "Label • scan bars",
                (-31 + 2.3 * k, 0, z + 0.54),
                (w, 10, 0.03),
                "Graphite",
                0.008,
            )
    s.parent = station
    s.legend("Cassette capacity", "6   /   SLIDES", (-44, -30, 18.1), 3.3)
    s.parent = None


def carriage(s):
    xaxis = s.pivot("Slide transfer X")
    s.parent = xaxis
    # Hollow linear bushings carry the saddle above both belt lands.
    for y in (-84, -62):
        bearing_block(
            s,
            "X • sliding bearing",
            (-137, y, 135),
            "X",
            17.0,
            3.14,
            4.2,
            4.45,
            "Graphite",
        )
    s.box("X • linear carriage", (-137, -73, 140.55), (18, 32, 2.2), "Graphite", 0.35)
    # Two vertical cheeks pinch a single belt land. Their cap bears on the
    # moving plate while the idle return land remains entirely clear below.
    for y in (-69.50, -68.00):
        s.box("X • belt clamp jaw", (-137, y, 135.46), (8, 0.50, 8.0), "Graphite", 0.1)
    for obj in s.collection.objects:
        if obj.name.startswith(("X • pulley land", "X • axle journal")):
            coupled_rotation(obj, 2, xaxis, 0, -1 / 4.25)
    s.box("Y • crossfeed spine", (-137, -89, 143.3), (18.5, 140, 3.4), "Nickel", 0.75)
    for x in (-143.1, -130.9):
        s.rod("Y • guide rail", (x, -157.5, 150.5), (x, -17.5, 150.5), 2, "Nickel", 48)
        for y in (-156, -19):
            bearing_block(
                s,
                "Y • guide end bearing",
                (x, y, 150.5),
                "Y",
                4,
                2.04,
                2.85,
                5.55,
                "Graphite",
            )
    for y in (-156, -19):
        bearing_block(
            s,
            "Y • spindle end bearing",
            (-137, y, 150.5),
            "Y",
            4,
            1.42,
            2.8,
            5.55,
            "Graphite",
        )
        s.rod(
            "Y • spindle journal",
            (-137, y - 2.0, 150.5),
            (-137, y + 2.0, 150.5),
            1.3,
            "Nickel",
        )
    # Smooth journals enter the end bearings; the thread stops before them.
    screw = threaded_pair_part(s, "Y • feed spindle", -87.5, 133)
    s.box("Y • drive cover", (-137, -163, 150.5), (15, 10, 12), "Shell", 1.4)
    s.rod(
        "Y • motor coupling",
        (-137, -158.2, 150.5),
        (-137, -157.8, 150.5),
        1.8,
        "Nickel",
    )
    yaxis = s.pivot("Slide transfer Y", xaxis)
    s.parent = yaxis
    for x in (-143.1, -130.9):
        bearing_block(
            s,
            "Y • sliding bearing",
            (x, -32, 150.5),
            "Y",
            16,
            2.12,
            2.85,
            3.75,
            "Graphite",
        )
    # Use a bronze material local to the station, shared by the mating nut.
    if "Bronze" not in s.materials:
        s.material("Bronze", (0.45, 0.29, 0.12), 0.76, 0.32)
    threaded_pair_part(s, "Y • travelling nut", -32, 6, female=True)
    coupled_rotation(screw, 1, yaxis, 1, math.tau / 2)
    s.box("Y • saddle", (-137, -32, 155.875), (19, 16, 3.25), "Graphite", 0.45)
    # Cantilever and drive housing clear the top face of the host stage; only
    # the metal fingers descend to the two exposed edges of the specimen.
    s.box("Gripper • cantilever", (-90, -32, 160.5), (105, 13, 6), "Nickel", 1.6)
    s.box("Gripper • insulated top", (-93, -32, 164), (98, 12, 1), "Shell", 0.45)
    s.box(
        "Gripper • differential housing",
        (-47, -32, 163.0),
        (12.2, 35, 4.4),
        "Graphite",
        1.1,
    )
    s.box("Gripper • lid", (-47, -32, 165.55), (11.5, 33, 0.7), "Shell", 0.32)
    for x in (-46.75, -39.25):
        s.box(
            "Gripper • slider guide", (x, -32, 159.85), (1.4, 36, 2.1), "Graphite", 0.24
        )
    for sign in (-1, 1):
        jaw = s.pivot("Slide jaw near" if sign == -1 else "Slide jaw far", yaxis)
        s.parent = jaw
        y = -32 + sign * 14.3
        s.box(
            "Jaw • guided shuttle", (-43, y, 159.45), (5.8, 4.4, 2.6), "Graphite", 0.32
        )
        s.box("Jaw • finger", (-36, y, 157), (17.6, 2.5, 3.3), "Nickel", 0.6)
        s.box(
            "Jaw • compliant edge pad",
            (-33.2, -32 + sign * 12.85, 156),
            (9.7, 0.7, 1.8),
            "Grip",
            0.20,
        )
    s.parent = None


def build_handling():
    s = Station()
    for name, rgb, metal, rough in (
        ("Shell", (0.79, 0.78, 0.72), 0.16, 0.30),
        ("Nickel", (0.45, 0.48, 0.49), 0.76, 0.26),
        ("Graphite", (0.045, 0.052, 0.058), 0.39, 0.33),
        ("Grip", (0.022, 0.029, 0.031), 0.03, 0.66),
        ("Vermilion", (0.83, 0.095, 0.043), 0.12, 0.32),
        ("Sea glass", (0.18, 0.69, 0.51), 0.08, 0.25),
        ("Glass", (0.43, 0.68, 0.65), 0.05, 0.16),
        ("Frost", (0.77, 0.8, 0.75), 0.02, 0.49),
    ):
        s.material(name, rgb, metal, rough)
    bsdf = s.materials["Glass"].node_tree.nodes.get("Principled BSDF")
    transmission = bsdf.inputs.get("Transmission Weight") or bsdf.inputs.get(
        "Transmission"
    )
    if transmission:
        transmission.default_value = 0.84
    bsdf.inputs["IOR"].default_value = 1.52
    foundation(s)
    extension_bus(s)
    x_drive(s)
    magazine(s)
    carriage(s)
    s.collection["host_load_datum_mm"] = list(STAGE)
    s.collection["selected_slot_datum_mm"] = list(SLOT)
    s.collection["cassette_pitch_mm"] = SLOT_PITCH
    s.collection["capacity_slides"] = 6
    return s.collection


def set_handling_pose(collection, pose):
    """Position carriage at one of the named waypoints, leaving reference glass in place."""
    x, y = {
        "handoff": (0, 0),
        "withdrawn": (RETRACT, 0),
        "lane": (RETRACT, LANE_SHIFT),
        "pickup": (SLOT[0], LANE_SHIFT),
    }[pose]
    collection.objects["Slide transfer X"].location.x = x
    collection.objects["Slide transfer Y"].location.y = y


def animate_handling(handling_collection, installed_collection):
    """Illustrate one unload/reload of slide 04, including the independent open jaws."""
    xaxis = handling_collection.objects["Slide transfer X"]
    yaxis = handling_collection.objects["Slide transfer Y"]
    near = handling_collection.objects["Slide jaw near"]
    far = handling_collection.objects["Slide jaw far"]
    slide = installed_collection.all_objects["Specimen slide on stage"]
    retainer = installed_collection.all_objects.get("Slide retainer flexure")
    stage_position = slide.location.copy()
    retainer_position = retainer.location.copy() if retainer else None
    # frame, carriage X and Y, captured glass X and Y, jaw gap increment, holder clearance.
    waypoints = [
        (1, 0, 0, 0, 0, 0, 1),
        (7, -10, 0, -10, 0, 0, 1),
        (27, -79, 0, -79, 0, 0, 1),
        (39, -119, 0, -119, 0, 0, 0),
        (55, RETRACT, 0, RETRACT, 0, 0, 0),
        (90, RETRACT, LANE_SHIFT, RETRACT, LANE_SHIFT, 0, 0),
        (130, SLOT[0], LANE_SHIFT, SLOT[0], LANE_SHIFT, 0, 0),
        (138, SLOT[0], LANE_SHIFT, SLOT[0], LANE_SHIFT, 2, 0),
        (164, RETRACT, LANE_SHIFT, SLOT[0], LANE_SHIFT, 2, 0),
        (188, SLOT[0], LANE_SHIFT, SLOT[0], LANE_SHIFT, 2, 0),
        (196, SLOT[0], LANE_SHIFT, SLOT[0], LANE_SHIFT, 0, 0),
        (223, RETRACT, LANE_SHIFT, RETRACT, LANE_SHIFT, 0, 0),
        (248, RETRACT, 0, RETRACT, 0, 0, 0),
        (261, -113, 0, -113, 0, 0, 0),
        (272, -62, 0, -62, 0, 0, 1),
        (282, -8, 0, -8, 0, 0, 1),
        (292, 0, 0, 0, 0, 0, 1),
        (295, 0, 0, 0, 0, 0, 0),
        (298, 0, 0, 0, 0, 2, 0),
        (312, -12, 0, 0, 0, 2, 0),
    ]
    controlled = [xaxis, yaxis, slide, near, far]
    if retainer:
        controlled.append(retainer)
    for frame, x, y, sx, sy, jaw, cam in waypoints:
        xaxis.location.x = x
        yaxis.location.y = y
        slide.location = stage_position + Vector((sx, sy, 0))
        near.location.y = -jaw
        far.location.y = jaw
        if retainer:
            retainer.location = retainer_position + Vector((0, -1.4 * cam, 0))
        for obj in controlled:
            obj.keyframe_insert(
                data_path="location", frame=frame, group="Slide exchange"
            )
    for obj in controlled:
        for curve in obj.animation_data.action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
    return waypoints[-1][0]
