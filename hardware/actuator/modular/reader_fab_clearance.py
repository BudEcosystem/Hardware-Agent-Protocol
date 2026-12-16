"""Check drill-to-mask and drill-to-paste distances in the released KiCad 9 manufacturing plots."""

import argparse
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from zipfile import ZipFile


@dataclass(frozen=True)
class Aperture:
    half_x: float
    half_y: float
    radius: float

    def distance(self, dx, dy):
        """Signed distance to an axis-aligned rounded rectangle, in mm."""
        x = abs(dx) - self.half_x + self.radius
        y = abs(dy) - self.half_y + self.radius
        return math.hypot(max(x, 0), max(y, 0)) + min(max(x, y), 0) - self.radius


def aperture(kind, values):
    if kind == "C" and len(values) == 1:
        radius = values[0] / 2
        return Aperture(radius, radius, radius)
    if kind in {"R", "O"} and len(values) == 2:
        x, y = (v / 2 for v in values)
        return Aperture(x, y, min(x, y) if kind == "O" else 0)
    if kind == "RoundRect" and len(values) == 10 and values[-1] == 0:
        radius = values[0]
        corners = set(zip(values[1:9:2], values[2:9:2]))
        x, y = max(abs(a) for a, b in corners), max(abs(b) for a, b in corners)
        if corners == {(a, b) for a in (-x, x) for b in (-y, y)}:
            return Aperture(x + radius, y + radius, radius)
    raise ValueError(f"Unsupported aperture {kind} {values}")


def layers(raw, copper=False):
    header, body = raw.split("G04 APERTURE END LIST*\n")
    required = ("%MOMM*%", "%FSLAX46Y46*%", "%LPD*%")
    if not all(x in header for x in required):
        raise ValueError("Expected KiCad absolute metric plots")
    shapes = {
        n: aperture(kind, list(map(float, dims.split("X"))))
        for n, kind, dims in re.findall(r"^%ADD(\d+)(\w+),([^*]+)\*%$", header, re.M)
    }
    result = {}
    tool = pin = None
    for line in body.splitlines():
        if m := re.fullmatch(r"D(\d+)\*", line):
            tool = shapes[m[1]]
        elif line.startswith("%TO.P,"):
            pin = ".".join(line[6:-2].split(",")[:2])
        elif line == "%TD*%":
            pin = None
        elif m := re.fullmatch(r"X(-?\d+)Y(-?\d+)D03\*", line):
            xy = tuple(int(n) / 1e6 for n in m.groups())
            if xy in result or tool is None:
                raise ValueError(f"Ambiguous flash at {xy}")
            result[xy] = (tool, pin)
        elif line.startswith(("%TO.", "G04 ")) or line == "M02*":
            continue
        elif copper and re.fullmatch(r"X-?\d+Y-?\d+D0[12]\*", line):
            continue
        else:
            raise ValueError(f"Unsupported plot instruction {line}")
    return result


def drills(raw):
    if "METRIC\n" not in raw or "G90\n" not in raw:
        raise ValueError("Expected metric absolute Excellon")
    header, body = raw.split("\n%\n")
    tools = {}
    for kind, tool, diameter in re.findall(
        r"; #@! TA.AperFunction,Plated,PTH,(ViaDrill|ComponentDrill)\nT(\d+)C([.\d]+)", header
    ):
        tools[tool] = (kind, float(diameter))
    result = []
    current = None
    for line in body.splitlines():
        if m := re.fullmatch(r"T(\d+)", line):
            current = tools[m[1]]
        elif m := re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", line):
            if current is None:
                raise ValueError("Missing drill tool")
            result.append((*current, *map(float, m.groups())))
        elif line not in {"G90", "G05", "M30"}:
            raise ValueError(f"Unsupported drill instruction {line}")
    return result


def inspect(path):
    name = path.name.removesuffix("-fabrication.zip")
    with ZipFile(path) as z:
        def read(ext):
            member, = [n for n in z.namelist() if n.endswith("." + ext)]
            return z.read(member).decode()

        holes = drills(read("drl"))
        copper = layers(read("gtl"), copper=True)
        plots = {ext: layers(read(ext)) for ext in ("gts", "gbs", "gtp", "gbp")}
    component = [(x, y) for kind, _, x, y in holes if kind == "ComponentDrill"]
    vias = [(x, y, d) for kind, d, x, y in holes if kind == "ViaDrill"]
    if not copper or not holes:
        raise ValueError(f"Missing geometry for {name}")
    # Excellon is rounded to 1 µm. Gerber uses 1 nm.
    for x, y in component:
        hits = [xy for xy, (_, pin) in copper.items() if pin and math.dist(xy, (x, y)) < 0.001]
        if len(hits) != 1 or hits[0] not in plots["gbs"]:
            raise ValueError(f"Unmatched through-hole at {x}, {y}")
    via_flashes = [xy for xy, (_, pin) in copper.items() if pin is None]
    if len(vias) != len(via_flashes) or any(
        sum(math.dist((x, y), xy) < 0.001 for xy in via_flashes) != 1 for x, y, _ in vias
    ):
        raise ValueError("Excellon vias and front copper via flashes differ")
    front = {xy: shape for xy, (shape, pin) in copper.items() if pin}
    holes_xy = {xy for xy in front if any(math.dist(xy, hole) < 0.001 for hole in component)}
    paste = {
        xy: shape for xy, shape in front.items() if xy not in holes_xy
        and not (name == "rotor-head" and copper[xy][1].startswith("J1."))
    }
    expected = {"gts": front, "gbs": {xy: front[xy] for xy in holes_xy}, "gtp": paste, "gbp": {}}
    for ext, flashes in plots.items():
        if {xy: shape for xy, (shape, _) in flashes.items()} != expected[ext]:
            raise ValueError(f"{name} {ext} openings differ from expected copper lands")
    rows = []
    for x, y, d in vias:
        for ext, flashes in plots.items():
            if not flashes:
                continue
            gap, pad = min(
                (shape.distance(x - px, y - py) - d / 2, copper[px, py][1])
                for (px, py), (shape, _) in flashes.items()
            )
            rows.append(dict(board=name, via_x_mm=x, via_y_mm=y, drill_mm=d, layer=ext,
                             nearest_pad=pad, edge_gap_mm=round(gap, 6)))
    return dict(board=name, sha256=sha256(path.read_bytes()).hexdigest(),
                vias=len(vias), component_holes=len(component),
                opening_counts={k: len(v) for k, v in plots.items()}), rows


def check(root, dest):
    summaries, rows = [], []
    for name in ("reader-panel", "rotor-head", "rotor-bridge"):
        summary, measured = inspect(root / name / f"{name}-fabrication.zip")
        summaries.append(summary)
        rows.extend(measured)
    dest.mkdir(exist_ok=True, parents=True)
    with (dest / "via-clearance.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (dest / "board-plots.json").write_text(json.dumps(summaries, indent=2) + "\n")
    failures = [r for r in rows if r["edge_gap_mm"] < 0.100]
    if failures:
        raise ValueError(f"Nominal 0.100 mm drill-edge to opening target missed: {failures}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("electrical", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check(args.electrical, args.output)
