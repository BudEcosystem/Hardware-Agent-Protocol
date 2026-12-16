"""TriAct desktop hub exterior study. Positive Y is the cable side; units are mm."""

import math
import bpy

TAU = math.tau


# Nominal 44-position keyed interface. Mating views share the same coordinates.
AXES_DATUM = (-16.0, 45.1, 17.5)


def contact_map():
    numbers = range(1, 45)
    layout = [
        (2.18 * (i - (count - 1) / 2) + offset, z)
        for count, offset, z in ((15, -0.24, 2.22), (15, 0.38, 0), (14, 0, -2.22))
        for i in range(count)
    ]
    circuits = [f"AX{a:02d}.{k}" for a in range(1, 9) for k in range(1, 6)] + [
        "DATUM.1",
        "DATUM.2",
        "CEILING.1",
        "CEILING.2",
    ]
    return [(i, x, z, c) for i, (x, z), c in zip(numbers, layout, circuits)]


def _wall(create, name, origin, outer, inner, length, material):
    verts = [
        (x, y, z)
        for outline, y in ((outer, 0), (outer, length), (inner, length), (inner, 0))
        for x, z in outline
    ]
    n = len(outer)
    faces = [
        (
            j * n + i,
            j * n + (i + 1) % n,
            (j + 1) % 4 * n + (i + 1) % n,
            (j + 1) % 4 * n + i,
        )
        for j in range(4)
        for i in range(n)
    ]
    obj = create(name, verts, faces, material)
    obj.location = origin
    return obj


def contact_tube(create, name, origin, outer, inner, length, material, sides=20):
    circle = [
        (math.cos(i * TAU / sides), math.sin(i * TAU / sides)) for i in range(sides)
    ]
    return _wall(
        create,
        name,
        origin,
        [(outer * x, outer * z) for x, z in circle],
        [(inner * x, inner * z) for x, z in circle],
        length,
        material,
    )


def keyed_shell(create, name, origin, outer, inner, length, material):
    def outline(w, h):
        # Rounded asymmetric D profile prevents an inverted plug entering.
        corners = [(-w, h), (w, h), (w - 2.2, -h), (-w + 2.2, -h)]
        pts = []
        for i, (x, z) in enumerate(corners):
            prev, nxt = corners[i - 1], corners[(i + 1) % 4]

            def near(target):
                dx, dz = target[0] - x, target[1] - z
                scale = 2 / math.hypot(dx, dz)
                return x + scale * dx, z + scale * dz

            a, b = near(prev), near(nxt)
            for j in range(7):
                t = j / 6
                pts.append(
                    (
                        (1 - t) ** 2 * a[0] + 2 * t * (1 - t) * x + t * t * b[0],
                        (1 - t) ** 2 * a[1] + 2 * t * (1 - t) * z + t * t * b[1],
                    )
                )
        return pts

    return _wall(
        create, name, origin, outline(*outer), outline(*inner), length, material
    )


def finish(name, rgb, metal=0.0, rough=0.32, emit=0.0):
    m = bpy.data.materials.new("Hub · " + name)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    p.inputs["Base Color"].default_value = (*rgb, 1)
    p.inputs["Metallic"].default_value = metal
    p.inputs["Roughness"].default_value = rough
    if emit:
        p.inputs["Emission Color"].default_value = (*rgb, 1)
        p.inputs["Emission Strength"].default_value = emit
    return m


class Enclosure:
    def __init__(self, collection):
        self.collection = collection
        self.pearl = finish("Pearl polymer", (0.79, 0.78, 0.73), 0.14, 0.30)
        self.black = finish("Graphite elastomer", (0.021, 0.028, 0.032), 0.12, 0.38)
        self.silver = finish(
            "Glass bead blasted aluminium", (0.50, 0.54, 0.55), 0.83, 0.29
        )
        self.ink = finish("Graphite ink", (0.065, 0.080, 0.084), 0.06)
        self.glass = finish("Smoked optical window", (0.005, 0.014, 0.019), 0.25, 0.17)
        self.mint = finish("Phosphor", (0.39, 0.89, 0.75), 0.08, 0.25, 0.65)
        self.white = finish("Display and port legend", (0.80, 0.89, 0.87), 0.03, 0.36)
        self.coral = finish("Vermilion stop key", (0.88, 0.095, 0.034), 0.22, 0.26)
        self.pins = finish("Contact plating", (0.68, 0.47, 0.19), 0.86, 0.26)

    def mesh(self, name, points, faces, material):
        data = bpy.data.meshes.new(name)
        data.from_pydata(points, [], faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        self.collection.objects.link(obj)
        data.materials.append(material)
        return obj

    def rings(self, name, rows, material):
        n = len(rows[0])
        faces = [tuple(reversed(range(n)))]
        for r in range(len(rows) - 1):
            for i in range(n):
                j = (i + 1) % n
                faces.append((r * n + i, r * n + j, (r + 1) * n + j, (r + 1) * n + i))
        faces.append(tuple(range((len(rows) - 1) * n, len(rows) * n)))
        obj = self.mesh(name, sum(rows, []), faces, material)
        for f in list(obj.data.polygons)[1:-1]:
            f.use_smooth = True
        return obj

    def case(self, name, profiles, material, at=(0, 0, 0)):
        rows = []
        for z, w, d, r in profiles:
            row = []
            for sx, sy, a in [(1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270)]:
                for step in range(13):
                    rad = math.radians(a + step * 7.5)
                    row.append(
                        (
                            sx * (w / 2 - r) + r * math.cos(rad),
                            sy * (d / 2 - r) + r * math.sin(rad),
                            z,
                        )
                    )
            rows.append(row)
        obj = self.rings(name, rows, material)
        obj.location = at
        return obj

    def tile(self, name, w, d, h, r, at, material):
        rim = min(0.24, h / 4, r / 4)
        return self.case(
            name,
            [
                (0, w - rim, d - rim, r - rim / 2),
                (rim, w, d, r),
                (h - rim, w, d, r),
                (h, w - rim, d - rim, r - rim / 2),
            ],
            material,
            at,
        )

    def turned(self, name, profile, at, material, n=96, flute=0):
        rows = []
        for z, r in profile:
            row = []
            for i in range(n):
                a = TAU * i / n
                rr = r - flute * (0.5 + 0.5 * math.cos(60 * a))
                row.append((rr * math.cos(a), rr * math.sin(a), z))
            rows.append(row)
        obj = self.rings(name, rows, material)
        obj.location = at
        return obj

    def label(
        self,
        name,
        body,
        at,
        size,
        material,
        rotation=(0, 0, 0),
        align="LEFT",
        spacing=1.0,
    ):
        data = bpy.data.curves.new(name, "FONT")
        data.body, data.size, data.align_x = body, size, align
        data.space_character = spacing
        data.resolution_u = 8
        obj = bpy.data.objects.new(name, data)
        self.collection.objects.link(obj)
        obj.location, obj.rotation_euler = at, rotation
        obj.data.materials.append(material)
        return obj

    def rear_axes(self):
        cx, y, cz = AXES_DATUM
        plate = self.tile(
            "Axes · connector flange", 53.1, 15, 1.0, 3, (cx, y, cz), self.silver
        )
        plate.rotation_euler.x = -math.pi / 2
        keyed_shell(
            self.mesh,
            "Axes · polarized shroud",
            (cx, y + 1, cz),
            (20, 5.6),
            (19.53, 5.13),
            4.5,
            self.silver,
        )
        insert = self.tile(
            "Axes · contact bed", 36.8, 8.4, 0.82, 2.0, (cx, y + 1, cz), self.black
        )
        insert.rotation_euler.x = -math.pi / 2
        for number, dx, dz, circuit in contact_map():
            pin = self.turned(
                f"Axes · pin {number:02d}",
                [(0, 0.31), (2.85, 0.31), (3.10, 0.19)],
                (cx + dx, y + 1.80, cz + dz),
                self.pins,
                n=14,
            )
            pin.rotation_euler.x = -math.pi / 2
            pin["circuit"] = circuit
        for sign in (-1, 1):
            post = contact_tube(
                self.mesh,
                "Axes · screw post",
                (cx + sign * 23.5, y + 1, cz),
                2.7,
                1.18,
                4.55,
                self.silver,
                6,
            )
            post["thread_envelope"] = (
                "Nominal captive-screw fixture; helical flanks unmodeled"
            )
        self.label(
            "Axes · legend",
            "MICROSCOPE",
            (cx, y + 0.17, 26.9),
            2.6,
            self.white,
            (math.pi / 2, 0, math.pi),
            align="CENTER",
        )

    def build(self):
        for x in [-49, 49]:
            for y in [-30, 30]:
                self.turned(
                    "Damped foot",
                    [(0, 5.8), (0.5, 6.5), (2.3, 6.5)],
                    (x, y, 0),
                    self.black,
                )
        self.case(
            "Lower tub · graphite",
            [
                (1.9, 120, 78, 13),
                (2.4, 124, 82, 14),
                (4.5, 129, 87, 15),
                (7.4, 131, 89, 15.8),
                (11.6, 132, 90, 16),
            ],
            self.black,
        )
        self.case(
            "Parting line · soft seal",
            [(11.6, 131.4, 89.4, 15.8), (12.4, 131.4, 89.4, 15.8)],
            self.ink,
        )
        self.case(
            "Upper moulding · continuous shoulder",
            [
                (12.4, 131.7, 89.7, 15.9),
                (12.8, 132, 90, 16),
                (22.5, 132, 90, 16),
                (25.5, 131.4, 89.4, 15.7),
                (27.5, 130, 88, 15.1),
                (29.2, 127, 85, 14),
                (30.2, 123.4, 81.4, 13),
                (30.5, 120.5, 78.5, 12),
            ],
            self.pearl,
        )

        # Service the axis loom and peripheral bus independently from this rear panel.
        plate = self.tile(
            "Connector panel", 110, 25, 1.1, 4, (0, 43.93, 17), self.black
        )
        plate.rotation_euler.x = -math.pi / 2
        self.rear_axes()
        # Distinct side connectors: camera USB-A, host USB-C, 12 V DC.
        for name, y, w, h, legend in [
            ("Camera", -16, 13.9, 6.0, "CAM"),
            ("Host", 2, 9.4, 4.1, "HOST"),
            ("Power", 20, 8.7, 8.7, "12V"),
        ]:
            for k, mat in enumerate([self.silver, self.black]):
                rim = self.tile(
                    name + (" · bezel" if k == 0 else " · opening"),
                    w - k * 1.4,
                    h - k * 1.3,
                    0.55,
                    min(1.6, h / 3),
                    (-65.97 - k * 0.50, y, 17.5),
                    mat,
                )
                # local x along -Y, local y along Z, normal -X
                rim.rotation_euler = (math.pi / 2, 0, -math.pi / 2)
            if name in ("Camera", "Host"):
                tongue = self.tile(
                    name + " · connector tongue",
                    w * 0.7,
                    1,
                    0.15,
                    0.3,
                    (-67.0, y, 17.45),
                    self.ink,
                )
                tongue.rotation_euler = (math.pi / 2, 0, -math.pi / 2)
            else:
                center = self.turned(
                    "DC center pin",
                    [(0, 0.8), (0.14, 0.8)],
                    (-67.1, y, 17.5),
                    self.silver,
                )
                center.rotation_euler.y = -math.pi / 2
            self.label(
                name + " · legend",
                legend,
                (-66.06, y, 21.8),
                2,
                self.ink,
                (math.pi / 2, 0, -math.pi / 2),
                align="CENTER",
            )
        for z0, z1, r, mat in [
            (0, 0.75, 5.1, self.silver),
            (0.75, 1.0, 4.4, self.black),
        ]:
            face = self.turned(
                "EXT · peripheral bus jack", [(z0, r), (z1, r)], (42, 44.99, 17.5), mat
            )
            face.rotation_euler.x = -math.pi / 2
        for i in range(6):
            a = i * TAU / 6
            pin = self.turned(
                "EXT · contact",
                [(0, 0.47), (0.08, 0.47)],
                (42 + 2.2 * math.sin(a), 46.01, 17.5 + 2.2 * math.cos(a)),
                self.pins,
                n=16,
            )
            pin.rotation_euler.x = -math.pi / 2
        self.label(
            "EXT · legend",
            "LOADER",
            (42, 45.08, 25.7),
            2.6,
            self.white,
            (math.pi / 2, 0, math.pi),
            align="CENTER",
        )
        # Graphic inlay and light window. Static concept screen, data text is editable.
        self.tile(
            "Status window · gasket", 63, 28, 0.45, 5, (-22, 8, 30.49), self.black
        )
        self.tile(
            "Status window · glass", 62, 27, 0.40, 4.7, (-22, 8, 30.92), self.glass
        )
        self.label(
            "Display · selected axis", "Fine focus", (-48, 8.8, 31.34), 6.3, self.white
        )
        self.label(
            "Display · axis designation",
            "AXIS   01",
            (-48, 15.4, 31.34),
            2.7,
            self.mint,
            spacing=1.1,
        )
        self.label(
            "Display · units", "JOG   /   DEG", (-48, -1.3, 31.34), 2.6, self.mint
        )
        for i in range(12):
            self.tile(
                "Display · encoder trace",
                0.42,
                1.5 + 0.44 * (i % 4),
                0.06,
                0.15,
                (-14 + i * 1.55, -0.6, 31.33),
                self.mint if i < 7 else self.ink,
            )
        # Jog wheel includes a separate thumb dish above its fluted metal rim.
        self.turned(
            "Jog · shadow ring",
            [(0, 13.7), (0.5, 13.9), (0.8, 13.6)],
            (33, 8, 30.47),
            self.black,
        )
        self.turned(
            "Jog · fluted collar",
            [(0, 11.9), (0.6, 12.5), (3.4, 12.5), (3.9, 12.0)],
            (33, 8, 31.05),
            self.silver,
            360,
            0.22,
        )
        self.turned(
            "Jog · thumb dish",
            [(0, 11.65), (0.22, 11.5), (0.25, 10.8), (0.10, 9.2), (0.06, 6.8)],
            (33, 8, 34.91),
            self.black,
        )
        self.tile("Jog · index", 0.55, 3.3, 0.06, 0.24, (33, 16.6, 35.14), self.white)
        # Prominent red control occupies its own corner, is usable with power absent.
        self.turned(
            "Stop · protective bezel",
            [(0, 6.7), (0.45, 7.1), (1.1, 6.8)],
            (44, -22, 30.45),
            self.ink,
        )
        self.turned(
            "Stop · tactile key",
            [(0, 5.65), (0.35, 6.0), (1.9, 6.0), (2.3, 5.6)],
            (44, -22, 31.38),
            self.coral,
        )
        self.tile(
            "Stop · square mark", 3.0, 3.0, 0.06, 0.4, (44, -22, 33.68), self.white
        )
        self.label(
            "Stop · key legend",
            "STOP",
            (32.7, -23, 30.53),
            2.65,
            self.ink,
            align="RIGHT",
        )
        self.label("Hub · signature", "TriAct", (-52, -25, 30.54), 7.6, self.ink)
        self.label(
            "Hub · designation",
            "MOTION HUB",
            (-28, -24.7, 30.54),
            2.9,
            self.ink,
            spacing=1.14,
        )
        self.tile(
            "Power · inset", 9, 1.4, 0.18, 0.6, (-34, -44.98, 18), self.black
        ).rotation_euler.x = math.pi / 2
        self.tile(
            "Power · indicator", 6.8, 0.75, 0.2, 0.35, (-34, -45.16, 18), self.mint
        ).rotation_euler.x = math.pi / 2
        # Four screw heads in the service underside.
        for x in [-44, 44]:
            for y in [-26, 26]:
                self.turned(
                    "Base · screw", [(0, 2.05), (0.2, 2.05)], (x, y, 1.80), self.silver
                )
                self.turned(
                    "Base · hex socket",
                    [(0, 0.91), (0.08, 0.91)],
                    (x, y, 1.74),
                    self.black,
                    n=6,
                )


def build_hub():
    col = bpy.data.collections.new("Hub")
    Enclosure(col).build()
    return col
