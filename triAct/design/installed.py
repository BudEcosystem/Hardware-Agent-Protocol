"""Gemko-informed reference installation. Coordinates are nominal millimetres.

The casting is a design fixture. Only the two focus grip diameters/lengths derive
from the TriAct dossier. The removable base and stage saddles illustrate the
reaction paths; production fit requires measurements on the target instrument.
"""

from math import cos, pi, sin
import bpy
from mathutils import Matrix, Vector

BINOCULAR_IPD_MM = 63.0


def _material(name, rgb, metal=0.0, rough=0.42):
    material = bpy.data.materials.new("Stand | " + name)
    material.diffuse_color = (*rgb, 1)
    material.use_nodes = True
    node = material.node_tree.nodes.get("Principled BSDF")
    node.inputs["Base Color"].default_value = (*rgb, 1)
    node.inputs["Metallic"].default_value = metal
    node.inputs["Roughness"].default_value = rough
    return material


class _Fixture:
    def __init__(self):
        self.root = bpy.data.collections.new("Installed system")
        self.sub("01 • Cast stand")
        self.enamel = _material("Porcelain enamel", (0.59, 0.62, 0.59), 0.16)
        self.under = _material("Graphite casting", (0.060, 0.073, 0.075), 0.28)
        self.black = _material("Hard anodize", (0.028, 0.036, 0.038), 0.63, 0.32)
        self.rubber = _material("Elastomer", (0.016, 0.021, 0.022), 0.02, 0.66)
        self.metal = _material("Satin nickel", (0.47, 0.53, 0.54), 0.84, 0.26)
        self.silver = _material("Engraved rule", (0.71, 0.76, 0.75), 0.62, 0.39)
        self.glass = _material("Optical coating", (0.018, 0.104, 0.121), 0.6, 0.15)
        self.paper = _material("Slide label", (0.83, 0.81, 0.68), 0.03, 0.67)
        self.ink = _material("Marking", (0.08, 0.1, 0.095), 0.05, 0.48)
        self.light = _material("Diffuser", (0.81, 0.87, 0.82), 0.06, 0.3)
        self.tint = _material("Specimen slide", (0.46, 0.70, 0.66), 0.06, 0.14)
        node = self.tint.node_tree.nodes.get("Principled BSDF")
        # Blender 3.x and 4.x name the glass transmission input differently.
        (
            node.inputs.get("Transmission Weight") or node.inputs["Transmission"]
        ).default_value = 0.82
        self.line = _material("Cable jacket", (0.028, 0.041, 0.043), 0.03, 0.51)
        self.mount = _material("Accessory graphite", (0.082, 0.102, 0.104), 0.45, 0.34)
        self.orange = _material("Clamp release", (0.78, 0.23, 0.045), 0.18, 0.38)

    def sub(self, name):
        self.col = bpy.data.collections.new(name)
        self.root.children.link(self.col)
        return self.col

    def mesh(self, name, vertices, faces, material, bevel=0):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        self.col.objects.link(obj)
        obj.data.materials.append(material)
        if bevel:
            mod = obj.modifiers.new("Machined edge radii", "BEVEL")
            mod.width = bevel
            mod.segments = 9 if bevel >= 1.5 else 4
            for face in mesh.polygons:
                face.use_smooth = True
            mod.harden_normals = True
            normals = obj.modifiers.new("Face normals", "WEIGHTED_NORMAL")
            normals.keep_sharp = True
        return obj

    def box(self, name, xyz, dims, material, edge=1):
        x, y, z = (v / 2 for v in dims)
        points = [
            (-x, -y, -z),
            (x, -y, -z),
            (x, y, -z),
            (-x, y, -z),
            (-x, -y, z),
            (x, -y, z),
            (x, y, z),
            (-x, y, z),
        ]
        faces = [
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]
        obj = self.mesh(name, points, faces, material, min(edge, min(dims) * 0.46))
        obj.location = xyz
        return obj

    def side_casting(self, name, outline, width, material, edge):
        vertices = [(x, y, z) for x in (-width / 2, width / 2) for y, z in outline]
        n = len(outline)
        faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
        faces.extend((i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n))
        return self.mesh(name, vertices, faces, material, edge)

    def lathe(self, name, start, axis, profile, material, segments=64, flutes=0):
        """Profile is ordered from base to top as (axial distance, outer radius)."""
        verts = []
        for z, r in profile:
            for i in range(segments):
                a = i * 2 * pi / segments
                radius = r * (1 - 0.038 * (1 + cos(flutes * a)) / 2) if flutes else r
                verts.append((radius * cos(a), radius * sin(a), z))
        faces = [tuple(reversed(range(segments)))]
        for row in range(len(profile) - 1):
            for i in range(segments):
                j = (i + 1) % segments
                lo = row * segments
                faces.append((lo + i, lo + j, lo + j + segments, lo + i + segments))
        faces.append(tuple(range(len(verts) - segments, len(verts))))
        obj = self.mesh(name, verts, faces, material)
        for f in obj.data.polygons[1:-1]:
            f.use_smooth = True
        obj.location = start
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = Vector(axis).to_track_quat("Z", "Y")
        return obj

    def drum(self, name, start, axis, r, length, material, edge=0.4, flutes=0):
        e = min(edge, length * 0.4, r * 0.45)
        return self.lathe(
            name,
            start,
            axis,
            [(0, r - e), (e, r), (length - e, r), (length, r - e)],
            material,
            max(64, flutes * 4),
            flutes,
        )

    def rod(self, name, a, b, r, material):
        a, b = Vector(a), Vector(b)
        return self.drum(name, a, b - a, r, (b - a).length, material)

    def wire(self, name, points, radius, material, loop=False, poly=False):
        curve = bpy.data.curves.new(name, "CURVE")
        curve.dimensions = "3D"
        curve.bevel_depth, curve.bevel_resolution, curve.resolution_u = radius, 3, 12
        curve.use_fill_caps = True
        spline = curve.splines.new("POLY" if poly else "BEZIER")
        if poly:
            spline.points.add(len(points) - 1)
            for p, xyz in zip(spline.points, points):
                p.co = (*xyz, 1)
        else:
            spline.bezier_points.add(len(points) - 1)
            for p, xyz in zip(spline.bezier_points, points):
                p.co = xyz
                p.handle_left_type = p.handle_right_type = "AUTO"
            # Preserve the natural bend radius while laying the jacket on the bench.
            for p in spline.bezier_points:
                left, right = p.handle_left.copy(), p.handle_right.copy()
                if min(left.z, right.z) < radius + 0.04:
                    left.z, right.z = (
                        max(left.z, radius + 0.04),
                        max(right.z, radius + 0.04),
                    )
                    p.handle_left_type = p.handle_right_type = "FREE"
                    p.handle_left, p.handle_right = left, right
        spline.use_cyclic_u = loop
        obj = bpy.data.objects.new(name, curve)
        self.col.objects.link(obj)
        obj.data.materials.append(material)
        return obj

    def type(self, name, string, pos, size, material, rotation=None):
        data = bpy.data.curves.new(name, "FONT")
        data.body, data.size = string, size
        data.align_x, data.align_y = "CENTER", "CENTER"
        obj = bpy.data.objects.new(name, data)
        obj.location = pos
        if rotation:
            obj.rotation_euler = rotation
        self.col.objects.link(obj)
        data.materials.append(material)
        return obj

    def empty(self, name, pos):
        obj = bpy.data.objects.new(name, None)
        obj.location = pos
        obj.empty_display_size = 3
        self.col.objects.link(obj)
        return obj

    def instance(self, name, collection, position, z_axis=(0, 0, 1), y_axis=(0, 1, 0)):
        obj = self.empty(name, position)
        obj.instance_type, obj.instance_collection = "COLLECTION", collection
        y, z = Vector(y_axis).normalized(), Vector(z_axis).normalized()
        x = y.cross(z).normalized()
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = (
            Matrix((x, z.cross(x), z)).transposed().to_quaternion()
        )
        return obj


def _stand(f):
    zup, xout = (0, 0, 1), (1, 0, 0)
    for x in (-58, 58):
        for y in (-91, 73):
            f.drum("Bench foot", (x, y, 1.8), zup, 11, 6, f.rubber, 1.2)
    f.box("Base • lower shell", (0, -6, 14), (155, 220, 17), f.under, 7)
    f.box("Base • lamp housing", (0, -6, 26), (161, 226, 25), f.enamel, 10)
    f.drum("Lamp bezel", (0, -32, 38), zup, 24, 5, f.black, 1.1)
    f.drum("Field diaphragm adjuster", (0, -32, 42), zup, 20.8, 5, f.under, 0.7, 45)
    f.drum("Collector lens", (0, -32, 46.6), zup, 16, 1.1, f.light)
    f.drum("Brightness dial", (78, -68, 26), xout, 10.7, 9, f.black, 0.7, 36)
    for i in range(8):
        f.box("Air inlet", (i * 6 - 21, 95, 8.7), (3, 14, 2), f.black, 0.8)
    # Monolithic C-arm side elevation with concave access below the head.
    f.side_casting(
        "Arm • baked enamel",
        [
            (15, 35),
            (99, 35),
            (99, 85),
            (92, 110),
            (80, 150),
            (71, 211),
            (57, 241),
            (31, 257),
            (-23, 256),
            (-37, 245),
            (-36, 229),
            (-12, 224),
            (28, 224),
            (40, 209),
            (47, 166),
            (46, 133),
            (38, 120),
            (17, 112),
            (9, 95),
            (9, 55),
        ],
        56,
        f.enamel,
        5.5,
    )
    f.box("Fixed focus gearbox", (0, 51, 85), (69, 67, 85), f.under, 9)
    f.box("Focus slideway", (0, 31, 122), (46, 18, 60), f.black, 3)
    f.box("Stage saddle bracket", (0, 19, 130), (66, 31, 29), f.under, 5)
    f.box("Arm nameplate", (28.1, 61, 190), (1, 21, 8), f.metal, 0.45)
    # Upper head, prism carriers, inclined eyetubes and a separate camera port.
    f.sub("02 • Optics and camera")
    f.drum("Head dovetail receiver", (0, -21, 244), zup, 29, 12, f.under, 1.8)
    f.lathe(
        "Trinocular prism chamber",
        (0, -21, 254),
        zup,
        [(0, 27), (2, 30), (15, 30), (21, 26), (26, 21)],
        f.enamel,
    )
    # Both prism carriers meet the central bridge and lead to parallel oculars.
    # The separation parameter is a review setting rather than a measured Gemko IPD.
    ocular_axis = Vector((0, -32, 27)).normalized()
    bridge = f.box(
        "Binocular • common prism bridge", (0, -38, 270), (43, 20, 18), f.under, 5
    )
    bridge["reference_ipd_mm"] = BINOCULAR_IPD_MM
    for sign in (-1, 1):
        base = Vector((sign * 14, -36, 270))
        end = Vector((sign * BINOCULAR_IPD_MM / 2, -68, 297))
        bend = end - base
        f.lathe(
            "Binocular prism carrier",
            base,
            bend.normalized(),
            [(0, 16), (4, 17), (17, 16), (bend.length - 9, 14), (bend.length, 13)],
            f.under,
        )
        axis = ocular_axis
        start = end - axis * 8
        f.lathe(
            "Inclined eyetube",
            start,
            axis,
            [(0, 13.2), (4, 14), (13, 12), (34, 12), (35, 13)],
            f.black,
        )
        f.drum("Dioptre ring", start + axis * 21, axis, 13, 6, f.under, 0.7, 40)
        f.drum("Eyepiece rim", start + axis * 34, axis, 14.1, 6, f.rubber, 0.8)
        f.drum("Coated eye lens", start + axis * 39.5, axis, 9.9, 0.9, f.glass, 0.3)
    f.drum("Photo port", (0, -13, 278), zup, 15, 17, f.black, 0.9)
    f.drum("Camera projection tube", (0, -13, 291), zup, 11.7, 24, f.metal, 0.5)
    f.drum("C mount thread collar", (0, -13, 311), zup, 15.6, 7, f.under, 0.7, 36)
    f.box("USB camera body", (0, -13, 329), (51, 45, 25), f.black, 4)
    f.box("Sensor housing lid", (0, -13, 341), (49, 43, 3), f.under, 1)
    for x in (-20, 20):
        for y in (-29, 3):
            f.drum("Camera lid fastener", (x, y, 342), zup, 1.2, 0.8, f.metal)
    f.drum("Phototube beam selector", (23, -21, 264), xout, 2.1, 18, f.metal)
    f.drum("Selector grip", (39, -21, 264), xout, 4.8, 7, f.black, 1)
    f.box("Camera USB plug", (8, 12, 331), (10, 14, 7), f.rubber, 1.1)
    f.wire(
        "Camera host lead",
        [
            (8, 17, 331),
            (9, 44, 330),
            (12, 76, 309),
            (16, 100, 273),
            (17, 103, 240),
            (17, 106, 165),
            (18, 110, 62),
            (26, 132, 23),
            (43, 141, 7),
            (80, 143, 3),
            (106, 137, 3),
            (116, 113, 3),
            (117, 80, 3),
            (127, -23, 11),
            (140, -36, 17.5),
        ],
        1.6,
        f.line,
    )
    # Nosepiece tilted 25 degrees to bring only the selected objective into axis.
    axis = Vector((0, -0.42, 0.9075)).normalized()
    disk_y = Vector((0, axis.z, -axis.y))
    center = Vector((0, -14, 218))
    f.drum("Turret bearing", center + axis * 7, axis, 22, 10, f.under, 1)
    f.drum("Revolving nosepiece", center - axis * 4, axis, 32, 13, f.black, 1.25, 64)
    for idx, (stripe, colour, name) in enumerate(
        [
            (0.9, (0.8, 0.54, 0.044), "10x"),
            (0.65, (0.15, 0.40, 0.61), "40x"),
            (0.8, (0.81, 0.79, 0.70), "100x"),
            (0.73, (0.62, 0.065, 0.045), "4x"),
        ]
    ):
        a = -pi / 2 + idx * pi / 2
        radial = Vector((cos(a), 0, 0)) + sin(a) * disk_y
        direction = (-axis + radial * 0.46).normalized()
        start = center - axis * 3 + 19 * radial
        length = (46, 43, 40, 29)[idx]
        f.lathe(
            name + " • objective barrel",
            start,
            direction,
            [
                (0, 8),
                (2, 9),
                (5, 9),
                (6, 8),
                (length * 0.58, 8),
                (length * 0.65, 7.3),
                (length - 6, 6.8),
                (length - 3, 4.5),
                (length, 4.2),
            ],
            f.metal,
        )
        f.drum(
            name + " • grip",
            start + direction * 4,
            direction,
            8.85,
            9,
            f.under,
            0.45,
            46,
        )
        f.drum(
            name + " • magnification code",
            start + direction * (length * 0.65),
            direction,
            7.39,
            2.5,
            _material(name + " enamel", colour, 0.14, 0.30),
        )
        f.drum(
            name + " • front element",
            start + direction * (length - 0.15),
            direction,
            2.75,
            0.5,
            f.glass,
        )
    return center, axis


def _stage_retainer(f):
    # A local servo turns the eccentric while twin compression springs keep
    # its translating follower in contact. The retainer is driven independently
    # of the loader jaws, so the holder can seat first on return.
    retainer = f.empty("Slide retainer flexure", (0, 0, 0))

    def moving(obj):
        obj.parent = retainer
        return obj

    moving(
        f.box(
            "Stage holder • sprung jaw", (2, -45.5, 156), (20, 2, 1.0), f.rubber, 0.18
        )
    )
    moving(
        f.box(
            "Stage holder • finger spine",
            (2, -48.2, 156.2),
            (10, 4.6, 1.5),
            f.metal,
            0.35,
        )
    )
    moving(
        f.box(
            "Stage holder • transverse bar",
            (22, -50.9, 156.75),
            (48, 2.8, 2.6),
            f.metal,
            0.48,
        )
    )
    moving(
        f.box(
            "Stage holder • follower dogleg",
            (42, -54.6, 156.9),
            (3.8, 8, 2.7),
            f.metal,
            0.48,
        )
    )
    moving(
        f.box(
            "Stage holder • cam contact shoe",
            (47, -57.6, 160.7),
            (10, 2.6, 3.7),
            f.under,
            0.55,
        )
    )
    moving(
        f.box(
            "Stage holder • follower riser",
            (43.6, -57.6, 158.2),
            (4.4, 2.6, 5.1),
            f.metal,
            0.48,
        )
    )
    # Rear spring seats and guided pins. Each spring is a separate open helix
    # whose length follows the travel so it stays seated on both shoulders.
    for x in (12, 31):
        f.box(
            "Stage holder • guide pedestal", (x, -64, 156.8), (6, 3, 3.2), f.mount, 0.55
        )
        f.rod(
            "Stage holder • guide pin",
            (x, -62.5, 156.75),
            (x, -54.5, 156.75),
            0.52,
            f.metal,
        )
        # Captive plain bush rides on the fixed guide pin inside the coil.
        verts = [
            (x + r * cos(a * 2 * pi / 32), y, 156.75 + r * sin(a * 2 * pi / 32))
            for y, r in [(-57.2, 1.03), (-52.25, 1.03), (-52.25, 0.70), (-57.2, 0.70)]
            for a in range(32)
        ]
        faces = []
        for row in range(4):
            for a in range(32):
                nxt = (a + 1) % 32
                faces.append(
                    (
                        row * 32 + a,
                        row * 32 + nxt,
                        ((row + 1) % 4) * 32 + nxt,
                        ((row + 1) % 4) * 32 + a,
                    )
                )
        moving(f.mesh("Stage holder • sliding bush", verts, faces, f.metal))
        pts = []
        for i in range(101):
            a = 2 * pi * 5 * i / 100
            pts.append((1.45 * cos(a), 10.2 * i / 100, 1.45 * sin(a)))
        spring = f.wire("Stage holder • return spring", pts, 0.2, f.silver, poly=True)
        spring.location = (x, -62.5, 156.75)
        curve = spring.driver_add("scale", 1).driver
        var = curve.variables.new()
        var.name = "slide"
        var.type = "SINGLE_PROP"
        var.targets[0].id = retainer
        var.targets[0].data_path = "location[1]"
        curve.expression = "(10.2+slide)/10.2"
    f.box(
        "Clip servo • bolted mounting foot",
        (61, -52, 155.75),
        (10, 12, 1.5),
        f.mount,
        0.6,
    )
    f.box("Clip servo • pillar", (61, -52, 161.2), (6, 8, 10), f.mount, 0.75)
    f.box("Clip servo • upper bridge", (53, -52, 167.1), (21, 9, 3), f.mount, 0.7)
    f.box("Clip servo • drive case", (47, -52, 165.2), (15, 10, 5.4), f.under, 0.85)
    f.box(
        "Clip servo • output bearing block",
        (46, -53, 163.1),
        (9, 6.5, 2.1),
        f.mount,
        0.65,
    )
    f.drum(
        "Clip servo • vertical spindle",
        (46, -54, 161.3),
        (0, 0, 1),
        1.65,
        2.4,
        f.metal,
        0.25,
    )
    cam = f.empty("Clip servo • shaft angle", (46, -54, 161.2))
    disk = f.drum(
        "Clip servo • eccentric cam", (0, 0.7, -0.85), (0, 0, 1), 3, 1.7, f.orange, 0.16
    )
    disk.parent = cam
    dial = f.box(
        "Clip servo • orientation mark", (0, 1.6, 0.88), (0.48, 1.4, 0.12), f.ink, 0.05
    )
    dial.parent = cam
    curve = cam.driver_add("rotation_euler", 2).driver
    var = curve.variables.new()
    var.name = "slide"
    var.type = "SINGLE_PROP"
    var.targets[0].id = retainer
    var.targets[0].data_path = "location[1]"
    curve.expression = "acos(max(-1,min(1,1+slide/0.7)))"
    # The plug exits the rear face of the drive case above the mechanical stage.
    f.box("Clip servo • plug", (49, -45.4, 164.3), (4, 3.6, 2.6), f.rubber, 0.48)
    jack = Vector((-239, -39, 12))
    f.drum("Loader clip servo • keyed jack", jack, (0, 1, 0), 3.9, 2.2, f.mount, 0.5)
    f.drum(
        "Loader clip servo • moulded plug",
        jack + Vector((0, 2, 0)),
        (0, 1, 0),
        3.3,
        8,
        f.rubber,
        0.48,
    )
    f.wire(
        "Clip servo • service loom",
        [
            (49, -43.75, 164.3),
            (49, -35, 164.3),
            (60, -15, 164),
            (74, 18, 163.5),
            (74, 43, 153),
            (61, 61, 137),
            (56, 95, 118),
            (45, 113, 83),
            (31, 109, 64),
            (3, 117, 15),
            (-66, 124, 4),
            (-159, 99, 3),
            (-222, 25, 3.5),
            (-235, 8, 10),
            (-239, -6, 18),
            (-239, -14, 16.2),
            (-239, -23, 12.15),
            (-239, -29, 12),
        ],
        0.9,
        f.line,
    )


def _stage(f):
    f.sub("03 • Mechanical stage and slide")
    zup = (0, 0, 1)
    f.box("Stage saddle • lower", (35, -18, 138), (27, 90, 13), f.under, 3)
    # An integral plate, milled through at the optical axis.
    outline = [(-78, -87), (78, -87), (78, 30), (-78, 30)]
    opening = [(-24, -54), (24, -54), (24, -10), (-24, -10)]
    verts = [
        (x, y, z) for z in (144, 155) for ring in (outline, opening) for x, y in ring
    ]
    faces = []
    for i in range(4):
        j = (i + 1) % 4
        faces += [
            (i, j, j + 8, i + 8),
            (i + 4, i + 12, j + 12, j + 4),
            (i + 8, j + 8, j + 12, i + 12),
            (i, i + 4, j + 4, j),
        ]
    f.mesh("Mechanical stage • monolithic plate", verts, faces, f.black, 1.65)
    # Both the lower saddle and stage keep a clear path to the condenser.
    f.box("Stage saddle • left", (-45, -18, 138), (49, 90, 13), f.under, 3)
    f.box("Stage saddle • bridge", (0, 20, 138), (47, 14, 13), f.under, 2)
    f.drum("Condenser carrier", (0, -32, 111), zup, 20, 14, f.under, 1.1, 40)
    f.lathe(
        "Abbe condenser",
        (0, -32, 124),
        zup,
        [(0, 17), (5, 17), (7, 14), (12, 14), (15, 10)],
        f.black,
    )
    f.drum("Condenser top lens", (0, -32, 138), zup, 8, 1, f.glass)
    f.rod("Aperture iris lever", (15, -34, 117), (30, -42, 117), 1.4, f.metal)
    f.drum("Aperture lever tip", (29, -42, 115), zup, 2.7, 4, f.black)
    f.box("Stage Y carriage", (0, 5, 155.8), (140, 11, 2.3), f.under, 1)
    f.box("Stage X vernier", (12, -3, 157.1), (79, 4, 1.15), f.silver, 0.45)
    for i in range(34):
        length = 2.8 if i % 5 == 0 else 1.35
        f.box(
            "Vernier graduation",
            (-24 + i * 2.1, -4.6 + length / 2, 157.73),
            (0.17, length, 0.09),
            f.ink,
            0.04,
        )
    # Datum lands support the 75 × 25 mm glass across its two end regions.
    # Their top face meets the glass underside; the illumination aperture stays open.
    for x, width in ((-51, 51), (31.25, 12.5)):
        for y in (-39, -25):
            f.box(
                "Stage register • support land",
                (x, y, 155.22),
                (width, 4.5, 0.56),
                f.metal,
                0.16,
            )
    f.box("Slide register • short edge", (39, -32, 156.1), (3, 23, 2.2), f.metal, 0.35)
    f.box(
        "Slide register • long edge", (8, -18.35, 156.1), (51, 2.3, 2.2), f.metal, 0.25
    )
    _stage_retainer(f)
    slide = f.empty("Specimen slide on stage", (0, -32, 156))

    def add_to_slide(obj):
        obj.parent = slide

    add_to_slide(f.box("Glass slide", (0, 0, 0), (75, 25, 1), f.tint, 0.38))
    add_to_slide(
        f.box("Frosted slide label", (-26, 0, 0.55), (20, 24.2, 0.13), f.paper, 0.05)
    )
    add_to_slide(f.type("Slide identifier", "S  016", (-26, 0, 0.64), 3.4, f.ink))
    add_to_slide(f.box("Coverslip", (2, 0, 0.65), (22, 22, 0.2), f.tint, 0.065))
    add_to_slide(f.drum("Calibration target", (2, 0, 0.51), zup, 3.9, 0.075, f.silver))
    for n in range(9):
        add_to_slide(
            f.box(
                "Calibration target ruling",
                (n * 0.55 - 0.1, 0, 0.61),
                (0.14, 3.8, 0.04),
                f.ink,
                0.012,
            )
        )
    # The shaft surfaces mate with the removable offset drives below.
    for z, r, length in ((106, 9, 14), (126, 10, 15)):
        f.drum("Coaxial stage control", (63, -21, z), zup, r, length, f.under, 0.7, 32)
    f.drum("Stage handwheel spindle", (63, -21, 100), zup, 4, 45, f.metal, 0.4)


def _belt(f, name, a, b, axis, radius, thickness=3):
    """Closed equal-radius envelope at two parallel pulleys, with a flat belt wall."""
    a, b, axis = Vector(a), Vector(b), Vector(axis).normalized()
    v = (b - a).normalized()
    side = axis.cross(v).normalized()
    path = []
    for center, first in ((a, pi / 2), (b, -pi / 2)):
        for i in range(33):
            theta = first + i * pi / 32
            n = v * cos(theta) + side * sin(theta)
            path.append((center, n))
    vertices = []
    for t, rad in (
        (-thickness / 2, radius),
        (thickness / 2, radius),
        (thickness / 2, radius + 1.35),
        (-thickness / 2, radius + 1.35),
    ):
        vertices += [p + n * rad + t * axis for p, n in path]
    faces = []
    count = len(path)
    for row in range(4):
        for i in range(count):
            nxt, upper = (i + 1) % count, (row + 1) % 4
            faces.append(
                (
                    row * count + i,
                    upper * count + i,
                    upper * count + nxt,
                    row * count + nxt,
                )
            )
    return f.mesh(name, vertices, faces, f.rubber, 0.14)


def _spool(f, name, pos, axis, r, length):
    pos, axis = Vector(pos), Vector(axis).normalized()
    f.drum(
        name + " • toothed land",
        pos - axis * (length / 2),
        axis,
        r,
        length,
        f.mount,
        0.3,
        48,
    )
    for sign in (-1, 1):
        f.drum(
            name + " • guide flange",
            pos + axis * (sign * (length / 2 + 0.4) - 0.45),
            axis,
            r + 1.4,
            0.9,
            f.metal,
            0.2,
        )


def _coupled_pods(f, pod, cups):
    """Assemble each cartridge configuration from the identical linked core parts."""
    if not cups:
        from pod import build_cup_variant

        cups = {}
        for kind in ("small", "coarse"):
            col = bpy.data.collections.get("Cup." + kind.capitalize())
            if col is None:
                col = build_cup_variant(kind)
                bpy.context.scene.collection.children.unlink(col)
            cups[kind] = col
    core = bpy.data.collections.new("Installed • shared drive core")
    for obj in pod.all_objects:
        if obj.get("assembly_group") != "Cup":
            core.objects.link(obj)
    out = {"fine": pod}
    for kind in ("small", "coarse"):
        col = bpy.data.collections.new("Installed • " + kind + " receiver")
        col.children.link(core)
        cup = bpy.data.objects.new("Installed • " + kind + " cup", None)
        col.objects.link(cup)
        cup.instance_type, cup.instance_collection = "COLLECTION", cups[kind]
        cup.location.z = -17 if kind == "coarse" else 0
        out[kind] = col
    return out


def _linkage(f, ctrl):
    """Armoured push-pull transmission from each rear crank to its spring follower."""
    iris = ctrl == "iris"
    rear_x = -54 if iris else 53
    # Stand-back units attach to a reversible, padded over-centre strap fixture.
    h = 150 if iris else 224
    hub_pos = Vector((rear_x, 94, h))
    f.box(ctrl + " • saddle", (rear_x, 87, h - 13.5), (29, 15, 50), f.mount, 3)
    f.drum(ctrl + " • bearing", hub_pos, (0, 1, 0), 10, 5, f.metal, 1)
    f.drum(ctrl + " • drive stub", hub_pos, (0, 1, 0), 8, 13, f.under, 0.6, 36)
    crank = hub_pos + Vector((0, -10, 0))
    f.drum(ctrl + " • crank wheel", crank, (0, 1, 0), 12, 3, f.under, 0.6)
    f.rod(ctrl + " • crank shaft", crank, hub_pos, 3.2, f.metal)
    # Offset nipple on crank wheel transforms a partial turn to a short stroke.
    eye = crank + Vector((9, 0, -7))
    f.drum(ctrl + " • crank clevis", eye, (0, -1, 0), 2.0, 3, f.metal)
    gland = Vector((eye.x, eye.y - 2, h - 27))
    f.rod(ctrl + " • inner cable", eye + Vector((0, -2, 0)), gland, 0.65, f.metal)
    f.box(ctrl + " • cable stop", gland, (7, 8, 6), f.mount, 1.2)
    via = [(rear_x + 9, 75, h - 45)]
    if iris:
        via += [(-38, 45, 90), (-14, 12, 94), (18, -16, 105), (32, -36, 111)]
        end = (31, -40, 113)
        f.rod("Iris clevis", end, (30, -42, 117), 1, f.metal)
        f.rod("Iris ferrule bracket", (34, -25, 128), end, 2, f.mount)
    else:
        via += [(58, 59, 184), (49, 30, 203), (55, 1, 241), (62, -16, 259)]
        end = (59, -21, 264)
        f.rod("Beam selector • pushrod", end, (46, -21, 264), 1, f.metal)
        f.rod("Beam selector • ferrule bracket", (28, -17, 256), end, 2, f.mount)
    f.wire(ctrl + " • low-friction cable sheath", [gland] + via + [end], 1.75, f.line)
    f.drum(ctrl + " • ferrule", end, (0, 0, 1), 2.3, 3, f.metal)
    return hub_pos


def _stay_receiver(f, pod, anchor):
    """M4 nut trapped behind the support face in a pause-print cavity."""
    n = 96  # multiple of six preserves the flats and corners of the hex pocket
    angles = [2 * pi * i / n for i in range(n)]

    def round_loop(radius, height):
        return [(radius * cos(a), radius * sin(a), height) for a in angles]

    def hex_loop(across_flats, height):
        return [
            (
                (across_flats / 2) * cos(a) / cos((a + pi / 6) % (pi / 3) - pi / 6),
                (across_flats / 2) * sin(a) / cos((a + pi / 6) % (pi / 3) - pi / 6),
                height,
            )
            for a in angles
        ]

    def outside(xradius, yradius, height):
        # Rounded-rectangle outline of the receiver shoe.
        return [
            (
                cos(a)
                / (abs(cos(a) / xradius) ** 6 + abs(sin(a) / yradius) ** 6) ** (1 / 6),
                sin(a)
                / (abs(cos(a) / xradius) ** 6 + abs(sin(a) / yradius) ** 6) ** (1 / 6),
                height,
            )
            for a in angles
        ]

    def body(kind, loops, material):
        vertices = [pt for loop in loops for pt in loop]
        faces = []
        for j in range(len(loops)):
            k = (j + 1) % len(loops)
            for i in range(n):
                b = (i + 1) % n
                faces.append((j * n + i, j * n + b, k * n + b, k * n + i))
        obj = f.mesh(pod.name + " • " + kind, vertices, faces, material)
        obj.location = anchor
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = pod.rotation_quaternion
        obj["stay_receiver_for"] = pod.name
        return obj

    shoe = body(
        "nut carrier",
        [
            outside(9.5, 7.65, -6.5),
            outside(10, 8.15, -6.0),
            outside(10, 8.15, -0.55),
            outside(9.45, 7.6, 0),
            round_loop(2.25, 0),
            round_loop(2.25, -1.2),
            hex_loop(7.25, -1.2),
            hex_loop(7.25, -4.55),
            round_loop(2.25, -4.55),
            round_loop(2.25, -6.5),
        ],
        f.mount,
    )
    shoe["nut_installation"] = (
        "Pause the receiver print before closing the pocket and seat one M4 nut."
    )
    shoe["pocket_flats_mm"] = 7.25
    nut = body(
        "captive M4 nut",
        [
            hex_loop(6.8, -4.45),
            hex_loop(7, -4.35),
            hex_loop(7, -1.35),
            hex_loop(6.8, -1.25),
            round_loop(2.05, -1.25),
            round_loop(2.05, -4.45),
        ],
        f.metal,
    )
    nut["thread"] = "M4 × 0.7; helical flanks represented by nominal envelopes"
    nut["nominal_thread_length_mm"] = 3.2
    # Clamp pads seat on the common flat. The shoulders locate their sides.
    x_axis = pod.rotation_quaternion @ Vector((1, 0, 0))
    z_axis = pod.rotation_quaternion @ Vector((0, 0, 1))
    for side in (-1, 1):
        lip = f.box(
            pod.name + " • shoe guide",
            anchor + side * 8.85 * x_axis + 0.2 * z_axis,
            (1.0, 8.4, 1.1),
            f.mount,
            0.28,
        )
        lip.rotation_mode = "QUATERNION"
        lip.rotation_quaternion = pod.rotation_quaternion


def _accessories(f, pods, turret, axis):
    zup, xout = Vector((0, 0, 1)), Vector((1, 0, 0))
    down = -zup
    f.sub("04 • Reversible mount hardware")
    f.box("Base cradle • underplate", (0, -3, 0.8), (176, 218, 1.6), f.mount, 0.75)
    # Anchor pads bear on a stand-mounted shoe. Clamps straddle the rear corners.
    for side in (-1, 1):
        for y in (53, 84):
            f.box("Base cheek", (side * 83, y, 22), (6, 18, 42), f.mount, 1.5)
            f.box(
                "Clamp • overhanging finger",
                (side * 77.5, y, 40),
                (16, 16, 5),
                f.mount,
                1.4,
            )
            f.box(
                "Clamp • compliant pad",
                (side * 75, y, 37.6),
                (10, 14, 2),
                f.rubber,
                0.8,
            )
            f.drum(
                "Clamp • thumb screw",
                (side * 84, y, 42),
                zup,
                4.2,
                5.2,
                f.black,
                0.6,
                18,
            )
    positions = []

    def pod(name, kind, point, z, y):
        obj = f.instance(name, pods[kind], point, z, y)
        obj["role"] = name
        obj["cartridge"] = "shared rotary drive"
        z, y = Vector(z).normalized(), Vector(y).normalized()
        p = Vector(point)
        _stay_receiver(f, obj, p - 46 * y)
        plug = p + z * 32 + y * 26
        f.drum(name + " • cable backshell", plug, y, 3, 7.5, f.rubber, 0.5)
        f.drum(name + " • tail relief", plug + y * 7.2, y, 2.1, 5, f.line, 0.5, 12)
        positions.append((name, plug + y * 11, y))
        return obj

    for side, kind, root in ((1, "fine", 61), (-1, "coarse", 65)):
        ax = side * xout
        for start, r, length, txt in (
            (34, 12, 14, "Axle boss"),
            (48, 27.55, 13, "Coarse wheel"),
            (61, 18.55, 13, "Fine wheel"),
        ):
            f.drum(
                txt,
                (side * start, 54, 96),
                ax,
                r,
                length,
                f.black if txt != "Axle boss" else f.metal,
                0.6,
                48 if start > 40 else 0,
            )
        pos = Vector((side * root, 54, 96))
        # A low crossbar connects the side ear of the bored shoe to the
        # base cheek, leaving the front of the cap and the stud axis open.
        f.box(
            kind + " • foot to stay",
            (side * ((root - 6.5 + 83) / 2), 54, 40.8),
            (83 - root + 6.5, 16, 5),
            f.mount,
            0.8,
        )
        pod("Focus • " + kind, kind, pos, ax, zup)
    # The same cup turns two equal-ratio remote drums. Belts occupy separate planes
    # so both X/Y drives can reach vertically nested knobs on the reference stage.
    for name, x, y, z in (("Stage X", 85, -70, 125), ("Stage Y", 113, -6, 105)):
        pin = Vector((x, y, z))
        port_direction = (
            xout if name == "Stage X" else Vector((0.93969262, -0.34202014, 0))
        )
        anchor = pin - 46 * port_direction
        original = Vector((63, -21, z + 6))
        drive = pin + 6 * zup
        r = 12.0 if name == "Stage X" else 10.7
        _spool(f, name + " • split collar", original, zup, r, 4.8)
        _spool(f, name + " • remote pulley", drive, zup, r, 4.8)
        _belt(f, name + " • timing belt", original, drive, zup, r)
        f.drum(
            name + " • remote drive arbor", pin - 13 * zup, zup, 8, 18, f.under, 0.4, 32
        )
        # Stationary C-rail, bolted to the stage support and detached with the pods.
        f.box(
            name + " • shoe riser",
            (anchor.x, anchor.y, (145 + z + 6.3) / 2),
            (12, 15, 145 - z - 6.3),
            f.mount,
            0.9,
        )
        if name == "Stage Y":
            f.box("Y shoe • end clamp", (71, 8.5, 143), (23, 15, 5), f.mount, 1)
        else:
            f.box("X shoe • end clamp", (45, -70, 143), (21, 16, 5), f.mount, 1)
        f.box(
            name + " • pulley hanger",
            ((x + 65) / 2, y, z + 12),
            (x - 65 + 10, 9, 4),
            f.mount,
            1,
        )
        f.box(
            name + " • hanger riser",
            (67, y, (145 + z + 12) / 2),
            (7, 9, 145 - z - 12),
            f.mount,
            1,
        )
        f.drum(name + " • pulley bearing", (x, y, z + 8), zup, 4.6, 5, f.metal, 0.4)
        pod(name, "small", pin, down, port_direction)
    # Back-of-head turret drive: equal pulleys make a large envelope. The driven
    # collar keeps the human grip & lenses intact, the small pulley is offset.
    # Unequal-radius timing band is generated from true external tangents.
    lateral = xout
    disk_y = axis.cross(lateral).normalized()
    pulley = turret + Vector((90, 0, 0)) + disk_y * 15 + axis * 4
    ring = turret + axis * 4
    # Two recessed faces expose original metal and stop the collar creeping axially.
    f.drum("Turret • split collar", ring - axis * 2, axis, 32.3, 4, f.mount, 0.5, 68)
    f.drum(
        "Turret • split collar lip", ring + axis * 1.7, axis, 33.2, 0.8, f.metal, 0.22
    )
    _spool(f, "Turret • offset pulley", pulley, axis, 10.5, 4)
    from rotary_geometry import POD_PITCH_RADIUS_MM, TURRET_PITCH_RADIUS_MM
    _unequal_belt(f, ring, pulley, axis, TURRET_PITCH_RADIUS_MM, POD_PITCH_RADIUS_MM)
    turret_root = pulley + axis * 4
    f.drum("Turret • remote spindle", turret_root, axis, 8, 13, f.black, 0.4, 32)
    # Point long stay rearwards, attach it to a fixed bridge over the casting.
    turret_y = -disk_y
    anchor = turret_root - 46 * turret_y
    f.rod(
        "Turret • articulated support",
        anchor - 9 * xout - 5.6 * axis,
        (54, 78, 224),
        4.1,
        f.mount,
    )

    f.rod("Turret • pulley hanger", pulley - axis * 5, (27, 33, 237), 3.6, f.mount)
    pod("Nosepiece index", "small", turret_root, axis, turret_y)
    # The lamp pod is remote to lift its 52 mm shell clear of the work surface.
    base = Vector((87, -68, 26))
    lamp = Vector((87, -106, 47))
    for p in (base, lamp):
        _spool(f, "Lamp control transmission", p, xout, 11.5, 4.5)
    _belt(f, "Brightness • folded timing drive", base, lamp, xout, 11.5)
    lamp_root = lamp + 4 * xout
    f.drum("Lamp • remote spindle", lamp_root, xout, 8, 13, f.black, 0.5, 28)
    f.box("Lamp • torque spine", (87.8, -47, 29.3), (6.4, 9, 53), f.mount, 0.7)
    f.box("Lamp • top return", (87.8, -51.4, 55.8), (6.4, 12, 5.6), f.mount, 0.72)
    f.box("Lamp • base rail", (84, -47, 3), (14, 20, 5), f.mount, 0.85)
    f.box("Lamp • remote shaft hanger", (82, -106, 33), (6, 8, 30), f.mount, 1)
    f.drum("Lamp • shaft bushing", (78, -106, 47), xout, 5.5, 9, f.metal, 0.5)
    pod("Illumination level", "small", lamp_root, xout, (0, -0.97814760, -0.20791169))
    _travel_and_condenser(f)
    # Two low-load, limited-travel cranks share a clamp saddle behind the stand.
    for ctrl, h, s in (("iris", 150, -1), ("beam selector", 224, 1)):
        level, near, far = (150, 46, 80) if s < 0 else (194, 44, 74)
        # Cheeks run just outside the 56 mm casting. Each pad compresses on the stand.
        f.box("Rear strap • " + ctrl, (0, far + 4, h), (129, 7, 10), f.mount, 2)
        if h != level:
            for x in (-54, 54):
                f.box(
                    "Elevated clamp saddle",
                    (x, far + 4, (h + level) / 2),
                    (9, 7, h - level + 7),
                    f.mount,
                    1.3,
                )
        f.box(
            "Rear reaction jaw • " + ctrl,
            (0, far + 4, level),
            (67, 7, 12),
            f.mount,
            1.4,
        )
        f.box(
            "Rear strap pad • " + ctrl,
            (0, far + 0.55, level),
            (54, 2, 12),
            f.rubber,
            0.8,
        )
        for x in (-30.5, 30.5):
            f.box(
                "Side clamp cheek",
                (x, (near + far) / 2, level),
                (4.5, far - near + 9, 11),
                f.mount,
                1.1,
            )
        f.box("Front clamping jaw", (0, near - 3, level), (65, 5, 10), f.mount, 1.2)
        rear = _linkage(f, ctrl)
        pod(
            "Aperture iris" if s < 0 else "Optical path selector",
            "small",
            rear,
            Vector((0, 1, 0)),
            zup,
        )
    pod("Condenser height", "small", (-42, -15, 99), (-1, 0, 0), (0, -0.900, -0.436))
    return positions


def _travel_and_condenser(f):
    # Two adjustable roller levers are anchored to a fixed backplate. A striker
    # carried by the moving focus carriage passes the two settable trip heights.
    xout = Vector((1, 0, 0))
    f.box("Focus reference • rail", (33, 24, 119), (5.5, 12, 57), f.mount, 1.5)
    f.box("Focus reference • arm clamp", (26, 31, 101), (17, 20, 5), f.mount, 1)
    for z, label, sign in ((104, "datum", 1), (139, "ceiling", -1)):
        f.box(label + " • limit switch case", (37, 24, z), (5.6, 13, 7.5), f.under, 1)
        for y in (20, 28):
            f.drum(
                label + " • switch screw", (39.7, y, z), xout, 1.15, 0.8, f.metal, 0.25
            )
        a = (39, 20, z + sign * 2)
        b = (39, 14, z + sign * 6)
        f.rod(label + " • roller lever", a, b, 0.8, f.silver)
        f.drum(
            label + " • follower", (37.8, 14, z + sign * 6), xout, 2, 2.8, f.rubber, 0.3
        )
        wire = f.wire(
            label + " • interlock tail",
            [
                (37, 29.8, z),
                (38, 37, z + 4),
                (39, 53, max(z - 5, 114)),
                (40, 74, 120 - 7 * sign),
                (45, 91 - 2 * sign, 101 - 3 * sign),
                (55, 96 - 2.7 * sign, 93),
                (61, 96 - 2.7 * sign, 86.7),
            ],
            0.8,
            f.line,
        )
        wire["contacts"] = [41, 42] if label == "datum" else [43, 44]
    f.box("Reference • interlock junction", (63, 96, 86), (11, 12, 8), f.mount, 1.3)
    f.rod("Junction • stand clip", (63, 96, 83), (27, 91, 73), 2.8, f.mount)
    f.box("Moving stage • reference flag", (40, 13, 124), (5, 7, 12), f.silver, 0.6)
    f.box("Reference flag • horizontal tab", (48, 15, 129), (18, 9, 3), f.mount, 0.7)
    f.box("Reference flag • moving support", (52, 15, 134), (6, 9, 15), f.mount, 0.75)
    # The condenser rack takes a dedicated pod on the slide loader’s local axis driver.
    f.box("Substage • rack-pinion carrier", (-25, -12, 105), (17, 23, 26), f.under, 3)
    f.box("Condenser • slideway", (-18, -23, 108), (8, 12, 38), f.metal, 1)
    f.rod(
        "Condenser • removable carrier arm",
        (-24, -23, 113),
        (-11, -30, 118),
        3.2,
        f.under,
    )
    f.box("Condenser • fixed rail fixing", (-23, -7, 124), (14, 16, 15), f.mount, 1.2)
    f.drum("Condenser • pinion shaft", (-33, -15, 99), (-1, 0, 0), 4, 12, f.metal, 0.35)
    f.drum(
        "Condenser height • 16 mm grip",
        (-42, -15, 99),
        (-1, 0, 0),
        8,
        13,
        f.under,
        0.45,
        32,
    )
    # Stay points rearward away from the loading plane. Bearing face x=-42.
    f.box("Condenser • shoe support", (-31.4, 28, 120), (8.9, 16, 9), f.mount, 0.75)


def _unequal_belt(f, large, small, axis, r0, r1):
    """Thin edge belt band following the external tangents of two unequal circles."""
    from math import acos

    delta = small - large
    u = delta.normalized()
    v = axis.cross(u)
    alpha = acos((r0 - r1) / delta.length)
    samples = []
    for center, r, a, b in (
        (large, r0, alpha, 2 * pi - alpha),
        (small, r1, -alpha, alpha),
    ):
        for i in range(61):
            angle = a + (b - a) * i / 60
            n = u * cos(angle) + v * sin(angle)
            samples.append((center, n, r))
    verts = []
    for z, thick in ((-1.5, 0), (1.5, 0), (1.5, 1.3), (-1.5, 1.3)):
        verts.extend(c + n * (rad + thick) + z * axis for c, n, rad in samples)
    faces = []
    n = len(samples)
    for i in range(4):
        for j in range(n):
            k, nxt = (i + 1) % 4, (j + 1) % n
            faces.append((i * n + j, k * n + j, k * n + nxt, i * n + nxt))
    f.mesh("Nosepiece • endless belt", verts, faces, f.rubber, 0.12)


def _formed_cable(f, name, waypoints, outer_radius, bend_radius):
    """Tangent circular fillets between free spans, clipped to available space."""
    from math import atan2, tan

    p = []
    for xyz in waypoints:
        v = Vector(xyz)
        if not p or (v - p[-1]).length > 0.05:
            p.append(v)
    d = [(b - a).normalized() for a, b in zip(p, p[1:])]
    lengths = [(b - a).length for a, b in zip(p, p[1:])]
    turns = [atan2(a.cross(b).length, a.dot(b)) for a, b in zip(d, d[1:])]
    trim = (
        [0]
        + [
            min(bend_radius * tan(t / 2), 0.94 * lengths[i], 0.94 * lengths[i + 1])
            for i, t in enumerate(turns)
        ]
        + [0]
    )
    for i, length in enumerate(lengths):
        total = trim[i] + trim[i + 1]
        if total > length - 0.05:
            trim[i] *= (length - 0.05) / total
            trim[i + 1] *= (length - 0.05) / total
    segments = []

    def line(a, b):
        segments.append((a, a + (b - a) / 3, b - (b - a) / 3, b))

    start = p[0]
    for i, t in enumerate(turns, 1):
        if t < 0.0005:
            continue
        a, b = p[i] - d[i - 1] * trim[i], p[i] + d[i] * trim[i]
        arm = 4 / 3 * trim[i] * tan(t / 4) / tan(t / 2)
        line(start, a)
        segments.append((a, a + d[i - 1] * arm, b - d[i] * arm, b))
        start = b
    line(start, p[-1])
    wire = f.wire(
        name, [segments[0][0]] + [seg[-1] for seg in segments], outer_radius, f.line
    )
    nodes = wire.data.splines[0].bezier_points
    for i, node in enumerate(nodes):
        node.handle_left_type = node.handle_right_type = "FREE"
        node.handle_left = segments[i - 1][2] if i else node.co
        node.handle_right = segments[i][1] if i < len(segments) else node.co
    return wire


def _axis_harness(f, positions, hx, hy):
    from hub import AXES_DATUM, contact_map, contact_tube, keyed_shell

    # Nine pigtails enter a permanent moulded transition, fixed to the rear
    # cradle. The eight pod connectors can still be serviced individually.
    body = f.box("Axis loom • fixed fan-in", (101, 119, 17.5), (32, 24, 20), f.under, 4)
    body["construction"] = "Permanently overmoulded branches, no stand-side disconnect"
    f.box("Axis loom • cradle foot", (87, 104.5, 3.4), (14, 20, 4), f.mount, 1.0)
    f.box("Axis loom • clamp bracket", (93.5, 113, 6.4), (23, 13, 5.2), f.mount, 1.1)
    f.drum(
        "Axis loom • cradle fastener", (85, 99, 5.2), (0, 0, 1), 2.8, 1.2, f.metal, 0.2
    )
    f.type("Axis loom • stand marking", "AXIS LOOM", (101, 119, 27.54), 2.55, f.silver)

    # Endpoints are on separately moulded strain reliefs. Keep the final short
    # segment normal to its entry plane to protect the outer jacket at the boot.
    stations = {
        "Focus • fine": (
            (98, 107, 22),
            (0, -1, 0),
            [(99, 86, 140), (99, 102, 69), (98, 80, 42)],
        ),
        "Focus • coarse": (
            (85, 125, 13),
            (-1, 0, 0),
            [
                (-103, 92, 132),
                (-101, 116, 69),
                (-79, 129, 14),
                (28, 132, 8),
                (61, 125, 13),
            ],
        ),
        "Stage X": (
            (105, 107, 13),
            (0, -1, 0),
            [(143, -63, 82), (143, -15, 43), (118, 50, 21), (105, 83, 13)],
        ),
        "Stage Y": (
            (112, 107, 13),
            (0, -1, 0),
            [(166, -9, 64), (162, 34, 42), (141, 68, 23), (115, 84, 14)],
        ),
        "Nosepiece index": (
            (90, 107, 22),
            (0, -1, 0),
            [
                (106, -65, 231),
                (112, -49, 221),
                (103, 20, 202),
                (91, 80, 139),
                (88, 89, 60),
                (90, 91, 22),
            ],
        ),
        "Illumination level": (
            (98, 107, 13),
            (0, -1, 0),
            [
                (144, -162, 36),
                (150, -129, 27),
                (142, -61, 31),
                (134, -16, 29),
                (127, 17, 21),
                (103, 65, 9),
                (98, 84, 13),
            ],
        ),
        "Aperture iris": (
            (85, 125, 22),
            (-1, 0, 0),
            [
                (-62, 147, 204),
                (-73, 156, 186),
                (-77, 158, 143),
                (-53, 154, 102),
                (-16, 146, 36),
                (28, 138, 36),
                (51, 128, 25),
                (66, 125, 22),
            ],
        ),
        "Optical path selector": (
            (85, 116.5, 22),
            (-1, 0, 0),
            [
                (62, 138, 272),
                (79, 145, 271),
                (92, 149, 254),
                (94, 150, 210),
                (87, 151, 120),
                (72, 143, 62),
                (60, 124, 29),
            ],
        ),
    }

    def branch(name, face, outward, path, radius, pins):
        face, outward = Vector(face), Vector(outward)
        boot = f.lathe(
            name + " • fan-in relief",
            face,
            outward,
            [(0, 2.45), (1.8, 2.5), (5.9, 1.9), (7.5, radius + 0.13)],
            f.rubber,
        )
        wire = _formed_cable(
            f,
            name + " • loom branch",
            path + [face + outward * 16, face + outward * 7.2],
            radius,
            12.5,
        )
        wire["contacts"] = pins
        boot["contacts"] = pins
        return wire

    for i, (name, tip, direction) in enumerate(positions[:8]):
        # Five circuits land on the six-position cartridge interface. Position
        # six is intentionally unpopulated in the stand harness.
        mount = f.root.all_objects[name]
        for pole in range(5):
            angle = pi / 6 + pole * pi / 3
            offset = Vector((2 * cos(angle), 24.45, 32 + 2 * sin(angle)))
            socket = contact_tube(
                f.mesh,
                name + f" • plug contact {pole + 1}",
                mount.location + mount.rotation_quaternion @ offset,
                0.56,
                0.40,
                1.65,
                f.metal,
            )
            socket.rotation_mode = "QUATERNION"
            socket.rotation_quaternion = mount.rotation_quaternion
            socket["contact_number"] = i * 5 + pole + 1
        face, outward, route = stations[name]
        branch(
            name,
            face,
            outward,
            [tip, tip + direction * 16, *route],
            1.55,
            list(range(i * 5 + 1, i * 5 + 6)),
        )
    branch(
        "Focus limits",
        (105, 107, 22),
        (0, -1, 0),
        [
            (68, 96, 85),
            (76, 98, 83),
            (90, 96, 79),
            (104, 85, 66),
            (105, 84, 34),
        ],
        1.05,
        [41, 42, 43, 44],
    )

    # A single continuous review jacket represents the 44 internal conductors.
    # The circular-profile quarter bend is tangent to straight entry sections.
    cx, panel, cz = AXES_DATUM
    x, y = hx + cx, hy + panel
    start = (121, 120.5, cz)
    radius = 60.0
    corner = x - radius
    end_y = 120.5 - radius
    f.lathe(
        "Axis loom • fan-in trunk relief",
        (116, 120.5, cz),
        (1, 0, 0),
        [(0, 7.8), (1.5, 7.9), (6, 7.2), (11, 6.65)],
        f.rubber,
    )
    route = [start, (corner, 120.5, cz), (x, end_y, cz), (x, 57.5, cz)]
    trunk = f.wire("Axis loom • common jacket", route, 6.30, f.line)
    points = trunk.data.splines[0].bezier_points
    a, b, c, d = [Vector(v) for v in route]
    k = 4 / 3 * (2**0.5 - 1) * radius
    for q, left, right in zip(
        points,
        [a, b - (b - a) / 3, c + Vector((0, k, 0)), d - (d - c) / 3],
        [a + (b - a) / 3, b + Vector((k, 0, 0)), c + (d - c) / 3, d],
    ):
        q.handle_left_type = q.handle_right_type = "FREE"
        q.handle_left, q.handle_right = left, right
    trunk["contacts"] = list(range(1, 45))
    trunk["nominal_bend_radius_mm"] = radius
    trunk["conductor_representation"] = (
        "44 unique mapped circuits carried inside this one outer jacket."
    )
    # A stepped D housing keys the plug. Separate metal receptacle pins and
    # hollow cable contacts retain the rear view of a usable unconnected hub.
    keyed_shell(
        f.mesh,
        "Axis loom • plug D shell",
        (x, y + 1.9, cz),
        (19.36, 4.99),
        (18.98, 4.61),
        4.8,
        f.metal,
    )
    for number, dx, dz, circuit in contact_map():
        socket = contact_tube(
            f.mesh,
            f"Axis loom • socket {number:02d}",
            (x + dx, y + 3.2, cz + dz),
            0.56,
            0.39,
            3.68,
            f.silver,
        )
        socket["circuit"] = circuit
    f.box(
        "Axis loom • connector insert", (x, y + 7.5, cz), (36.5, 1.4, 7.8), f.black, 0.4
    )
    # Lofts narrow the hood to the cable so thumb screws remain accessible.
    levels = [
        (6.6, 20.1, 6.5),
        (8.5, 20.8, 7.4),
        (13.0, 20.8, 7.4),
        (19.0, 16.0, 7.3),
        (24.5, 8.2, 7.0),
    ]
    rings = []
    for depth, w, h in levels:
        ring = []
        for sx, sz, angle in ((1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270)):
            for j in range(5):
                u = (angle + j * 22.5) * pi / 180
                ring.append(
                    (
                        x + sx * (w - 1.4) + 1.4 * cos(u),
                        y + depth,
                        cz + sz * (h - 1.4) + 1.4 * sin(u),
                    )
                )
        rings.append(ring)
    n = len(rings[0])
    faces = [
        tuple(reversed(range(n))),
        tuple(range((len(rings) - 1) * n, len(rings) * n)),
    ]
    faces.extend(
        (r * n + i, r * n + (i + 1) % n, (r + 1) * n + (i + 1) % n, (r + 1) * n + i)
        for r in range(len(rings) - 1)
        for i in range(n)
    )
    f.mesh(
        "Axis loom • tapered plug hood",
        [v for row in rings for v in row],
        faces,
        f.under,
        0.18,
    )
    f.type("Axis loom • hood marking", "AXES", (x, y + 11.7, cz + 7.43), 2.45, f.silver)
    for sign in (-1, 1):
        depart = (x + sign * 23.5, y + 1.95, cz)
        f.drum(
            "Axis loom • captive screw", depart, (0, 1, 0), 1.06, 17.5, f.metal, 0.16
        )
        f.drum(
            "Axis loom • thumb nut",
            (depart[0], y + 13.5, cz),
            (0, 1, 0),
            2.85,
            7.6,
            f.under,
            0.36,
            18,
        )
        contact_tube(
            f.mesh,
            "Axis loom • bored screw eye",
            (depart[0], y + 9.0, cz),
            3.1,
            1.24,
            3.6,
            f.under,
            32,
        )
        f.box(
            "Axis loom • screw ear",
            (x + sign * 20.7, y + 10.8, cz),
            (2.9, 3.6, 5.7),
            f.under,
            0.75,
        )
    f.lathe(
        "Axis loom • hood trunk relief",
        (x, y + 24.35, cz),
        (0, 1, 0),
        [(0, 7.0), (2, 7.1), (5.5, 6.8), (8.9, 6.6)],
        f.rubber,
    )


def _loom(f, positions, hub):
    f.sub("05 • Operator hub and wiring")
    hx, hy = 220, -20
    f.instance("Desktop motion hub", hub, (hx, hy, 0))
    _axis_harness(f, positions, hx, hy)
    f.box(
        "Camera lead • host connector", (146, -36, 17.5), (15, 11, 6.7), f.rubber, 1.2
    )
    f.box("DC lead • right angle plug", (145, 0, 17.5), (17, 8.8, 9), f.rubber, 1.9)
    f.wire(
        "DC power lead",
        [
            (140, 0, 17.5),
            (131, 9, 15),
            (128, 51, 7),
            (126, 107, 2.8),
            (164, 139, 8),
            (185, 141, 10),
        ],
        1.75,
        f.line,
    )

    # The condenser is the ninth independent axis and lands at the loader,
    # whose local motor electronics share the hub's peripheral link.
    _, extra_plug, extra_dir = positions[8]
    jack = Vector((-250, -39, 12))
    f.drum("Loader AUX • jack", jack, (0, 1, 0), 5.6, 2.6, f.mount, 0.6)
    f.drum(
        "Loader AUX • plug",
        jack + Vector((0, 2.1, 0)),
        (0, 1, 0),
        4.5,
        9,
        f.metal,
        0.6,
        24,
    )
    f.drum(
        "Loader AUX • boot",
        jack + Vector((0, 10.5, 0)),
        (0, 1, 0),
        3,
        8,
        f.rubber,
        0.45,
    )
    f.wire(
        "Condenser height • expansion link",
        [
            extra_plug,
            extra_plug + extra_dir * 7,
            (-90, -72, 65),
            (-104, -74, 21),
            (-129, -33, 4),
            (-166, -19, 3),
            (-216, -16, 3.7),
            (-245, -13, 10),
            (-250, -20, 12),
        ],
        1.55,
        f.line,
    )
    # Compact AC adapter with integrated fold-down plug shown folded for transport.
    f.box(
        "Power supply • insulated housing", (209, 141, 11), (50, 35, 21), f.under, 4.8
    )
    f.box("Power supply • back seam", (211, 141, 20.4), (40, 30, 2), f.black, 0.8)
    for dx in (-6, 6):
        f.box(
            "Folded AC contact", (213 + dx, 141, 21.45), (3.75, 15, 1.25), f.metal, 0.55
        )
    f.drum(
        "Power supply • strain relief",
        (183, 141, 10),
        (-1, 0, 0),
        3.1,
        6,
        f.rubber,
        0.5,
    )


def build_installed(pod_collection, hub_collection, cups=None):
    """Return the installed reference scene collection; source assets remain editable."""
    f = _Fixture()
    turret, axis = _stand(f)
    _stage(f)
    pods = _coupled_pods(f, pod_collection, cups)
    ends = _accessories(f, pods, turret, axis)
    _loom(f, ends, hub_collection)
    f.root["instrument"] = "Illustrative manual trinocular microscope, Gemko-informed."
    f.root["datum"] = "Slide centre (0,-32,156) mm. Front/operator direction -Y."
    f.root["nominals"] = (
        "55.5 / 37.5 mm focus adapter bores; other fixture dimensions illustrative."
    )
    f.root["connections"] = (
        "01 fine, 02 coarse, 03 X, 04 Y, 05 turret, 06 light, 07 iris, 08 beam selector; loader AUX condenser height"
    )
    return f.root
