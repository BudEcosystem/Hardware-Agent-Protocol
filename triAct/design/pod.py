"""Editable TriAct rotary-pod industrial design. Geometry is in millimetres.

+Z points out from the instrument. At z=0 the cup starts gripping the host.
The common keyed receiver datum is z=16 above a fine or small grip and z=33 above
a coarse grip. The coarse cup has additional clearance for a projecting fine
knob. Torque, running clearances, latch strength and release travel require
measurement and engineering qualification before this concept can be built.
"""

from math import cos, sin, tau, pi, radians, atan, sqrt, tan

import bpy


def material(name, rgb, metal=0, rough=0.38, light=0):
    name = "TriAct • " + name
    existing = bpy.data.materials.get(name)
    if existing:
        return existing
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb, 1)
    shader.inputs["Metallic"].default_value = metal
    shader.inputs["Roughness"].default_value = rough
    if light:
        socket = shader.inputs.get("Emission Color") or shader.inputs.get("Emission")
        socket.default_value = (*rgb, 1)
        shader.inputs["Emission Strength"].default_value = light
    return mat


def finishes():
    return dict(
        pearl=material("Warm porcelain polymer", (0.79, 0.77, 0.71), 0.12, 0.27),
        rim=material("Bead-blasted titanium", (0.46, 0.47, 0.46), 0.81, 0.28),
        aluminum=material("Machined edge", (0.66, 0.68, 0.67), 0.9, 0.21),
        dial=material("Smoked titanium", (0.135, 0.151, 0.150), 0.72, 0.31),
        grip=material("Graphite elastomer", (0.045, 0.055, 0.055), 0.08, 0.52),
        dark=material("Graphite PA12", (0.074, 0.086, 0.088), 0.21, 0.36),
        black=material("Shadow graphite", (0.013, 0.018, 0.019), 0.07, 0.4),
        ink=material("Mineral ink", (0.83, 0.81, 0.73), 0.22, 0.35),
        brass=material("Electrical brass", (0.54, 0.30, 0.12), 0.75, 0.32),
        copper=material("Copper", (0.57, 0.21, 0.084), 0.8, 0.36),
        release=material("Vermilion release", (0.88, 0.135, 0.048), 0.12, 0.34),
        status=material("Sea-glass indicator", (0.14, 0.76, 0.60), 0.1, 0.25, 0.35),
        pcb=material("Black solder mask", (0.025, 0.046, 0.043), 0.15, 0.4),
    )


class Group:
    """Link every part to one editable subassembly, with a stable group key."""

    def __init__(self, parent, key):
        self.collection = bpy.data.collections.new(parent.name + " | " + key)
        parent.children.link(self.collection)
        self.key = key

    def part(self, name, data, mat):
        obj = bpy.data.objects.new(name, data)
        self.collection.objects.link(obj)
        obj["assembly_group"] = self.key
        data.materials.append(mat)
        return obj


def mesh(g, name, verts, faces, mat):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.update()
    return g.part(name, data, mat)


def bevel(obj, width, segments=3):
    if width:
        mod = obj.modifiers.new("Tool edge radius", "BEVEL")
        mod.width = width
        mod.segments = segments
        mod.limit_method = "ANGLE"
        norm = obj.modifiers.new("Planar face normals", "WEIGHTED_NORMAL")
        norm.keep_sharp = True
    return obj


def lathe(g, name, profile, mat, origin=(0, 0, 0), n=96, ribs=0):
    """Revolve a closed profile CCW in (radius,height). Optional third value
    is a radial flute depth at that profile station. Use one shared vertex at
    each pole to keep faces watertight and normals continuous.
    """
    x, y, z = origin
    vertices = []
    loops = []
    for station in profile:
        r, h = station[:2]
        depth = station[2] if len(station) == 3 else 0
        count = n if r else 1
        loop = []
        for i in range(count):
            a = tau * i / n
            radius = r - depth * (0.5 + 0.5 * cos(ribs * a)) ** 2
            loop.append(len(vertices))
            vertices.append((radius * cos(a), radius * sin(a), h))
        loops.append(loop)
    faces = []
    smooth = []
    for k, first in enumerate(loops):
        following = loops[(k + 1) % len(loops)]
        if len(first) == len(following) == 1:
            continue
        flat = abs(profile[k][1] - profile[(k + 1) % len(loops)][1]) < 0.00001
        for i in range(n):
            j = (i + 1) % n
            if len(first) == 1:
                face = (first[0], following[j], following[i])
            elif len(following) == 1:
                face = (first[i], first[j], following[0])
            else:
                face = (first[i], first[j], following[j], following[i])
            faces.append(face)
            smooth.append(not flat)
    obj = mesh(g, name, vertices, faces, mat)
    for poly, flag in zip(obj.data.polygons, smooth):
        poly.use_smooth = flag
    obj.location = (x, y, z)
    return obj


def disk(g, name, r, z0, z1, mat, xy=(0, 0), edge=0.18, n=80):
    edge = min(edge, (z1 - z0) / 2, r / 2)
    profile = [
        (0, z0),
        (r - edge, z0),
        (r, z0 + edge),
        (r, z1 - edge),
        (r - edge, z1),
        (0, z1),
    ]
    return lathe(g, name, profile, mat, (*xy, 0), n=n)


def ring(g, name, ri, ro, z0, z1, mat, xy=(0, 0), edge=0.15, n=96):
    e = min(edge, (z1 - z0) / 3, (ro - ri) / 3)
    profile = [
        (ri + e, z0),
        (ro - e, z0),
        (ro, z0 + e),
        (ro, z1 - e),
        (ro - e, z1),
        (ri + e, z1),
        (ri, z1 - e),
        (ri, z0 + e),
    ]
    return lathe(g, name, profile, mat, (*xy, 0), n=n)


def prism(g, name, outline, z0, z1, mat, edge=0):
    count = len(outline)
    verts = [(x, y, z) for z in (z0, z1) for x, y in outline]
    faces = [tuple(reversed(range(count))), tuple(range(count, 2 * count))]
    faces.extend(
        (i, (i + 1) % count, (i + 1) % count + count, i + count) for i in range(count)
    )
    return bevel(mesh(g, name, verts, faces, mat), edge)


def rounded_box(g, name, pos, size, mat, edge=0.2):
    a, b, c = [v / 2 for v in size]
    obj = prism(g, name, [(-a, -b), (a, -b), (a, b), (-a, b)], -c, c, mat, edge)
    obj.location = pos
    return obj


def arc(g, name, ri, ro, a0, a1, z0, z1, mat, edge=0.12, n=32):
    angles = [radians(a0 + (a1 - a0) * i / n) for i in range(n + 1)]
    outline = [(ro * cos(a), ro * sin(a)) for a in angles]
    outline.extend((ri * cos(a), ri * sin(a)) for a in reversed(angles))
    return prism(g, name, outline, z0, z1, mat, edge)


def text_on(g, name, body, pos, size, mat, spacing=1.0):
    data = bpy.data.curves.new(name, "FONT")
    data.body = body
    data.size = size
    data.align_x = "CENTER"
    data.align_y = "CENTER"
    data.space_character = spacing
    data.resolution_u = 9
    obj = g.part(name, data, mat)
    obj.location = pos
    return obj


def hexsocket(g, name, x, y, z, r, m):
    """Turned screw head with a recessed six-flat socket."""
    head = lathe(
        g,
        name,
        [
            (0, -0.53),
            (r - 0.13, -0.53),
            (r, -0.38),
            (r, -0.12),
            (r - 0.14, 0),
            (0.52 * r, 0),
            (0.45 * r, -0.09),
            (0.45 * r, -0.4),
            (0, -0.4),
        ],
        m["rim"],
        (x, y, z),
        n=36,
    )
    inset = disk(
        g, name + " / drive recess", r * 0.45, -0.39, -0.37, m["black"], n=6, edge=0
    )
    inset.location = (x, y, z)
    return head


def cup_latch(g, kind, m, top, bridge):
    """A keyed socket carries torque. The captive steel fork carries axial load."""
    dz = top - 16
    reach = 10.85 if kind == "small" else 20.15
    prefix = kind + " • "

    def box(name, xyz, size, mat, edge=0):
        x, y, z = xyz
        return rounded_box(g, prefix + name, (x, y, z + dz), size, m[mat], edge)

    # Mill a horizontal passage for the captive fork and let its tab reach
    # through the wall of the larger coarse cup at any axial position.
    subtract(
        bridge,
        box("temporary slide slot", (7.5, 0, 15.55), (31, 15.65, 1.62), "dark"),
        "Fork passage",
    )
    subtract(
        bridge,
        box("temporary thumb pocket", (18.5, 0, 14.78), (19.14, 6.6, 3.25), "dark"),
        "Open thumb recess",
    )
    drill = disk(
        g,
        prefix + "temporary spring cartridge pocket",
        1.05,
        13.03 + dz,
        15.03 + dz,
        m["dark"],
        (6.9, -6.63),
        edge=0,
        n=36,
    )
    subtract(bridge, drill, "Plunger cartridge pocket")
    subtract(
        bridge,
        box(
            "temporary pull-key channel",
            (reach + 8, 9.6, 14.65),
            (18.2, 18.4, 1.65),
            "dark",
        ),
        "Pull key approach and translation",
    )
    # The stationary socket, guide walls, upper deck, load-bearing lower deck
    # and torque bridge are cut from the same turned cup blank. Broach the
    # hex only above the fork groove so the supporting bed stays continuous.
    hex_profile = [(8.95 * cos(i * tau / 6), 8.95 * sin(i * tau / 6)) for i in range(6)]
    subtract(
        bridge,
        prism(
            g,
            prefix + "temporary broach",
            hex_profile,
            top - 0.11,
            top + 2.45,
            m["dark"],
        ),
        "Integral drive hex",
    )
    # Fork-locked path. The fork slides 13.2 mm toward +X. Its keyhole clears
    # the spindle head in the released position. The retained pin hits the end
    # of the elongated slot if the user pulls the tab beyond its service travel.
    outline = [
        (-6.95, -7.6),
        (8.95, -7.6),
        (9.8, -6.3),
        (9.8, 6.3),
        (8.95, 7.6),
        (-6.95, 7.6),
        (-6.95, 5.65),
        (8.15, 5.65),
        (8.15, -5.65),
        (-6.95, -5.65),
    ]
    fork = prism(
        g, prefix + "captive fork", outline, 14.86 + dz, 15.90 + dz, m["rim"], 0.08
    )
    slot = box(
        "temporary captive slot", (1.89, 6.63, 15.4), (14.62, 1.20, 2.0), "dark", 0.24
    )
    subtract(fork, slot, "Keeper travel stop slot")
    pocket = disk(
        g,
        prefix + "temporary detent seat",
        0.76,
        14.73 + dz,
        15.40 + dz,
        m["dark"],
        (6.9, -6.63),
        edge=0.06,
        n=40,
    )
    subtract(fork, pocket, "Spring-ball seating pocket")
    fork["cup_motion"] = "keeper"
    pin = disk(
        g,
        prefix + "keeper stop pin",
        0.50,
        14.45 + dz,
        16.24 + dz,
        m["aluminum"],
        (8.55, 6.63),
        edge=0.06,
        n=36,
    )
    pin["retainer"] = "Press fitted into the two support decks"
    # A small captive spring-ball cartridge holds the slider in its fully
    # inserted position. The spherical tip cams down as the user pulls the tab.
    ring(
        g,
        prefix + "detent cartridge",
        0.79,
        1.02,
        13.15 + dz,
        14.73 + dz,
        m["dark"],
        (6.9, -6.63),
        edge=0.04,
    )
    ball_profile = [
        (0.78 * sin(i * pi / 16), -0.78 * cos(i * pi / 16)) for i in range(17)
    ]
    ball_profile[0] = (0, -0.78)
    ball_profile[-1] = (0, 0.78)
    ball = lathe(
        g,
        prefix + "spring plunger ball",
        ball_profile,
        m["aluminum"],
        (6.9, -6.63, 14.39 + dz),
        n=32,
    )
    ball["cup_motion"] = "detent"
    # The small cup packages its pull under the Ø24.5 lip. Larger cups bring
    # the grip out to the edge of the closure without crossing the stay.
    tail = box(
        "pull tongue",
        ((8.55 + reach) / 2, 0, 15.39),
        (reach - 8.55, 4.4, 0.98),
        "rim",
        0.12,
    )
    thumb = box("keeper pull", (reach, 0, 14.75), (2.25, 4.6, 2.38), "release", 0.35)
    for item in (tail, thumb):
        drill = disk(
            g,
            prefix + "temporary pull-key bore",
            0.7,
            -4.0,
            4.0,
            m["dark"],
            edge=0,
            n=40,
        )
        drill.location = (reach, 0, 14.65 + dz)
        drill.rotation_euler.x = -pi / 2
        subtract(item, drill, "Through eye for 1 mm release pin")
        item["cup_motion"] = "keeper"
    thumb["key_bore_diameter_mm"] = 1.4
    for i in (-1, 0, 1):
        ridge = box(
            "pull ridge",
            (reach + 1.10, i * 1.28, 14.73),
            (0.17, 0.46, 1.40),
            "release",
            0.075,
        )
        ridge["cup_motion"] = "keeper"
    drill = disk(
        g,
        prefix + "temporary keeper pin bore",
        0.49,
        14.32 + dz,
        16.34 + dz,
        m["dark"],
        (8.55, 6.63),
        edge=0,
        n=36,
    )
    subtract(bridge, drill, "Stop pin press-fit bore")
    bridge.name = prefix + "integral keyed cup"
    bridge["interface_role"] = "Continuous hex receiver, keeper guide and cup bridge"
    return bridge


def spline_profile(g, name, stations, material, taper_angle, count=180):
    """Turn a closed r/z section with six rounded keys on selected stations."""
    vertices = []
    for r, z, *key in stations:
        for i in range(count):
            a = tau * i / count
            dist = abs((a + pi / 6) % (pi / 3) - pi / 6)
            if key and dist < taper_angle:
                blend = (1 + cos(pi * dist / taper_angle)) / 2
                radius = r + key[0] * blend
            else:
                radius = r
            vertices.append((radius * cos(a), radius * sin(a), z))
    faces = [
        (
            j * count + i,
            j * count + (i + 1) % count,
            ((j + 1) % len(stations)) * count + (i + 1) % count,
            ((j + 1) % len(stations)) * count + i,
        )
        for j in range(len(stations))
        for i in range(count)
    ]
    obj = mesh(g, name, vertices, faces, material)
    for face in obj.data.polygons:
        face.use_smooth = True
    return obj


def grip_cuff(g, kind, seat, host_radius, material):
    """One removable elastomer sleeve with an annular snap bead and torque keys."""
    crest = host_radius - 0.25
    valley = host_radius + 0.46
    outer = [
        (seat - 0.22, 0.35),
        (seat - 0.07, 0.62),
        (seat - 0.07, 1.20, 0.54),
        (seat - 0.07, 7.92, 0.54),
        (seat - 0.07, 8.54),
        (seat - 0.07, 10.15),
        (seat + 0.44, 10.56),
        (seat + 0.44, 11.04),
        (seat - 0.07, 11.41),
        (seat - 0.14, 11.70),
        (valley + 0.14, 11.70),
    ]
    inner = [(valley, 11.50)]
    # Four rounded circumferential ribs cross the peaks of straight or fluted
    # knobs at every clocking. Open valleys give the compliant crowns relief.
    for z in (9.25, 6.90, 4.55, 2.20):
        inner.extend(
            [
                (valley, z + 0.70),
                (valley - 0.12, z + 0.49),
                (crest + 0.10, z + 0.23),
                (crest, z + 0.095),
                (crest, z - 0.095),
                (crest + 0.10, z - 0.23),
                (valley - 0.12, z - 0.49),
                (valley, z - 0.70),
            ]
        )
    inner.extend([(valley, 0.84), (valley + 0.20, 0.35)])
    cuff = spline_profile(
        g, kind + " • ribbed cuff", outer + inner, material, radians(9)
    )
    cuff["interface_role"] = "grip cuff"
    cuff["material_spec"] = (
        "Single molded or printed TPU sleeve. Material and hardness require physical qualification."
    )
    cuff["free_crest_id_mm"] = 2 * crest
    cuff["reference_host_od_mm"] = 2 * host_radius
    cuff["nominal_rib_stations_mm"] = [2.20, 4.55, 6.90, 9.25]
    cuff["nominal_radial_interference_mm"] = 0.25
    # Shape keys preserve the uncompressed article. The seated state clips only
    # the contact crowns against a smooth gauge enclosing the real host peaks.
    # Correct for the inscribed mesh polygon. This is a geometric display proxy.
    cuff.shape_key_add(name="Free cuff")
    gauge = cuff.shape_key_add(name="Seated on nominal peak envelope")
    installed_radius = host_radius / cos(pi / 180) + 0.002
    for point in gauge.data:
        x, y, z = point.co
        r = sqrt(x * x + y * y)
        if r < installed_radius:
            point.co = (x * installed_radius / r, y * installed_radius / r, z)
    gauge.value = 1
    return cuff


def build_cup(g, kind, m):
    bore, coast = {"fine": (37.5, 0), "coarse": (55.5, 17), "small": (16, 0)}[kind]
    ri = bore / 2
    od = ri + 3.8
    seat = ri + 1
    top = 16 + coast
    grip_cuff(g, kind, seat, 8 if kind == "small" else ri - 0.20, m["grip"])
    # For coarse, this transition stops short of the adjacent fine knob and
    # carries the output outward through a second hollow relieved section.
    neck = 21.2 if kind == "coarse" else (11 if kind == "small" else 16)
    inner = 20 if kind == "coarse" else max(8.2, min(ri - 0.5, neck - 1.5))
    bridge = spline_profile(
        g,
        kind + " • torque bridge",
        [
            (seat + 0.17, 0.30, 0.64),
            (od - 0.30, 0.30),
            (od, 0.60),
            (od, 11.80),
            (od - 0.50, 12.55),
            (od - 1.8, 14),
            (neck + 1.25, 15.18),
            (neck + 1.25, top - 0.65),
            (neck + 0.55, top),
            (12.08, top),
            (12.08, top + 0.20),
            (11.38, top + 0.31),
            (11.38, top + 2.00),
            (11.29, top + 2.10),
            (7.55, top + 2.10),
            (7.55, top - 0.13),
            (8.03, top - 0.13),
            (8.03, top - 1.63),
            (inner, top - 1.63),
            *([(inner, 14.7)] if coast else []),
            (seat, 13.3),
            (seat, 11.60),
            (seat + 0.57, 11.19),
            (seat + 0.57, 10.42),
            (seat, 9.98),
            (seat, 9.20),
            (seat, 8.58, 0.67),
            (seat, 0.56, 0.67),
        ],
        m["dark"],
        radians(12),
    )
    cup_latch(g, kind, m, top, bridge)
    # A thin witness index crosses the edge so a seated adapter is identifiable.
    index = rounded_box(
        g,
        kind + " • seating witness",
        (0, -od + 0.07, 10.35),
        (1.15, 0.35, 2.8),
        m["ink"],
        0.11,
    )
    index["interface"] = (
        "Stop drive, align keyed receiver and push keeper to its detent"
    )
    return bridge


def build_cup_variant(kind):
    if kind not in ("small", "coarse", "fine"):
        raise ValueError("Expected small, fine or coarse cup")
    col = bpy.data.collections.new("Cup." + kind.capitalize())
    bpy.context.scene.collection.children.link(col)
    build_cup(Group(col, "Cup"), kind, finishes())
    return col


def build_stay(g, m):
    # Two tie bars form an open slot. A captive clamp screw can adjust along it.
    # Anchor axis at (0,-46); supporting external shoe on the stand ends at z=0.
    outline = [(-5.2, -23), (5.2, -23), (6, -21), (6, -18), (-6, -18), (-6, -21)]
    fillet = prism(g, "Stay • body key", outline, 19.0, 25.2, m["dark"], 0.65)
    fillet["reaction_path"] = (
        "shell key → slotted drop stay → captive clamp → stand shoe"
    )
    for side in (-1, 1):
        x = side * 5.4
        # Side-view profile of a folded stay; runs from casing rim down to shoe.
        yz = [
            (-50, 1),
            (-36, 1),
            (-19, 18.8),
            (-19, 24.1),
            (-23.5, 24.1),
            (-39.7, 6),
            (-50, 6),
        ]
        width = 3.2
        vertices = [(x + dx, y, z) for dx in (-width / 2, width / 2) for y, z in yz]
        k = len(yz)
        faces = [tuple(reversed(range(k))), tuple(range(k, 2 * k))]
        faces += [(i, (i + 1) % k, (i + 1) % k + k, i + k) for i in range(k)]
        bevel(
            mesh(g, "Stay • slotted rail " + str(side), vertices, faces, m["rim"]), 0.62
        )
    # Open ended slot bridged at far end for torsional rigidity.
    rounded_box(g, "Stay • cross tie", (0, -49.6, 3.5), (13.8, 3, 5), m["rim"], 0.72)
    pad = rounded_box(
        g, "Stay • compliant shoe", (0, -46, 0.5), (16.5, 14, 1), m["grip"], 0.45
    )
    platen = rounded_box(
        g, "Stay • captive rail guide", (0, -46, 1.35), (7.2, 5.3, 2.5), m["dark"], 0.25
    )
    for item in (pad, platen):
        cut = disk(
            g, "temporary / clamp stud", 2.18, -0.3, 3.1, m["dark"], (0, -46), edge=0
        )
        subtract(item, cut, "Anchor shank through-bore")
    ring(g, "Stay • clamp washer", 2.2, 5.9, 6, 6.8, m["dark"], xy=(0, -46))
    stud = disk(
        g, "Stay • M4 clamping stud", 2.0, -4.8, 6.8, m["aluminum"], xy=(0, -46)
    )
    stud["thread"] = "M4 × 0.7; nominal major diameter envelope"
    head = disk(g, "Stay • flush M4 cap", 3.8, 6.8, 9.7, m["rim"], (0, -46), edge=0.16)
    radius = 1.5 / cos(pi / 6)
    hex_profile = [
        (radius * cos(i * tau / 6), -46 + radius * sin(i * tau / 6)) for i in range(6)
    ]
    broach = prism(g, "temporary / M4 hex broach", hex_profile, 7.76, 10.2, m["dark"])
    subtract(head, broach, "3 mm across-flats socket")
    head["fastener"] = (
        "Integral with M4 shank at z=6.8; 3 mm AF, 1.94 mm drive engagement"
    )


def subtract(obj, cutter, label):
    """Bake a subtractive detail into the concept part and discard its tool."""
    mod = obj.modifiers.new(label, "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.object = cutter
    depsgraph = bpy.context.evaluated_depsgraph_get()
    data = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
    obj.modifiers.clear()
    old = obj.data
    obj.data = data
    if old.users == 0:
        bpy.data.meshes.remove(old)
    cutter_data = cutter.data
    bpy.data.objects.remove(cutter, do_unlink=True)
    if cutter_data.users == 0:
        bpy.data.meshes.remove(cutter_data)


def keyed(g, obj, m, z0, z1):
    cutter = rounded_box(
        g,
        "temporary / keyway",
        (3.0, 0, (z0 + z1) / 2),
        (1.45, 1.12, z1 - z0 + 0.4),
        m["dark"],
        0,
    )
    subtract(obj, cutter, "Axially sliding keyway")
    return obj


def build_shell(g, m):
    shell = lathe(
        g,
        "Housing • warm pearl jacket",
        [
            (23.2, 17.8),
            (24.15, 17.8),
            (24.9, 18.0),
            (25.45, 18.6),
            (25.85, 19.5),
            (26, 20.8),
            (26, 42.3),
            (25.93, 44.2),
            (25.7, 45.5),
            (25.16, 46.6),
            (24.45, 47.35),
            (23.5, 47.78),
            (21.22, 47.78),
            (20.82, 47.45),
            (20.82, 46.25),
            (22.65, 45.8),
            (23.5, 44.7),
            (23.85, 43.1),
            (23.85, 20.8),
            (23.6, 19.7),
            (23.2, 19.2),
        ],
        m["pearl"],
        n=160,
    )
    shell["role"] = "stationary housing; reaction stay locks to host fixture"
    lathe(
        g,
        "Housing • undercut service bezel",
        [
            (12, 16.45),
            (23.55, 16.45),
            (24.55, 16.75),
            (24.95, 17.2),
            (24.95, 17.65),
            (23.8, 18.5),
            (12, 18.5),
        ],
        m["dark"],
    )
    ring(g, "Housing • rear parting seal", 23.5, 24.72, 17.62, 17.95, m["black"])
    ring(g, "Housing • dial reveal", 19.05, 21.05, 46.6, 47.62, m["black"])
    # Nine fixed marks at the face lip set a readable stationary datum.
    for i in range(-4, 5):
        a = i * 4 * pi / 180
        mark = rounded_box(
            g,
            "Housing • datum notch",
            (-22.7 * sin(a), 22.7 * cos(a), 47.79),
            (0.45 if i == 0 else 0.23, 1.55 if i == 0 else 0.88, 0.025),
            m["dark"],
            0.01,
        )
        mark.rotation_euler.z = a
    # A small status light visible past the wheel; the asymmetric notch picks
    # out angular zero without printing false absolute positions on a handwheel.
    arc(
        g,
        "Housing • light pipe bezel",
        21.65,
        23.3,
        258,
        282,
        47.77,
        47.90,
        m["dark"],
        0.05,
    )
    arc(
        g,
        "Housing • light pipe",
        21.91,
        23.05,
        260,
        280,
        47.89,
        47.98,
        m["status"],
        0.04,
    )
    # Connector with an actual bore through the shell and independent contact
    # insert. Boss face follows local +Y; local X/Y of the jack are in X/−Z.
    port = ring(
        g,
        "Housing • keyed cable ferrule",
        3.69,
        5.55,
        23.05,
        26.45,
        m["rim"],
        edge=0.32,
    )
    cutout = disk(g, "temporary / cable bore", 3.76, 22.8, 27, m["dark"], edge=0)
    for o in [port, cutout]:
        o.location = (0, 0, 32)
        o.rotation_euler.x = -pi / 2

    subtract(shell, cutout, "Keyed connector bore")
    ins = disk(g, "Cable port • recessed insulator", 3.68, 22.9, 24.11, m["black"])
    ins.rotation_euler.x = -pi / 2
    ins.location = (0, 0, 32)
    for i in range(6):
        a = pi / 6 + i * tau / 6
        pin = disk(
            g,
            "Cable port • keyed signal/power pin",
            0.36,
            24.10,
            25.28,
            m["brass"],
            edge=0.09,
            n=16,
        )
        pin.location = (2.0 * cos(a), 0, 32 + 2.0 * sin(a))
        pin.rotation_euler.x = -pi / 2
    rounded_box(
        g,
        "Cable port • polarising rib",
        (0, 25.05, 35.4),
        (1.0, 2.3, 0.62),
        m["black"],
        0.15,
    )
    # Side slider, along the spindle. The bold accent remains on the stationary
    # shell; the ridged metal thumbwheel remains free to turn in manual mode.
    bezel = rounded_box(
        g,
        "Release • recessed escutcheon",
        (25.76, 0, 33.8),
        (1.18, 8.0, 12.0),
        m["dark"],
        0.56,
    )
    for part in (shell, bezel):
        opening = rounded_box(
            g,
            "temporary / selector slot",
            (25.15, 0, 33.6),
            (6.0, 3.3, 4.9),
            m["black"],
            0.35,
        )
        subtract(part, opening, "Clutch selector travel")
    release = rounded_box(
        g,
        "Release • clutch selector",
        (26.65, 0, 31.3),
        (2.1, 7.1, 6.6),
        m["release"],
        0.9,
    )
    release["function"] = (
        "Slide toward thumbwheel to disengage drive dogs for manual motion"
    )
    for i in (-1, 0, 1):
        rounded_box(
            g,
            "Release • tactile ridge",
            (27.68, 0, 31.3 + i * 1.14),
            (0.23, 4.7, 0.40),
            m["release"],
            0.1,
        )
    for name, z in [("M", 41.7), ("A", 25.1)]:
        label = text_on(g, "Release • " + name, name, (26.03, 0, z), 1.9, m["dark"])
        label.rotation_euler = (pi / 2, 0, pi / 2)
    for i in range(3):
        a = radians(30 + i * 120)
        x, y = 21.7 * cos(a), 21.7 * sin(a)
        # Heads sit on the rear. Mirror about their exposed face to point down.
        hexsocket(g, "Housing • rear service screw", x, y, -16.38, 1.52, m)
        # Head and recess primitives are locally defined and face +Z.
        for obj in list(g.collection.objects)[-2:]:
            obj.rotation_euler.x = pi
            obj.location.z = 16.38


def build_manual(g, m):
    hub = ring(g, "Handwheel • broached hub", 3.05, 7.4, 45.7, 49.95, m["rim"])
    keyed(g, hub, m, 45.7, 49.95)
    hub["role"] = "keyed through shaft connects handwheel directly to driven cup"
    lathe(
        g,
        "Handwheel • undercut rim",
        [
            (3.08, 48.20),
            (17.7, 48.20),
            (18.9, 47.95),
            (19.52, 48.20),
            (19.78, 48.72),
            (19.78, 49.2),
            (18.5, 49.5),
            (3.08, 49.5),
        ],
        m["rim"],
    )
    lathe(
        g,
        "Handwheel • 72 finger flutes",
        [
            (17.4, 49.0),
            (19.2, 49.0),
            (19.82, 49.32, 0.12),
            (20.03, 49.85, 0.46),
            (20.03, 52.05, 0.46),
            (19.82, 52.58, 0.24),
            (19.42, 52.82, 0.06),
            (18.82, 52.85),
            (17.4, 52.20),
        ],
        m["dial"],
        n=576,
        ribs=72,
    )
    lathe(
        g,
        "Handwheel • dished face",
        [
            (0, 49.58),
            (18.8, 49.58),
            (19.18, 52.58),
            (19, 53),
            (18.55, 53.29),
            (17.8, 53.32),
            (17.08, 53.18),
            (16.56, 52.94),
            (15.3, 52.65),
            (14.0, 52.57),
            (0, 52.57),
        ],
        m["dial"],
        n=160,
    )
    ring(
        g,
        "Handwheel • diamond cut edge",
        19.15,
        19.45,
        52.73,
        52.83,
        m["aluminum"],
        edge=0.03,
    )
    ring(
        g,
        "Handwheel • fine face trace",
        14.97,
        15.07,
        52.61,
        52.66,
        m["black"],
        edge=0.016,
    )
    # Raised index lies in the outer shoulder; type is enamel on the flat face.
    rounded_box(
        g,
        "Handwheel • index bar",
        (0, 17.6, 53.32),
        (0.80, 1.53, 0.045),
        m["ink"],
        0.018,
    )
    text_on(g, "Handwheel • wordmark", "TriAct", (0, 1.75, 52.61), 5.4, m["ink"], 1.02)
    text_on(
        g, "Handwheel • designation", "ROTARY", (0, -3.15, 52.61), 1.50, m["ink"], 1.45
    )


def spur(g, name, teeth, z0, z1, center, m, bore_radius, phase):
    """Low-load transmission concept, module .5, 20° involute flanks.
    Tooth root blending, backlash and material choice are pending.
    """
    module = 0.5
    pitch = module * teeth / 2
    pressure = radians(20)
    base, outer, root = pitch * cos(pressure), pitch + module, pitch - 1.25 * module

    def half_width(r):
        t = sqrt(max(0, (r / base) ** 2 - 1))
        return pi / (2 * teeth) + tan(pressure) - pressure - (t - atan(t)) - 0.004

    profile = []
    for i in range(teeth):
        mid = phase + i * tau / teeth
        flank = [max(base, root) + (outer - max(base, root)) * j / 4 for j in range(5)]
        profile.append((mid - pi / teeth, root))
        profile.append((mid - half_width(flank[0]), root))
        profile.extend((mid - half_width(r), r) for r in flank)
        profile.extend((mid + half_width(r), r) for r in reversed(flank))
        profile.append((mid + half_width(flank[0]), root))
    # Pair outer and inner loops explicitly; no hidden negative/cutter mesh.
    rings = []
    for h, inside in [(z0, True), (z0, False), (z1, False), (z1, True)]:
        rings.append(
            [
                (
                    (bore_radius if inside else r) * cos(a),
                    (bore_radius if inside else r) * sin(a),
                    h,
                )
                for a, r in profile
            ]
        )
    n = len(profile)
    verts = sum(rings, [])
    faces = [
        (
            j * n + i,
            j * n + (i + 1) % n,
            ((j + 1) % 4) * n + (i + 1) % n,
            ((j + 1) % 4) * n + i,
        )
        for j in range(4)
        for i in range(n)
    ]
    obj = mesh(g, name, verts, faces, m)
    obj.location = (*center, 0)
    obj["tooth_count"] = teeth
    obj["module_mm"] = module
    return obj


def build_drive(g, m):
    # Machined stepped nose. The opposing hex flats drive both directions;
    # the steel fork slides into the groove and takes any axial extraction load.
    head = lathe(
        g,
        "Output • headed keeper post",
        [
            (0, 13.54),
            (7.37, 13.54),
            (7.57, 13.80),
            (7.57, 14.52),
            (7.43, 14.66),
            (5.43, 14.66),
            (5.43, 16.27),
            (0, 16.27),
        ],
        m["rim"],
    )
    head["interface_role"] = "axial retention"
    profile = [(8.75 * cos(i * tau / 6), 8.75 * sin(i * tau / 6)) for i in range(6)]
    key = prism(
        g, "Output • positive drive hex", profile, 16.25, 18.59, m["rim"], 0.075
    )
    key["interface_role"] = "bidirectional torque"
    disk(g, "Output • flange", 11.65, 18.31, 19.20, m["rim"])
    disk(g, "Output • common spindle", 3.0, 18.55, 50.25, m["aluminum"])
    for z in (20.0, 42.8):
        ring(
            g,
            "Output bearing • outer race",
            5.8,
            7.55,
            z,
            z + 3.1,
            m["aluminum"],
            edge=0.12,
        )
        ring(
            g,
            "Output bearing • seal",
            4.05,
            5.83,
            z + 0.22,
            z + 2.9,
            m["black"],
            edge=0.07,
        )
        ring(
            g,
            "Output bearing • inner race",
            3.0,
            4.1,
            z + 0.05,
            z + 3,
            m["rim"],
            edge=0.1,
        )
        ring(
            g,
            "Cradle • bearing seat",
            7.54,
            8.85,
            z - 0.17,
            z + 3.05,
            m["dark"],
            edge=0.13,
        )
    # Top cradle arms stay inboard of the enclosure and clear the motor barrel.
    for i in (40, 145, 245):
        angle = radians(i)
        arm = rounded_box(
            g,
            "Cradle • upper bearing spoke",
            (15.8 * cos(angle), 15.8 * sin(angle), 44.2),
            (16.1, 2.0, 2.3),
            m["dark"],
            0.40,
        )
        arm.rotation_euler.z = angle
    ring(g, "Cradle • front register", 23, 23.88, 43.1, 45.2, m["dark"])
    ring(g, "Cradle • floor", 8.84, 23.65, 19.55, 21.35, m["dark"])
    # Compact geared drive is a packaging proposal. Its offset permits a true
    # independent through-shaft for hand access with the release disengaged.
    dx = -15.5
    motor = disk(g, "Motor • Ø15 stepper envelope", 7.5, 30.3, 42.3, m["rim"], (dx, 0))
    motor["selection"] = (
        "Candidate 15 mm stepper envelope; no torque or SKU qualification"
    )
    disk(g, "Motor • upper end bell", 7.46, 41.45, 42.5, m["dark"], (dx, 0))
    disk(g, "Motor • lower end bell", 7.45, 30.1, 31.2, m["dark"], (dx, 0))
    disk(g, "Motor • pinion shaft", 1.55, 25.55, 30.7, m["aluminum"], (dx, 0))
    for side in (-1, 1):
        rounded_box(
            g,
            "Cradle • motor tie",
            (-18.65, side * 5.85, 43.18),
            (8.75, 3.3, 1.36),
            m["rim"],
            0.38,
        )
    for i in (-1, 1):
        hexsocket(g, "Motor • retainer", dx, 5.85 * i, 44.07, 1.0, m)
    spur(g, "Gear • 17T motor pinion", 17, 26, 28.8, (dx, 0), m["brass"], 1.56, 0)
    # 45 odd teeth -> gap at -X when a tooth faces +X.
    spur(g, "Gear • 45T driven idler", 45, 26, 28.8, (0, 0), m["dark"], 3.16, 0)
    ring(g, "Clutch • free-running gear sleeve", 3.05, 3.18, 25.65, 29.05, m["rim"])
    for i in range(3):
        arc(
            g,
            "Clutch • fixed drive dog",
            4.7,
            6.30,
            i * 120 + 0.5,
            i * 120 + 59.5,
            28.65,
            30.15,
            m["rim"],
            0.09,
        )
        arc(
            g,
            "Clutch • sliding dog",
            4.7,
            6.30,
            i * 120 + 60.5,
            i * 120 + 119.5,
            28.85,
            30.42,
            m["aluminum"],
            0.09,
        )
    keyed(
        g,
        ring(g, "Clutch • sliding splined collar", 3.02, 6.65, 30.25, 31.4, m["rim"]),
        m,
        30.25,
        31.4,
    )
    keyed(
        g,
        ring(g, "Clutch • selector groove", 3.0, 4.6, 31.4, 33.2, m["rim"]),
        m,
        31.4,
        33.2,
    )
    keyed(
        g,
        ring(g, "Clutch • lifting flange", 3.0, 6.65, 33.2, 34.15, m["rim"]),
        m,
        33.2,
        34.15,
    )
    for name, lo, hi in [
        ("selector spline", 29.15, 36.7),
        ("handwheel key", 46.0, 49.82),
    ]:
        rounded_box(
            g,
            "Output • " + name,
            (3.24, 0, (lo + hi) / 2),
            (0.72, 1, hi - lo),
            m["aluminum"],
            0.055,
        )
    arc(g, "Release • shifter fork", 4.72, 7.44, -68, 68, 31.65, 32.85, m["dark"], 0.12)
    rounded_box(
        g, "Release • fork stem", (16.55, 0, 32.25), (19.0, 2.65, 1.25), m["dark"], 0.20
    )
    enc = arc(
        g, "Sensor • optical read head board", 7.9, 17.5, -77, -43, 36.5, 37.7, m["pcb"]
    )
    enc["measurement"] = (
        "conceptual incremental spindle sensing; cup/knob slip requires separate observation"
    )
    ring(g, "Sensor • encoder wheel", 3.0, 7.65, 37, 37.65, m["rim"])
    for i in range(24):
        arc(
            g,
            "Sensor • code strip",
            6.35,
            7.58,
            i * 15,
            i * 15 + 7.5,
            37.63,
            37.69,
            m["black"],
            0.008,
            n=3,
        )
    rounded_box(
        g, "Sensor • interrupter", (4, -6.7, 38.3), (2.5, 3.5, 1.35), m["black"], 0.15
    )
    rounded_box(
        g,
        "Motor • four-wire lead header",
        (dx, 7.90, 36.60),
        (6, 3.1, 3.2),
        m["black"],
        0.28,
    )
    for i in range(4):
        rounded_box(
            g,
            "Motor • connector contact",
            (dx - 2.25 + i * 1.5, 9.3, 36.5),
            (0.43, 0.65, 1.9),
            m["brass"],
            0.12,
        )


def build_pod():
    collection = bpy.data.collections.new("Pod")
    bpy.context.scene.collection.children.link(collection)
    m = finishes()
    build_cup(Group(collection, "Cup"), "fine", m)
    build_stay(Group(collection, "Mount"), m)
    build_drive(Group(collection, "Transmission"), m)
    build_shell(Group(collection, "Shell"), m)
    build_manual(Group(collection, "Manual"), m)
    collection["datum"] = (
        "Millimetres; knob axis +Z; cup mouth z=0; stay contact near y=-46, z=0."
    )
    collection["release"] = (
        "Select manual to uncouple motor; re-reference before resuming automatic motion."
    )
    return collection


def build_exploded(pod_collection):
    """Exploded inspection copy. Original geometry stays shared and editable."""
    result = bpy.data.collections.new("Pod.Exploded")
    bpy.context.scene.collection.children.link(result)
    # Separate passive coupling, bring stay towards operator, unstack gearbox
    # subassemblies enough to inspect drive dogs and the offset motor.
    for part in pod_collection.children:
        layer = bpy.data.collections.new("Exploded | " + part.name.split(" | ")[-1])
        result.children.link(layer)
        for src in part.objects:
            g = src["assembly_group"]
            dx, dy, dz = {
                "Cup": (0, 0, -20),
                "Mount": (0, -14, 0),
                "Shell": (0, 0, 52),
                "Transmission": (0, 0, 0),
                "Manual": (0, 0, 83),
            }[g]
            if g == "Transmission":
                if src.name.startswith(("Motor", "Sensor")):
                    dz = 14
                elif src.name.startswith(("Clutch", "Release")):
                    dz = 5
                elif (
                    src.name.startswith("Cradle • upper")
                    or src.name.startswith("Cradle • motor tie")
                    or src.name.startswith("Cradle • front")
                ):
                    dz = 19
                elif (
                    src.name.startswith(("Output bearing", "Cradle • bearing"))
                    and src.data.vertices[0].co.z > 40
                ):
                    dz = 19
            dest = src.copy()
            layer.objects.link(dest)
            dest.name = "Study | " + src.name
            dest.location.x += dx
            dest.location.y += dy
            dest.location.z += dz
    result["note"] = (
        "Illustrative axial separation. Components with shared geometry follow assembly edits."
    )
    return result
