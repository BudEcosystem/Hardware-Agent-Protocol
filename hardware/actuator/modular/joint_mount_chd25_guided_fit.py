"""Check six-axis load witnesses against the actual socket, arbor, liner and yoke STEP."""

import json
from hashlib import sha256
from itertools import combinations
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import location

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "generated/post-mount/chd-25/pickup"
GUIDE = ROOT / "generated/post-mount/positioning/station-guide"
TOOL = ROOT / "workcell/direct_access/mechanical"


def phase_to_first_contact(tool, arbor, sign):
    # An angular scan brackets the first contact. The subsequent bisection
    # resolves the gap to within 0.01 degree for the oriented double-D pair.
    def gap(degrees):
        shaft = arbor.rotate((0, 0, 236), (1, 0, 236), sign * degrees)
        return tool.distance(shaft)

    if gap(0) < 1e-6:
        return [0, 0]
    low = 0
    for high in range(3, 91, 3):
        if gap(high) < 1e-6:
            break
        low = high
    else:
        raise ValueError("no double-D drive contact through 90 degrees")
    while high - low > 0.01:
        middle = (low + high) / 2
        if gap(middle) < 1e-6:
            high = middle
        else:
            low = middle
    return [low, high]


def measure():
    paths = {
        "arbor": TOOL / "arbor.step",
        "socket": TOOL / "pickup.step",
        "yoke": GUIDE / "yoke.step",
        "liner": GUIDE / "liner.step",
    }
    solids = {
        name: cq.importers.importStep(str(path)).val() for name, path in paths.items()
    }
    source = DEST / "guided-approach.json"
    evidence = json.loads(source.read_bytes())
    station_source = GUIDE / "guided-station.step"
    station = cq.Assembly.load(str(station_source))
    rack = cq.Assembly(name="CHD25-overhead-guide-layout")
    compounds = {}
    for name, T in evidence["world_from_station_cad_mm"].items():
        transform = location(np.array(T))
        placed = []
        for shape, part, loc, color in station:
            leaf = part.rsplit("/", 1)[-1]
            if leaf == "socket":
                continue
            solid = shape.moved(loc).moved(transform)
            rack.add(solid, name=name + "-" + leaf, color=color)
            placed.append(solid)
        assert len(placed) == 13
        compounds[name] = cq.Compound.makeCompound(placed)
    distances = {
        a + "/" + b: compounds[a].distance(compounds[b])
        for a, b in combinations(compounds, 2)
    }
    assert min(distances.values()) > 0
    rack_path = DEST / "overhead-guide-layout.step"
    rack.export(str(rack_path))
    reloaded = cq.Assembly.load(str(rack_path))
    assert sum(len(s.Solids()) for s, _, _, _ in reloaded) == 52
    results = []
    for case in evidence["witnesses"]:
        for pose in case["poses"]:
            tool = solids["socket"].moved(location(np.array(pose["tool_to_station"])))
            yoke = solids["yoke"].translate(tuple(pose["support_offset_mm"]))
            liner = solids["liner"].translate(tuple(pose["support_offset_mm"]))
            row = {k: case[k] for k in ("station", "case", "force_station_n", "slide")}
            row.update(
                withdrawal_mm=pose["withdrawal_mm"],
                yoke_gap_mm=tool.distance(yoke),
                liner_overlap_mm3=tool.intersect(liner).Volume(),
                end_float=[],
            )
            for shift in [-0.15, 0.15]:
                arbor = solids["arbor"].translate((shift, 0, 0))
                row["end_float"].append(
                    dict(
                        axial_mm=shift,
                        gap_mm=tool.distance(arbor),
                        overlap_mm3=tool.intersect(arbor).Volume(),
                    )
                )
            results.append(row)
    seated = solids["socket"].rotate((0, 0, 0), (0, 1, 0), 90).translate((-60, 0, 236))
    controls = {}
    for phase in [0, 90, 180]:
        rotated = solids["arbor"].rotate((0, 0, 236), (1, 0, 236), phase)
        controls[str(phase)] = seated.intersect(rotated).Volume()
    assert controls["0"] < 1e-6 and controls["180"] < 1e-6 and controls["90"] > 0.1
    # Independent ideal cross-section from the socket and shaft flats in tooling.py.
    flat, radius, socket_flat = 2.0, 2.5, 2.35
    half_play_deg = float(
        np.degrees(np.arccos(flat / radius) - np.arccos(socket_flat / radius))
    )
    ideal = [phase_to_first_contact(seated, solids["arbor"], sign) for sign in (-1, 1)]
    assert all(lo <= half_play_deg <= hi for lo, hi in ideal)
    play = []
    for case in evidence["witnesses"]:
        if case["case"] != "nominal":
            continue
        final = next(p for p in case["poses"] if p["withdrawal_mm"] == 0)
        tool = solids["socket"].moved(location(np.array(final["tool_to_station"])))
        for axial in [-0.15, 0.15]:
            arbor = solids["arbor"].translate((axial, 0, 0))
            minus, plus = [phase_to_first_contact(tool, arbor, s) for s in (-1, 1)]
            play.append(
                dict(
                    station=case["station"],
                    axial_mm=axial,
                    negative_magnitude_deg=minus,
                    positive_deg=plus,
                    reversal_interval_deg=[sum(v) for v in zip(minus, plus)],
                )
            )
    return dict(
        sha256={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in [source, station_source, rack_path, *paths.values()]
        },
        interstation_gap_mm=distances,
        overhead_layout_solids=52,
        phase_control_seated_overlap_mm3=controls,
        aligned_geometric_half_play_deg=half_play_deg,
        loaded_phase_to_first_metal_contact=play,
        rows=results,
    )


if __name__ == "__main__":
    (DEST / "guided-step-fit.json").write_text(json.dumps(measure(), indent=2) + "\n")
