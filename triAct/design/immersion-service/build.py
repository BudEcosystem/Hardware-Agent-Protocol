"""Build the detachable wet-service CAD study in an independent copy of the installed workstation."""

from pathlib import Path
import bpy
import hashlib
import math
import sys
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
SRC = HERE.parent / "hub-chassis/review/Installed-workstation.blend"
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from build import box, circle, boolean, stl, cone, clone  # noqa: E402

sys.path.insert(0, str(HERE))
from fiducial import BITS  # noqa: E402
from animation import rig  # noqa: E402

PARK = -120.0
BEAM = -29.877
HEIGHT = 157.64
CHANNEL = {"glass": -14.0, "oil": 0.0, "lens": 14.0}
colors = dict(
    graphite=(0.075, 0.112, 0.128),
    rail=(0.38, 0.46, 0.47),
    ivory=(0.80, 0.73, 0.58),
    orange=(0.90, 0.35, 0.09),
    teal=(0.095, 0.46, 0.49),
    blue=(0.23, 0.42, 0.59),
    glass=(0.36, 0.63, 0.68),
    paper=(0.91, 0.88, 0.78),
    dark=(0.025, 0.04, 0.045),
    steel=(0.59, 0.64, 0.63),
    amber=(0.56, 0.26, 0.08),
)
materials = {}


def prepare(q, name, group, mat):
    q.name = "Wet | " + name
    q["service_group"] = group
    q.data.materials.append(materials[mat])
    q.color = (*colors[mat], 1.0)
    for c in list(q.users_collection):
        c.objects.unlink(q)
    col.objects.link(q)
    return q


def cub(name, g, mat, x0, x1, y0, y1, z0, z1):
    return prepare(box(name, x0, x1, y0, y1, z0, z1), name, g, mat)


def cyl(name, g, mat, p, v, r, length):
    v = Vector(v).normalized()
    m = (
        Matrix.Translation(Vector(p))
        @ Vector((0, 0, 1)).rotation_difference(v).to_matrix().to_4x4()
    )
    q = circle(name, 0, 0, r, 0, length, 48)
    q.data.transform(m)
    return prepare(q, name, g, mat)


def cut(q, tool):
    return boolean(q, tool, "DIFFERENCE")


def rect(name, g, mat, x, y, z, w, h, t):
    return cub(name, g, mat, x - w / 2, x + w / 2, y - h / 2, y + h / 2, z, z + t)


def cup(name, g, mat, x, y, z, w, h, depth, wall):
    q = rect(name, g, mat, x, y, z, w, h, depth)
    return cut(
        q,
        box(
            "cavity",
            x - w / 2 + wall,
            x + w / 2 - wall,
            y - h / 2 + wall,
            y + h / 2 - wall,
            z + wall,
            z + depth + 1,
        ),
    )


def letters(name, txt, p, size):
    f = bpy.data.curves.new(name, "FONT")
    f.body = txt
    f.size = size
    f.align_x = "CENTER"
    f.extrude = 0.025
    q = bpy.data.objects.new("Wet | " + name, f)
    col.objects.link(q)
    q.location = p
    q.data.materials.append(materials["paper"])
    q.color = (*colors["paper"], 1)
    q["service_group"] = "fixed"


def freeze_stand():
    sc.frame_set(312)
    roots = {
        "Slide transfer X",
        "Slide transfer Y",
        "Slide jaw near",
        "Slide jaw far",
        "Slide retainer flexure",
        "Specimen slide on stage",
    }
    for name in roots:
        q = bpy.data.objects[name]
        pose = q.location.copy()
        q.animation_data_clear()
        q.location = pose
    bpy.data.objects["Slide transfer X"].location.x = -174
    bpy.data.objects["Slide transfer Y"].location.y = 0
    host = bpy.data.collections["Installed system"]
    for q in list(host.all_objects):
        if q.parent:
            continue
        if (
            q.name.startswith(
                (
                    "Stage saddle",
                    "Mechanical stage •",
                    "Stage Y carriage",
                    "Stage X vernier",
                    "Vernier graduation",
                    "Stage register",
                    "Stage holder",
                    "Clip servo •",
                    "Specimen slide on stage",
                    "Slide retainer flexure",
                )
            )
            or q.get("focus_family") == "moving"
        ):
            q.location.z -= 4
            q["wet_stage_member"] = True
    pivot = bpy.data.objects["Revolving nosepiece"].matrix_world.translation.copy()
    axis = (bpy.data.objects["Turret bearing"].matrix_world.translation - pivot).normalized()
    rotation = (
        Matrix.Translation(pivot) @ Matrix.Rotation(math.pi, 4, axis) @ Matrix.Translation(-pivot)
    )
    for q in host.all_objects:
        if q.name.split(" • ")[0] in ("4x", "10x", "40x", "100x"):
            q.matrix_world = rotation @ q.matrix_world
    sc.frame_set(1)
    bpy.context.view_layer.update()


def stage_hardware():
    tray = rect("detachable bench shoe", "fixed", "graphite", 0, -260, 0, 98, 115, 8)
    for x in (-39, 39):
        for y in (-305, -214):
            cut(tray, circle("bench M6", x, y, 3.4, -1, 9))
            cyl("seat M6", "fixed", "steel", (x, y, 4), (0, 0, 1), 4.7, 3.8)
        cub("keyed extrusion upright", "fixed", "ivory", x - 6, x + 6, -249, -229, 8, 132)
        cub("upright center groove", "fixed", "graphite", x - 2, x + 2, -249.2, -248.9, 12, 126)
    rect("tower bridge", "fixed", "graphite", 0, -244, 128, 119, 48, 3.4)
    for y in (-257, -235):
        cyl("selector X guide", "fixed", "steel", (-59, y, 138), (1, 0, 0), 2.5, 118)
    cyl("X indexing leadscrew", "fixed", "rail", (-60, -246, 138), (1, 0, 0), 2.2, 120)
    cub("X stepper and encoder", "fixed", "graphite", 60, 84, -257, -235, 131.5, 149)
    q = rect("X cross-saddle", "selector", "teal", 0, -246, 140.95, 57, 34, 2.5)
    for y, r, clear in ((-257, 3.8, 2.65), (-235, 3.8, 2.65), (-246, 3.5, 2.24)):
        union = cyl("mount integral bearing", "selector", "teal", (-8, y, 138), (1, 0, 0), r, 16)
        boolean(q, union, "UNION")
        cut(q, cyl("X bearing bore", "selector", "steel", (-10, y, 138), (1, 0, 0), clear, 20))

    for x in (-25.8, 25.8):
        cyl("Z linear guide", "selector", "steel", (x, -246, 142.5), (0, 0, 1), 1.5, 12.6)
        ear = cub(
            "Z carriage wing",
            "bank",
            "ivory",
            min(x - 2.8, -19 if x < 0 else 19),
            max(x + 2.8, -19 if x < 0 else 19),
            -249,
            -243,
            146.3,
            149.3,
        )
        cut(ear, cyl("Z bore", "bank", "steel", (x, -246, 143.5), (0, 0, 1), 1.66, 9))
    for x in (-56, 56):
        fixed = cub(
            "X shaft end support", "fixed", "ivory", x - 2.2, x + 2.2, -261, -231, 131.4, 142.0
        )
        for yy, rad in ((-257, 2.55), (-246, 2.4), (-235, 2.55)):
            cut(fixed, cyl("fixed bore", "fixed", "rail", (x - 3, yy, 138), (1, 0, 0), rad, 6))

    rect("three channel Y backbone", "bank", "ivory", 0, -214, 146.3, 41, 169, 3)
    cub("Z voice coil and hard stop", "selector", "graphite", -28, -21, -280, -269, 132, 143)
    for name, x in CHANNEL.items():
        for yy in (-292.0, -135.0):
            end = rect(name + " Y guide end", "bank", "ivory", x, yy, 149.15, 11.8, 3.8, 5.0)
            for dx, r in ((-4.0, 1.26), (4.0, 1.26), (0, 1.5)):
                cut(
                    end,
                    cyl(
                        "guide profile",
                        "bank",
                        "steel",
                        (x + dx, yy - 2.2, 151.6),
                        (0, 1, 0),
                        r,
                        4.4,
                    ),
                )
        for d in (-4.0, 4.0):
            cyl(name + " Y guides", "bank", "steel", (x + d, -295, 151.6), (0, 1, 0), 1.25, 164)
        cyl(name + " Y leadscrew", "bank", "rail", (x, -294, 151.5), (0, 1, 0), 1.2, 164)
        cub(name + " Y stepper encoder", "bank", "graphite", x - 5, x + 5, -307, -295, 145.5, 157.5)
        cub(
            name + " moving Web/syringe saddle",
            name,
            "graphite",
            x - 5.8,
            x + 5.8,
            -255,
            -235,
            153.2,
            155.4,
        )
        for xx in (x - 4, x + 4):
            cut(
                cyl("bushing " + name, name, "teal", (xx, -252, 151.6), (0, 1, 0), 2.05, 12),
                cyl("bush bore", name, "rail", (xx, -253, 151.6), (0, 1, 0), 1.4, 14),
            )
        cut(
            cyl("captive nut " + name, name, "amber", (x, -243, 151.5), (0, 1, 0), 2.05, 5),
            cyl("nut thread envelope", name, "rail", (x, -244, 151.5), (0, 1, 0), 1.24, 7),
        )
    # Separate replaceable fluoropolymer-lined waste cup under the parked nozzle.
    # A fixed receiver slides out sideways outside the moving bank.
    q = cup("removable capped waste carrier", "fixed", "teal", 86, -186, 140, 20, 27, 18, 2)
    rect("waste bottle cover", "fixed", "graphite", 86, -186, 158, 20, 27, 1.5)
    cyl("waste transfer fitting", "fixed", "amber", (86, -181, 159.5), (0, 0, 1), 2.3, 3.0)
    cub("waste shelf", "fixed", "ivory", 74, 98, -239, -171, 137, 140)
    cub("waste shelf bracket", "fixed", "ivory", 59, 79, -242, -233, 133, 138)
    reservoir = cup("removable service liner tray", "fixed", "ivory", 0, -322, 7, 83, 24, 12, 2.4)
    for x, k in ((-25, "LENS"), (0, "OIL"), (25, "GLASS")):
        cyl(
            k + " docked sealed cleaner or prime vial",
            "fixed",
            "glass",
            (x, -322, 9.4),
            (0, 0, 1),
            6.5,
            13,
        )
        cyl(k + " keyed drybreak cap", "fixed", "graphite", (x, -322, 22.4), (0, 0, 1), 7.0, 3)
    cub("lower service shelf", "fixed", "graphite", -45, 45, -337, -298, 5, 7)
    for x, kind, dz in ((-29.5, "glass", 153.6), (29.5, "lens", 158.1)):
        sign = -1 if x < 0 else 1
        outer = x + sign * 4.0
        cyl(
            kind + " sealed cleaner metering head",
            "fixed",
            "teal",
            (outer, -289, 184.5),
            (0, 1, 0),
            2.65,
            14.0,
        )
        cyl(
            kind + " wetting line along outer beam",
            "fixed",
            "steel",
            (outer, -275, 184.5),
            (0, 1, 0),
            0.48,
            160.0,
        )
        cyl(
            kind + " dock-only wetting post",
            "fixed",
            "rail",
            (outer, -115, dz),
            (0, 0, 1),
            0.50,
            184.5 - dz,
        )
        direction = Vector((x - outer, -5.0, 0.0))
        cyl(
            kind + " anti-drip tip aimed at parked paper",
            "fixed",
            "steel",
            (outer, -115, dz),
            direction,
            0.45,
            direction.length,
        )
    drain = cup("parked oil prime drain", "bank", "teal", 0, -120.6, 150.0, 7.6, 8.8, 2.2, 0.65)
    cut(drain, circle("prime drain", 1.0, -123, 0.8, 149.5, 152.5))
    cub("prime drain mounting tongue", "bank", "ivory", -2.5, 2.5, -134, -124.4, 149.0, 150.8)
    cyl("waste drain barb", "bank", "amber", (1.0, -123, 147.8), (0, 0, 1), 1.25, 2.3)
    letters("front legend", "TRIACT   /   IMMERSION", (0, -286, 8.1), 4)
    stl(reservoir, OUT / "dry-vial-carrier.stl", "flat")


def cartridges():
    # A common X/Z selector positions only one extended Y wand over the glass.
    for name, x in CHANNEL.items():
        if name == "oil":
            cyl("100 uL glass barrel", name, "glass", (x, -238, 164.5), (0, 1, 0), 3.875, 70)
            cyl("100 uL plunger", name, "steel", (x, -258, 164.5), (0, 1, 0), 0.72, 54)
            cyl("plunger drive coupler", name, "orange", (x, -261, 164.5), (0, 1, 0), 3.1, 5)
            cub("metering screw motor", name, "graphite", x - 5, x + 5, -281, -261, 156, 170)
            cyl("PTFE ferrule", name, "ivory", (x, -168, 164.5), (0, 1, 0), 3.0, 5)
            for y in (-235, -183):
                q = cub(
                    "slotted barrel saddle",
                    name,
                    "ivory",
                    x - 5.1,
                    x + 5.1,
                    y - 2,
                    y + 2,
                    155.4,
                    166.0,
                )
                hole = cyl("saddle-bore", name, "steel", (x, y - 4, 164.5), (0, 1, 0), 4.0, 8)
                cut(q, hole)
            cyl(
                "PFA line inclined back",
                name,
                "steel",
                (x, -163, 164.5),
                (0, 24, -8.5),
                0.62,
                math.hypot(24, 8.5),
            )
            cyl("blunt dispense arm", name, "steel", (x, -139, 156), (0, 1, 0), 0.62, 19.0)
            cyl("blunt nozzle OD", name, "steel", (x, PARK, 154.55), (0, 0, 1), 0.50, 1.45)
            cyl("metering orifice", name, "dark", (x, PARK, 154.53), (0, 0, 1), 0.21, 0.025)
            continue
        color = "blue" if name == "glass" else "teal"
        q = cup(
            name + " removable partitioned cassette", name, color, x, -225, 155.4, 12.6, 49, 19, 1.4
        )
        partition = box("sealed partition", x - 6.25, x + 6.25, -225.8, -224.2, 155.85, 173.7)
        boolean(q, partition, "UNION")
        for y in (-237, -213):
            hole = cyl("axle boring", name, "steel", (x - 8, y, 164.0), (1, 0, 0), 1.6, 16)
            cut(q, hole)
        for yy in (-225.0, -201.0):
            cut(
                q,
                box(
                    "clean protected strip port",
                    x - 3.35,
                    x + 3.35,
                    yy - 1.8,
                    yy + 1.8,
                    171.6,
                    172.55,
                ),
            )
        cut(q, box("dirty return port", x - 3.4, x + 3.4, -202.8, -199.8, 158.0, 159.2))
        yy = -244 if name == "glass" else -208
        boolean(
            q, box("polarizing tab", x - 7.05, x - 5.8, yy - 2.0, yy + 2.0, 156.0, 158.05), "UNION"
        )
        stl(q, OUT / (name + "-dry-web-cassette.stl"), "flat")
        for y, kind, r, mat in (
            (-237, "clean supply", 7.4, "paper"),
            (-213, "used takeup", 5.4, "amber"),
        ):
            cyl(
                name + " " + kind + " paper roll", name, mat, (x - 2.5, y, 164.0), (1, 0, 0), r, 5.0
            )
            cyl(
                name + " " + kind + " replaceable spindle",
                name,
                "steel",
                (x - 6.9, y, 164.0),
                (1, 0, 0),
                1.35,
                13.8,
            )
        cover = rect(name + " transparent lid", name, "glass", x, -225, 174.4, 12.6, 49, 1.15)
        cover.hide_render = False  # The cutaway render removes the fitted lids only for inspection.
        for y in (-237, -213):
            cyl(
                name + " spool encoder and takeup socket",
                name,
                "graphite",
                (x + 6.35, y, 164),
                (1, 0, 0),
                2.6,
                1.2,
            )
        # Parallel isolated sheet lanes take clean and used web to the rounded replaceable shoe.
        mid = 156.73 if name == "glass" else 155.55
        cub(
            name + " sprung steel wand",
            name,
            "rail",
            x - 2,
            x + 2,
            -202,
            PARK - 1.0,
            mid - 0.23,
            mid + 0.23,
        )
        width = 5.8 if name == "glass" else 3.05
        # Clean web crosses the partition only inside a closed liner passage.
        for zz in (171.58, 172.48):
            cub(
                name + " supply conduit cover",
                name,
                color,
                x - 3.45,
                x + 3.45,
                -234,
                -200.65,
                zz,
                zz + 0.10,
            )
        for dx in (-3.45, 3.35):
            cub(
                name + " supply conduit sidewall",
                name,
                color,
                x + dx,
                x + dx + 0.10,
                -234,
                -200.65,
                171.6,
                172.53,
            )
        for zz, y0, zend, kind in (
            (172.0, -236.0, mid + 0.34, "fresh web"),
            (158.6, -213.0, mid - 0.34, "used web return"),
        ):
            cub(
                name + " protected " + kind,
                name,
                "paper" if kind == "fresh web" else "amber",
                x - width / 2,
                x + width / 2,
                y0,
                -200.5,
                zz - 0.065,
                zz + 0.065,
            )
            v = Vector((0, 8.5, zend - zz))
            strip = box("descending web", -width / 2, width / 2, -0.065, 0.065, 0, v.length)
            strip.data.transform(
                Matrix.Translation((x, -200.5, zz))
                @ Vector((0, 0, 1)).rotation_difference(v).to_matrix().to_4x4()
            )
            prepare(
                strip,
                name + " return guide " + kind,
                name,
                "paper" if kind == "fresh web" else "amber",
            )
            cub(
                name + " " + kind,
                name,
                "paper" if kind == "fresh web" else "amber",
                x - width / 2,
                x + width / 2,
                -192,
                PARK - 1.0,
                zend - 0.065,
                zend + 0.065,
            )
        cyl(
            name + " transport capstan",
            name,
            "rail",
            (x - 3.25, -206, 159.85),
            (1, 0, 0),
            1.22,
            6.5,
        )
        cyl(
            name + " capstan motor envelope",
            name,
            "graphite",
            (x - 5.7, -206, 162.8),
            (1, 0, 0),
            2.6,
            4.4,
        )
        if name == "glass":
            cub(
                "glass stepped carrier",
                name,
                "teal",
                x - 1.8,
                x + 1.8,
                PARK - 2.0,
                PARK + 1.0,
                154.97,
                mid + 0.2,
            )
            cub(
                "glass fresh down-facing lens paper",
                name,
                "paper",
                x - 3,
                x + 3,
                PARK - 1.8,
                PARK + 1.8,
                154.75,
                155.03,
            )
        else:
            cub(
                "lens compliant upper shoe",
                name,
                "teal",
                x - 1.5,
                x + 1.5,
                PARK - 1.4,
                PARK + 1.4,
                mid,
                156.35,
            )
            cyl(
                "lens fresh up-facing paper",
                name,
                "paper",
                (x, PARK, 156.34),
                (0, 0, 1),
                1.60,
                0.26,
            )


def readers():
    # Upper oblique glass viewer and lower underface viewer at the edge of the mechanical stage.
    for name, p, target in (
        ("glass meniscus and residue camera", (48, -114, 169), (0, BEAM, 153.45)),
        ("front-lens reflection camera", (53, -112, 150.4), (0, BEAM, 157.64)),
    ):
        v = (Vector(target) - Vector(p)).normalized()
        cyl(name, "fixed", "graphite", Vector(p) - 10 * v, v, 4.5, 10)
        cyl(name + " objective", "fixed", "glass", Vector(p) - 0.6 * v, v, 3.2, 0.6)
        cub(
            name + " transverse mount",
            "fixed",
            "ivory",
            p[0] - 1.5,
            65.5,
            p[1] - 5,
            p[1] - 1.5,
            p[2] - 4,
            p[2] - 1,
        )
        cub(
            name + " longitudinal mount",
            "fixed",
            "ivory",
            62.5,
            66.5,
            -225,
            p[1] - 1.5,
            p[2] - 4,
            p[2] - 1,
        )
    cub("inspection mast on detachable base", "fixed", "ivory", 61.0, 68.0, -227, -220, 7.0, 168.0)
    cub("mast foot extension", "fixed", "graphite", 36, 73, -231, -215, 2.0, 8.5)
    p = Vector((64, -151, 198))
    target = Vector((0, -38.05, 190))
    v = (target - p).normalized()
    cyl("objective token imager", "fixed", "graphite", p - 11 * v, v, 4.5, 11)
    cyl("objective token optical window", "fixed", "glass", p - 0.45 * v, v, 3.1, 0.45)
    cub("token imager upright", "fixed", "ivory", 62.6, 66.0, -154, -149, 164.9, 195.4)
    cub(
        "oil token backing on qualified barrel",
        "gauge",
        "paper",
        -2.25,
        2.25,
        -38.14,
        -37.85,
        187.75,
        192.25,
    )
    for j, row in enumerate(BITS):
        for i, bit in enumerate(row):
            if bit == "1":
                cub(
                    "oil barrel token",
                    "gauge",
                    "dark",
                    -0.6 * 3.5 + i * 0.6,
                    -0.6 * 2.5 + i * 0.6,
                    -38.17,
                    -38.14,
                    192.1 - (j + 1) * 0.6,
                    192.1 - j * 0.6,
                )
    # Separate removable ocular pupil-viewer for the qualified ocular splitter position.
    q = bpy.data.objects["Coated eye lens"]
    v = Vector((0, -32, 27)).normalized()
    p = q.matrix_world.translation
    sleeve = cyl("clip-on pupil relay sleeve", "ocular", "ivory", p - 6 * v, v, 16.3, 26)
    bore = cyl("clear reversible bore", "ocular", "dark", p - 7 * v, v, 14.34, 28)
    cut(sleeve, bore)
    cyl("ocular pupil-plane CMOS housing", "ocular", "graphite", p + 20 * v, v, 15.8, 16)
    cyl("focal plane witness cap", "ocular", "teal", p + 36 * v, v, 13.0, 2.2)
    export_sleeve(sleeve, v)


def export_sleeve(sleeve, axis):
    gauge = clone(sleeve)
    gauge.data.transform(axis.rotation_difference(Vector((0, 0, 1))).to_matrix().to_4x4())
    stl(gauge, OUT / "ocular-relay-sleeve-gauge.stl", "flat")
    bpy.data.objects.remove(gauge, do_unlink=True)


def main():
    global sc, col
    OUT.mkdir(exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(SRC))
    sc = bpy.context.scene
    freeze_stand()
    col = bpy.data.collections.new("Detachable immersion service")
    sc.collection.children.link(col)
    for name, color in colors.items():
        m = bpy.data.materials.new("Immersion " + name)
        m.diffuse_color = (*color, 1)
        materials[name] = m
    temp = bpy.data.scenes.new("Detached accessory machining")
    sc.collection.children.unlink(col)
    temp.collection.children.link(col)
    bpy.context.window.scene = temp
    stage_hardware()
    cartridges()
    readers()
    # A reach gauge represents a separately qualified objective front, expressly not a Gemko objective.
    prepare(
        cone("reach", 0, BEAM, 4.0, 4.22, HEIGHT + 0.24, 167.55),
        "conditional objective front envelope",
        "gauge",
        "ivory",
    )
    cyl("conditional front face", "gauge", "glass", (0, BEAM, HEIGHT), (0, 0, 1), 2.75, 0.25)
    temp.collection.children.unlink(col)
    sc.collection.children.link(col)
    bpy.context.window.scene = sc
    bpy.data.scenes.remove(temp)
    sc["baseline_sha256"] = hashlib.sha256(SRC.read_bytes()).hexdigest()
    sc["qualification"] = (
        "R4 100x cannot couple. Conditional gauge here represents the fitted front position required for the simulated cycle."
    )
    sc["service_stage_offset_mm"] = -4.0
    sc["qualification_front_z_mm"] = HEIGHT
    sc["beam_xy_mm"] = [0.0, BEAM]
    sc["first_review_is_parked"] = True
    rig(sc, col)
    cam = bpy.data.cameras.new("Wet service layout")
    eye = bpy.data.objects.new("Camera | immersion service layout", cam)
    sc.collection.objects.link(eye)
    view = Vector((460, -900, 470))
    eye.location = Vector((12, -74, 139)) + view
    eye.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
    cam.type = "ORTHO"
    cam.ortho_scale = 848
    cam.clip_end = 2200
    sc.camera = eye
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Immersion-service.blend"), compress=True)


if __name__ == "__main__":
    main()
