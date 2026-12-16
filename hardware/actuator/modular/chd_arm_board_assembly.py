"""Make assembly sheets from the actual Gerber outlines and IPC-D-356 pad coordinates."""

import csv
from hashlib import sha256
import json
import re
from zipfile import ZipFile

from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

NOTES = {
    "reader-panel": (
        "Solder eight keyed through-hole headers. Each dial has its own six-pin path.",
        "Odd J numbers take the small PH head plug. Even J numbers take the XH bridge plug.",
    ),
    "rotor-head": (
        "Fit the two ICs and three 0402 capacitors. Match both IC package marks to pad 1.",
        "Hand-solder six insulated leads at J1. Check the loom end-to-end before applying power.",
    ),
    "rotor-bridge": (
        "Place J1 and R1–R4 by SMT. Hand-fit two 1 × 20 headers and the SC0915 Pico.",
        "Check the module pin-1 orientation and USB access. Flash the supplied UF2 on each bridge.",
    ),
}


def assemble_sheets(dest, order, netlists):
    verified_orders = []
    with PdfPages(dest / "pcb-assembly.pdf") as pdf:
        for row in order:
            name = row["design"]
            qty = int(row["quantity per four-knob microscope"])
            thickness = row["finished thickness mm"]
            layers = int(row["copper layers"])
            filename = row["fabricator ZIP"]
            with ZipFile(dest / filename) as z:
                job = json.loads(z.read(name + "-job.gbrjob"))
                g = job["GeneralSpecs"]
                assert (g["BoardThickness"], g["LayerNumber"]) == (
                    float(thickness),
                    layers,
                )
                assert g["ProjectId"]["Name"] == name
                assert all(z.getinfo(r["Path"]).file_size > 0 for r in job["FilesAttributes"])
                stack = job["MaterialStackup"]
                assert [r["Thickness"] for r in stack if r["Type"] == "Copper"] == [
                    float(row["nominal copper each side µm"]) / 1000
                ] * layers
                assert [r["Material"] for r in stack if r["Type"] == "Dielectric"] == [
                    row["base material"].replace("-", "")
                ]
                if row["surface finish"] == "ENIG":
                    assert g["Finish"] == "ENIG", g["Finish"]
                outline = z.read(name + "-Edge_Cuts.gm1").decode()
                assert "%FSLAX46Y46*%" in outline and "%MOMM*%" in outline
                points = [
                    (int(x) / 1e6, int(y) / 1e6)
                    for x, y in re.findall(r"^X(-?\d+)Y(-?\d+)D0[12]\*", outline, re.M)
                ]
                xs, ys = zip(*points)
                x0, y0 = min(xs), min(ys)
                w, h = max(xs) - x0, max(ys) - y0
                assert set(points) == {
                    (x, y) for x in (x0, max(xs)) for y in (y0, max(ys))
                }
            verified_orders.append([
                name, qty, round(w, 6), round(h, 6), thickness, layers,
                row["nominal copper each side µm"], row["surface finish"],
                sha256((dest / filename).read_bytes()).hexdigest(),
            ])
            board = dest / name
            ipc = (board / (name + ".d356")).read_text().splitlines()
            assert "P  UNITS CUST 0" in ipc  # 0.0001 inch
            pads = {}
            for line in ipc:
                if line[:3] not in ("317", "327") or line[26:27] != "-":
                    continue
                ref, pin = line[20:26].strip(), line[27:31].strip()
                xy = re.search(r"X([+-]\d+)Y([+-]\d+)", line[38:]).groups()
                net = line[3:17].strip().lstrip("/")
                pads.setdefault((ref, pin), []).append(
                    (int(xy[0]) * 0.00254 - x0, int(xy[1]) * 0.00254 - y0, net)
                )
            nets = netlists[name]
            active = {k: v for k, v in nets.items() if not v.startswith("unconnected-")}
            for key, net in active.items():
                assert all(x[2] == net for x in pads[key]), (name, key, net, pads[key])
            for key, entries in pads.items():
                for _, _, net in entries:
                    if net in active.values():
                        assert active.get(key) == net, (name, key, net)
            with (board / "bom.csv").open() as f:
                bom = {r.get("Ref") or r["Reference"]: r for r in csv.DictReader(f)}
            fig = plt.figure(figsize=(11.69, 8.27))
            fig.text(
                0.07,
                0.92,
                name.replace("-", " ").title(),
                size=25,
                weight="bold",
                color="#1a3842",
            )
            fig.text(
                0.07,
                0.87,
                f"{qty} per four-dial microscope     |     {w:g} × {h:g} × {thickness} mm     |     {layers} copper layers",
            )
            ax = fig.add_axes([0.06, 0.23, 0.47, 0.54], aspect="equal")
            ax.plot([0, w, w, 0, 0], [0, 0, h, h, 0], color="#276471", lw=1.5)
            for (ref, pin), entries in pads.items():
                for x, y, _ in entries:
                    ax.scatter(
                        x,
                        y,
                        marker="s" if pin == "1" else "o",
                        s=20 if pin == "1" else 9,
                        color="#c75415" if pin == "1" else "#66818a",
                    )
            for ref in sorted(bom):
                x, y, _ = pads[ref, "1"][0]
                # Offset the tiny head's adjacent IC and capacitor labels separately.
                offset = (4, 4)
                if name == "rotor-head" and ref.startswith("C"):
                    offset = (-14, 3)
                if name == "rotor-bridge" and ref.startswith("R"):
                    offset = (-12, 3)
                ax.annotate(
                    ref,
                    (x, y),
                    xytext=offset,
                    textcoords="offset points",
                    size=7,
                    color="#512e1b",
                )
            ax.set(xlabel="mm from left edge", ylabel="mm from bottom edge")
            ax.set_title(
                "Component side  /  orange squares mark pad 1", size=11, pad=14
            )
            ax.spines[["top", "right"]].set_visible(False)
            fig.text(
                0.57, 0.74, "Placement and pad 1 coordinates", size=15, weight="bold"
            )
            fig.text(
                0.57,
                0.70,
                "Ref.          Part or operation                          X, Y (mm)",
                size=10,
            )
            for i, (ref, row) in enumerate(sorted(bom.items())):
                x, y, _ = pads[ref, "1"][0]
                yrow = 0.65 - 0.044 * i
                fig.text(0.57, yrow, ref, size=10)
                part = row["MPN"]
                fig.text(
                    0.63,
                    yrow,
                    part if part != "Board lands" else "Six hand-soldered leads",
                    size=9,
                )
                fig.text(0.84, yrow, f"{x:.2f}, {y:.2f}", size=9)
            fig.text(
                0.57,
                0.255,
                f"{len(active)} signal and supply pads checked against the schematic.",
                size=9,
            )
            for i, note in enumerate(NOTES[name]):
                fig.text(0.07, 0.14 - 0.038 * i, note, size=11)
            fig.text(
                0.07,
                0.045,
                "Dimensions use the Gerber outline centerline. Placement-machine files retain KiCad’s original datum.",
                size=9,
            )
            pdf.savefig(fig)
            plt.close(fig)
    return verified_orders
