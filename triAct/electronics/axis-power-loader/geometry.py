"""Measure the isolation corridor on the saved board using KiCad 9 pcbnew."""

import math
from collections import defaultdict

import pcbnew as k


PRIMARY = {"MOT12","MOT_PROT","HK12","HK_PROT","HRET","MRET", "V3_PRI", "TXD", "RXD", "DIR_EN", "HARD_PERMIT"}
LAYERS = (k.F_Cu, k.In1_Cu, k.In2_Cu, k.B_Cu)


def check_layout(pcb_path):
    board = k.LoadBoard(str(pcb_path))
    assert board.GetCopperLayerCount() == 4
    edges = [edge for edge in board.GetDrawings() if edge.GetLayer() == k.Edge_Cuts]
    assert edges and all(edge.GetShape() == k.SHAPE_T_SEGMENT for edge in edges)
    points = [point for edge in edges for point in (edge.GetStart(), edge.GetEnd())]
    origin = (min(p.x for p in points), min(p.y for p in points))
    size = [round((end - start) / 1e6, 3) for start, end in zip(origin, (max(p.x for p in points), max(p.y for p in points)))]
    assert size == [76.0, 36.0], size

    def pos(point):
        return [round((v - o) / 1e6, 3) for v, o in zip((point.x, point.y), origin)]

    extremes = {"left": (-math.inf, ""), "right": (math.inf, "")}
    placed = {}
    for f in board.GetFootprints():
        placed[f.GetReference()] = f
    assert len(placed) == len(list(board.GetFootprints()))
    for ref, xy in {"H1":[3,3],"H2":[73,3],"H3":[3,33],"H4":[73,33]}.items():
        assert pos(placed[ref].GetPosition()) == xy
        pad = next(iter(placed[ref].Pads()))
        assert pad.GetDrillSize().x == 2_700_000 and pad.GetAttribute() == k.PAD_ATTRIB_NPTH
    for ref, xy in (("J1",[7,10]),("J2",[69,23]),("J3",[8.7,27.6])):
        assert pos(placed[ref].FindPadByNumber("1").GetPosition()) == xy
    primary_nc = {("U1","3"), ("U3","7"),("U8","3")}

    def check_item(item, name, net, primary):
        box = item.GetBoundingBox()
        side = "left" if primary else "right"
        x = ((box.GetRight() if primary else box.GetLeft()) - origin[0]) / 1e6
        if (primary and x > extremes[side][0]) or (not primary and x < extremes[side][0]):
            extremes[side] = (x, f"{name} ({net})")

    for ref, f in placed.items():
        for pad in f.Pads():
            if not pad.GetNumber() or not any(pad.IsOnLayer(i) for i in LAYERS):
                continue
            net = pad.GetNetname().lstrip("/")
            primary = net in PRIMARY or (ref,pad.GetNumber()) in primary_nc
            check_item(pad, f"{ref}.{pad.GetNumber()}", net, primary)
    lengths = defaultdict(float)
    rail_widths = set()
    for track in board.GetTracks():
        net = track.GetNetname().lstrip("/")
        check_item(track, "track/via", net, net in PRIMARY)
        if isinstance(track, k.PCB_VIA):
            continue
        lengths[net] += track.GetLength() / 1e6
        if net in {"MOT12","MOT_PROT","HK12","HK_PROT","HRET","MRET","HK_ISO12","MOT_ISO12","RTN","LOG12","VM_FUSE","VM_SW","DUMP"}:
            rail_widths.add(round(track.GetWidth() / 1e6, 3))
    areas = list(board.Zones())
    assert all(z.GetIsRuleArea() for z in areas), "Measure additional filled planes before accepting"
    assert len(areas) == 1 and all(areas[0].GetLayerSet().Contains(i) for i in LAYERS)
    assert areas[0].GetDoNotAllowPads() and areas[0].GetDoNotAllowVias()
    assert areas[0].GetDoNotAllowTracks() and areas[0].GetDoNotAllowCopperPour()
    lower_bound = round(extremes["right"][0] - extremes["left"][0], 3)
    assert lower_bound >= 1.8, extremes
    assert min(rail_widths) >= 0.20
    return {
        "board_mm": size, "layer_count": 4, "mount_diameter_mm": 2.7,
        "mount_hole_centers_mm": [pos(placed[f"H{i}"].GetPosition()) for i in range(1,5)],
        "pin_1_mm": {r:pos(placed[r].FindPadByNumber("1").GetPosition()) for r in ("J1","J2","J3")},
        "rail_trace_widths_mm": sorted(rail_widths),
        "pair_track_lengths_mm_excluding_via_barrels": {n:round(lengths[n],3) for n in ("RS485_P","RS485_N")},
        "primary_rightmost_copper_mm": list(extremes["left"]),
        "secondary_leftmost_copper_mm": list(extremes["right"]),
        "primary_secondary_copper_separation_lower_bound_mm": lower_bound,
        "method": "X projection of conductive pad, trace and via bounding boxes over every layer, including floating terminals. No copper planes. This bound applies to PCB artwork.",
    }
