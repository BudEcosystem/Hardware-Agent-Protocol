"""Read the saved layout with the KiCad 9 pcbnew Python bindings."""
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

import pcbnew as k

ROOT = Path(__file__).resolve().parent
PCB = ROOT / "hub-interface.kicad_pcb"


def xy(item):
    point = item.GetPosition()
    return point.x / 1e6, point.y / 1e6


def match(actual, expected):
    assert len(actual) == len(expected)
    assert all(math.isclose(a, e, abs_tol=1e-5) for a, e in zip(actual, expected)), (actual, expected)


def run():
    board = k.LoadBoard(str(PCB))
    parts = {f.GetReference(): f for f in board.GetFootprints()}
    edges = [e.GetStart() for e in board.GetDrawings() if e.GetLayer() == k.Edge_Cuts]
    left = min(p.x for p in edges) / 1e6
    top = min(p.y for p in edges) / 1e6
    match((left, top, max(p.x for p in edges) / 1e6, max(p.y for p in edges) / 1e6),
          (100, 80.2, 164, 105.2))
    assert (parts['J1'].GetLayer(), parts['J2'].GetLayer()) == (k.F_Cu, k.B_Cu)
    assert board.GetCopperLayerCount() == 4
    pads = {ref: {int(p.GetNumber()): p for p in parts[ref].Pads() if p.GetNumber()}
            for ref in ('J1', 'J2')}
    assert all(set(group) == set(range(1, 45)) for group in pads.values())
    with (ROOT / 'pin-map.csv').open(newline='') as csvfile:
        table = list(csv.reader(csvfile))[1:]
    assert len(table) == 44
    for i, row in enumerate(table, 1):
        j1, j2 = pads['J1'][i], pads['J2'][i]
        expected_x = (32 + 25.4 * (-.655 if 16 <= i <= 30 else -.610)
                      + 2.286 * ((i - 1) % 15))
        expected_y = 10.30 + 1.9812 * ((i - 1) // 15 - 1)
        x, y = xy(j1)
        u, v = x - left, y - top
        match((u, v), (expected_x, expected_y))
        assert row[:2] == [str(i)] * 2
        match(tuple(map(float, row[3:])), (u, v, 16 - u, 27.8 - v))
        match(xy(j2), (left + 11 + 2 * ((i - 1) // 2),
                       top + (20.8 if i % 2 else 18.8)))
        assert j1.GetNetname() == j2.GetNetname() == '/' + row[2]
        match((j1.GetDrillSize().x / 1e6, j2.GetDrillSize().x / 1e6), (1.10, .89))
    for ref, points, size in [('J1', [(8.4792, 10.3), (55.5208, 10.3)], 3.25),
                              ('H1', [(3.1, 2.7)], 2.70), ('H2', [(60.5, 19.8)], 2.70)]:
        holes = sorted((xy(p), p.GetDrillSize().x / 1e6) for p in parts[ref].Pads()
                       if not p.GetNumber() and p.GetAttribute() == k.PAD_ATTRIB_NPTH)
        assert len(holes) == len(points)
        for ((x, y), drill), expected in zip(holes, points):
            match((x - left, y - top, drill), (*expected, size))
    lengths = defaultdict(float)
    for tr in board.GetTracks():
        if not isinstance(tr, k.PCB_VIA):
            lengths[tr.GetNetname().lstrip('/')] += tr.GetLength() / 1e6
    assert len(lengths) == 44
    skews = {f'AX{i:02d}': round(abs(lengths[f'AX{i:02d}_RS485_P'] -
                                       lengths[f'AX{i:02d}_RS485_N']), 3)
             for i in range(1, 9)}
    return {
        'pcb_sha256': hashlib.sha256(PCB.read_bytes()).hexdigest(),
        'outside_J1_and_inside_J2_positions_drills_and_nets_verified': len(table),
        'mechanical_NPTH_count': 4,
        'board_outline_mm': [64, 25],
        'copper_track_length_range_mm_excluding_vias': [round(f(lengths.values()), 3) for f in (min, max)],
        'absolute_RS485_onboard_length_difference_mm_excluding_vias': skews,
    }


if __name__ == '__main__':
    print(json.dumps(run(), indent=2))
