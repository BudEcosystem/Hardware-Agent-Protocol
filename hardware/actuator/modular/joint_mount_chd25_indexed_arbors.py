"""Clock the four input shafts for bidirectional dial travel and inspect both ends of axial float."""

import csv
from hashlib import sha256
import json
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd25_guided_fit import DEST, GUIDE

OUT = DEST / "four-knob-mission"
INDEX_DEG = 25.0


def drawing(rows):
    from matplotlib import pyplot as plt

    fig, (plan, face) = plt.subplots(1, 2, figsize=(11.7, 6.2))
    fig.suptitle("Six-axis microscope station registration", fontsize=19)
    for name, x, y, z, ax, ay, az, clock, zero in rows:
        plan.plot([0, x + 45 * ax], [0, y + 45 * ay], color="#c2cccf", lw=1)
        plan.plot(x, y, "o", color="#206477", ms=7)
        plan.text(x + 9, y, name.replace("_", " "), va="center", fontsize=10)
    plan.plot(0, 0, "+", color="black", ms=10)
    plan.set(
        xlim=(-12, 400),
        ylim=(-200, 200),
        aspect="equal",
        xlabel="Arm base X (mm)",
        ylabel="Arm base Y (mm)",
        title="Shaft centers  ·  View from above",
    )
    plan.grid(alpha=0.2)
    angle = np.linspace(0, 2 * np.pi, 721)
    profile = 2.5 * np.stack((np.cos(angle), np.sin(angle)))
    profile[0] = np.clip(profile[0], -2, 2)
    rad = np.radians(INDEX_DEG)
    rotate = np.array([[np.cos(rad), -np.sin(rad)], [np.sin(rad), np.cos(rad)]])
    revised = rotate @ profile
    face.plot(*profile, "--", color="#828d91", lw=1, label="Prior shaft index")
    face.plot(*revised, color="#206477", lw=2, label="25° installed index")
    face.plot([0, 3.2], [0, 0], "--", color="#828d91", lw=1)
    face.plot(*np.column_stack(([0, 0], rotate @ [3.2, 0])), color="#206477", lw=1)
    face.set(
        xlim=(-3.8, 3.8),
        ylim=(-3.8, 3.8),
        aspect="equal",
        xlabel="Station local Y (mm)",
        ylabel="Station local Z (mm)",
        title="Double-D shaft  ·  View toward −X",
    )
    face.legend(frameon=False, fontsize=9, loc="upper left")
    fig.text(
        0.08,
        0.085,
        "Four stations at radius 310 mm and height 800 mm. Positive clock follows the right-hand rule about station +X, directed out from the arm base.",
        fontsize=9.5,
    )
    fig.text(
        0.08,
        0.05,
        "Fix the downstream reference, clock the shaft before coupling, then read back dial and shaft. The socket shares the shaft index at initial insertion.",
        fontsize=9.5,
    )
    fig.subplots_adjust(bottom=0.19, top=0.86, wspace=0.28)
    fig.savefig(OUT / "shaft-index-drawing.pdf")
    plt.close(fig)


def build():
    OUT.mkdir(exist_ok=True)
    source = GUIDE / "guided-station.step"
    station = cq.Assembly.load(str(source))
    frames = json.loads((DEST / "guided-approach.json").read_bytes())[
        "world_from_station_cad_mm"
    ]
    rack = cq.Assembly(name="Four indexed microscope stations")
    report = {}
    rows = []
    for name, T in frames.items():
        T = np.array(T)
        base = location(T)
        parts = {}
        for shape, label, loc, color in station:
            leaf = label.rsplit("/", 1)[-1]
            solid = shape.moved(loc)
            parts[leaf] = solid
            if leaf == "socket":
                continue
            if leaf == "arbor":
                solid = solid.rotate((0, 0, 236), (1, 0, 236), INDEX_DEG)
            rack.add(solid.moved(base), name=name + "-" + leaf, color=color)
        shaft = parts["arbor"].rotate((0, 0, 236), (1, 0, 236), INDEX_DEG)
        # The overhead flip changes the roll origin by half a turn. Seat the actual
        # socket on that second symmetry of the double-D as in the arm model.
        socket = parts["socket"].rotate((0, 0, 236), (1, 0, 236), 180 + INDEX_DEG)
        offset_socket = parts["socket"].rotate((0, 0, 236), (1, 0, 236), 180)
        axis = T[:3, 0]
        origin = (T @ np.array([0, 0, 236, 1]))[:3]
        rows.append([name, *origin, *axis, INDEX_DEG, 0])
        witnessed = []
        for dx in (-0.15, 0.15):
            positioned = shaft.translate((dx, 0, 0)).moved(base)
            clearance = socket.moved(base).distance(positioned)
            wrong = offset_socket.moved(base).intersect(positioned).Volume()
            assert clearance > 0.29 and wrong > 0.01
            witnessed.append(
                dict(
                    end_float_mm=dx,
                    indexed_gap_mm=clearance,
                    unclocked_interference_mm3=wrong,
                )
            )
        fixed = [solid for k, solid in parts.items() if k not in ("arbor", "socket")]
        for solid in fixed:
            assert shaft.intersect(solid).Volume() < 1e-6
            assert socket.intersect(solid).Volume() < 1e-6
        report[name] = witnessed
    filename = OUT / "indexed-overhead-stations.step"
    rack.export(str(filename))
    assert sum(len(s.Solids()) for s, _, _, _ in cq.Assembly.load(str(filename))) == 52
    with (OUT / "shaft-registration.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "station",
                "world front X mm",
                "world front Y mm",
                "world front Z mm",
                "axis X",
                "axis Y",
                "axis Z",
                "shaft index from station CAD deg",
                "downstream reference deg",
            ]
        )
        writer.writerows(rows)
    drawing(rows)
    (OUT / "shaft-fit.json").write_text(
        json.dumps(
            dict(
                index_deg=INDEX_DEG,
                solids=52,
                station_step_sha256=sha256(source.read_bytes()).hexdigest(),
                assembly_sha256=sha256(filename.read_bytes()).hexdigest(),
                stations=report,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    build()
