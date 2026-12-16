"""Reopen the stationed STEP solids for the loaded approach and inspect solid interference."""

import json
from pathlib import Path
import cadquery as cq
import numpy as np
from cad import location

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "generated/post-mount/positioning/station-guide"


def run():
    mech = ROOT / "workcell/direct_access/mechanical"
    pickup = cq.importers.importStep(str(mech / "pickup.step")).val()
    arbor = cq.importers.importStep(str(mech / "arbor.step")).val()
    yoke, liner = [
        cq.importers.importStep(str(OUT / f"{name}.step")).val()
        for name in ("yoke", "liner")
    ]
    rows = []
    for p in json.loads((OUT / "approach.json").read_bytes()):
        tool = pickup.moved(location(np.array(p["tool_to_station"])))
        shift = tuple(p["support_offset_cad_mm"])
        bush = liner.translate(shift)
        row = dict(
            withdrawal_mm=p["withdrawal_mm"],
            guide_overlap_mm3=tool.intersect(bush).Volume(),
            yoke_gap_mm=tool.distance(yoke.translate(shift)),
        )
        checks = []
        for offset in (-0.15, 0.15):
            shifted = arbor.translate((offset, 0, 0))
            checks.append(
                dict(
                    end_float_mm=offset,
                    arbor_gap_mm=tool.distance(shifted),
                    arbor_overlap_mm3=tool.intersect(shifted).Volume(),
                )
            )
        row["end_float"] = checks
        rows.append(row)
    # Keep the measured guide contact volumes. The bevel and edge treatment affect contact area.
    (OUT / "loaded-step.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(
        "guide volume",
        max(r["guide_overlap_mm3"] for r in rows),
        "yoke gap",
        min(r["yoke_gap_mm"] for r in rows),
        "arbor gap",
        min(d["arbor_gap_mm"] for r in rows for d in r["end_float"]),
    )


if __name__ == "__main__":
    run()
