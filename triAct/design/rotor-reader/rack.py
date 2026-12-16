"""Nine individually assigned, permanently landed GH6 bridge connections."""

from pathlib import Path
import numpy as np, bpy

P = Path(__file__).resolve().parent
IDS = (3, 1, 6, 7, 5, 8, 2, 4, 0)


def install_rack(stage, mat, add, box, tube):
    paths = np.load(P / "cad/branches.npz")
    grp = bpy.data.collections.new("Rotor references | independent nine-way rack")
    stage.collection.children.link(grp)
    cols = [grp]

    def makebox(n, lo, hi, m):
        return box("Rotor rack | " + n, lo, hi, mat[m], cols)

    makebox("bottom deck", [345, 125, 13.8], [444, 256, 16.8], "polymer")
    for x in (352.0, 440.0):
        for y in (129.0, 252.0):
            makebox(
                "retained isolation foot",
                [x - 3.5, y - 3.5, 0],
                [x + 3.5, y + 3.5, 13.8],
                "elastomer",
            )
    # Open, slotted guides locate the lower PCB edge while preserving cable
    # service and top edge removal of each 60 x 26 card individually.
    for x in (381, 435):
        makebox(
            "card edge support", [x - 1.9, 126, 16.8], [x + 1.9, 255, 19.0], "bronze"
        )
        for s in range(9):
            y = 135 + 14 * s - 2
            makebox(
                "formed card lip lower",
                [x - 1.9, y - 2.85, 19.0],
                [x + 1.9, y - 1.66, 21.3],
                "polymer",
            )
            makebox(
                "formed card lip upper",
                [x - 1.9, y + 0.06, 19.0],
                [x + 1.9, y + 1.25, 21.3],
                "polymer",
            )
    supports = np.load(P / "cad/guides.npz")
    for part in ("RR07", "RR08"):
        add(
            "Rotor rack | permanent cord support " + part,
            supports[part + "v"],
            supports[part + "f"],
            mat["polymer"],
            cols,
        )
    pal = [mat[k] for k in ("copper", "chip", "pcb", "polymer", "magnet", "opposite")]
    for ch, s in enumerate(IDS, 1):
        tag = f"AX{ch:02d}"
        y = 135 + 14 * s
        end = paths[tag][-1]
        p = paths[tag][::4]
        if not np.allclose(p[-1], end):
            p = np.vstack([p, end])
        ob = add(
            "Rotor field | " + tag + " six-core sensor cable",
            *tube(p, 1.50),
            mat["jacket"],
            cols,
        )
        ob["rotor_field_channel"] = tag

        # Card local X along -world X, local Y along +world Z, local Z along +world Y.
        def local(n, lo, hi, m):
            x, y0, z = lo
            u, v, w = hi
            return makebox(
                tag + " " + n,
                [438.5 - u, y - 2 + z, 19 + y0],
                [438.5 - x, y - 2 + w, 19 + v],
                m,
            )

        local("60 mm bus bridge PCB", [0, 0, -1.60], [60, 26, 0], "pcb")
        local("Pico module PCB", [0, 2.5, 2.54], [51, 23.50, 3.54], "pcb")
        local("RP2040 and clamp", [20, 10.4, 3.54], [27, 17.4, 4.6], "chip")
        for yy in (3.5, 21.02):
            local("Pico header", [2, yy, 0.0], [49, yy + 1.4, 2.54], "chip")
        local("Micro-B host socket", [0.0, 9.05, 3.54], [5.65, 16.95, 6.34], "silver")
        for k in range(4):
            local(
                "I2C pull-up",
                [51.8 + k * 0.97, 7.0, 0],
                [52.35 + k * 0.97, 8.1, 0.58],
                "chip",
            )
        local(
            "mated GH sensor header", [55.4, 7.625, 0], [59.45, 18.375, 4.05], "polymer"
        )
        makebox(
            tag + " six-position cord housing",
            [375.40, y - 2.04, 27.3],
            [379.05, y + 2.04, 36.7],
            "chip",
        )
        for j in range(6):
            b = j - 2.5
            z = 32 + 1.25 * b

            # Each stocked GH pigtail uses the JST insulation range. Stagger
            # the stationary splices downstream of the shared jacket exit.
            def location(x):
                stage = np.clip((x - 345) / 9.0, 0.0, 1.0)
                stage = stage * stage * (3.0 - 2.0 * stage)
                end_blend = np.clip((x - 367) / 8.0, 0.0, 1.0)
                end_blend = end_blend * end_blend * (3.0 - 2.0 * end_blend)
                fan = (j - 2.5) * 1.80
                return [
                    x,
                    y + (-0.34 if j % 2 == 0 else 0.34) * (1.0 - stage),
                    32
                    + (1.0 - stage) * (0.34 * b)
                    + stage * ((1.0 - end_blend) * fan + end_blend * (1.25 * b)),
                ]

            mid = 354.0 + j * 2.05
            forms = [
                ("wire " + str(j + 1), 345.0, mid, 0.325, pal[j]),
                ("GH factory tail " + str(j + 1), mid, 378.65, 0.44, pal[j]),
                (
                    "insulated staggered splice " + str(j + 1),
                    mid - 1.95,
                    mid + 1.95,
                    0.72,
                    mat["elastomer"],
                ),
            ]
            for name, xa, xb, rad, color in forms:
                pts = np.array(
                    [
                        location(x)
                        for x in np.linspace(xa, xb, int(np.ceil((xb - xa) / 0.18)) + 1)
                    ]
                )
                add(
                    "Rotor rack | " + tag + " " + name, *tube(pts, rad, 12), color, cols
                )
            makebox(
                tag + " contact " + str(j + 1),
                [378.6, y - 0.20, z - 0.18],
                [380.5, y + 0.20, z + 0.18],
                "silver",
            )
