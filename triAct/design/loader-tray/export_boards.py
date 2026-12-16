"""Read actual KiCad mounting holes, footprint courtyards and connector centres in mm."""

import hashlib
import json
from pathlib import Path

import pcbnew as k

HERE = Path(__file__).resolve().parent
TRIACT = HERE.parents[1]


def extract(source):
    pcb = k.LoadBoard(str(source))
    poly = k.SHAPE_POLY_SET()
    assert pcb.GetBoardPolygonOutlines(poly)
    pts = poly.COutline(0).CPoints()
    left = min(v.x for v in pts)
    top = min(v.y for v in pts)

    def xy(point):
        return [round((point.x - left) / 1e6, 5), round((point.y - top) / 1e6, 5)]

    parts = {}
    for f in pcb.GetFootprints():
        ref = f.GetReference()
        back = f.GetLayer() == k.B_Cu
        bb = f.GetCourtyard(k.B_CrtYd if back else k.F_CrtYd).BBox()
        parts[ref] = {
            "value": f.GetValue(),
            "footprint": str(f.GetFPID().GetLibItemName()),
            "back": back,
            "datum": xy(f.GetPosition()),
            "bounds": [
                xy(k.VECTOR2I(bb.GetLeft(), bb.GetTop())),
                xy(k.VECTOR2I(bb.GetRight(), bb.GetBottom())),
            ],
            "pads": [
                [p.GetNumber(), *xy(p.GetPosition()), p.GetDrillSize().x / 1e6]
                for p in f.Pads()
            ]
            if ref[0] in "JH"
            else [],
        }
    return dict(
        file=str(source.relative_to(TRIACT)),
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        outline=[xy(v) for v in pts],
        parts=parts,
    )


if __name__ == "__main__":
    paths = {
        "carrier": TRIACT / "loader/electronics/loader-carrier.kicad_pcb",
        "aux": TRIACT / "electronics/axis-power/axis-power.kicad_pcb",
    }
    (HERE / "boards.json").write_text(
        json.dumps(
            {n: extract(p) for n, p in paths.items()},
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    )
