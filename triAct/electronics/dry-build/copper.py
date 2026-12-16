"""Compare native straight routed segments with material Gerber strokes on every enabled copper layer."""

from decimal import Decimal
from pathlib import Path
import re
import zipfile

NUMBER = r"([-+.0-9]+)"
SEGMENT = re.compile(
    r"\(segment\s+\(start "
    + NUMBER
    + " "
    + NUMBER
    + r"\)\s+\(end "
    + NUMBER
    + " "
    + NUMBER
    + r"\)\s+\(width [^)]*\)\s+(?:\(locked yes\)\s+)?\(layer \"([^\"]+)\"\)"
)
COORD = re.compile(r"^(?:X(-?\d+))?(?:Y(-?\d+))?D0([123])\*$")


def audit(layout, archive):
    text = Path(layout).read_text()
    enabled = set(
        re.findall(
            r'\(\d+ "(F\.Cu|B\.Cu|In\d+\.Cu)" (?:signal|power|mixed|jumper)', text
        )
    )
    order = [
        "F.Cu",
        *sorted((v for v in enabled if v.startswith("In")), key=lambda v: int(v[2:-3])),
        "B.Cu",
    ]
    if set(order) != enabled:
        raise ValueError("Unexpected copper stack")
    native = {name: set() for name in order}
    count = 0
    for ax, ay, bx, by, layer in SEGMENT.findall(text):
        a, b = [
            (round(Decimal(x) * 1000000), -round(Decimal(y) * 1000000))
            for x, y in ((ax, ay), (bx, by))
        ]
        native[layer].add(tuple(sorted((a, b))))
        count += 1
    if count != text.count("(segment"):
        raise ValueError("Unrecognized native track encoding")
    proof = {}
    with zipfile.ZipFile(archive) as z:
        for i, layer in enumerate(order, 1):
            side = "Top" if layer == "F.Cu" else "Bot" if layer == "B.Cu" else "Inr"
            ext = (
                "gtl" if side == "Top" else "gbl" if side == "Bot" else "g" + str(i - 1)
            )
            fname = layout.stem + "-" + layer.replace(".", "_") + "." + ext
            if fname not in z.namelist():
                raise ValueError(f"Missing enabled layer {layer}: {fname}")
            data = z.read(fname).decode()
            if (
                f"%TF.FileFunction,Copper,L{i},{side}*%" not in data
                or "%MOMM*%" not in data
            ):
                raise ValueError(
                    "Wrong Gerber polarity/stack identity or units: " + layer
                )
            fmt = re.search(r"%FSLAX\d(\d)Y\d\1\*%", data)
            if not fmt:
                raise ValueError("Unknown plot coordinate format: " + layer)
            units = 10 ** (6 - int(fmt[1]))
            here = (0, 0)
            strokes = set()
            flashes = 0
            region = False
            for line in data.splitlines():
                if line == "G36*":
                    region = True
                elif line == "G37*":
                    region = False
                elif m := COORD.fullmatch(line):
                    end = (
                        units * int(m[1]) if m[1] else here[0],
                        units * int(m[2]) if m[2] else here[1],
                    )
                    if m[3] == "1" and not region and end != here:
                        strokes.add(tuple(sorted((here, end))))
                    flashes += m[3] == "3"
                    here = end
            if not strokes and not flashes:
                raise ValueError("Header-only or empty copper image: " + layer)
            missing = native[layer] - strokes
            if missing:
                raise ValueError(
                    f"{layer}: {len(missing)} native routed track strokes missing, e.g. {next(iter(missing))}"
                )
            proof[layer] = dict(
                gerber=fname,
                native_straight_segments=len(native[layer]),
                matched_segments=len(native[layer]),
                plotted_flashes=flashes,
            )
    return proof
