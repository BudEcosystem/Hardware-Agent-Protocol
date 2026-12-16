"""Run with KiCad 9's Python bindings to audit the actual routed copper and both socket rows."""

import hashlib
import json
from pathlib import Path
import pcbnew as k

P = Path(__file__).resolve().parent


def footprints(board):
    return {f.GetReference(): f for f in board.GetFootprints()}


adapter = k.LoadBoard(str(P / "adapter/adapter.kicad_pcb"))
shim = k.LoadBoard(str(P / "shim/shim.kicad_pcb"))
loader = k.LoadBoard(str(P.parents[1] / "loader/electronics/loader-carrier.kicad_pcb"))
host = footprints(loader)["U1"]
drop = footprints(shim)
truth = footprints(adapter)


def xy(pad):
    p = pad.GetPosition()
    return (p.x, p.y)


source0 = xy(host.FindPadByNumber("1"))
shim0 = xy(drop["J1"].FindPadByNumber("1"))
for n in range(1, 41):
    old = xy(host.FindPadByNumber(str(n)))
    new = xy(drop["J1" if n < 21 else "J2"].FindPadByNumber(str((n - 1) % 20 + 1)))
    assert tuple(o - s for o, s in zip(old, source0)) == tuple(
        o - s for o, s in zip(new, shim0)
    ), n
for part in ["K1", "K2"]:
    footprint = truth[part]
    origin = xy(footprint.FindPadByNumber("1"))
    for n, x in enumerate([0, 2.54, 12.70, 17.78], 1):
        pad = footprint.FindPadByNumber(str(n))
        pos = xy(pad)
        assert pos == (origin[0] + round(x * 1e6), origin[1])
        assert pad.GetDrillSize().x == (800000 if n <= 2 else 1100000)

isolated = {"/XA_RETURN", "/XA_LED", "/XB_RETURN", "/XB_LED"}
left = []
right = []
for item in [
    *(p for f in truth.values() for p in f.Pads() if p.GetNumber()),
    *adapter.GetTracks(),
]:
    box = item.GetBoundingBox()
    if item.GetNetname() in isolated:
        left.append(box.GetRight() / 1e6)
    else:
        right.append(box.GetLeft() / 1e6)
clearance = min(right) - max(left)
assert clearance > 3.0, clearance
assert not any(not z.GetIsRuleArea() for z in adapter.Zones())
widths = {}
for name in ["/MRET", "/AUX12", "/AUTH_SOURCE", "/SERIES_MID", "/FUSED_SOURCE"]:
    widths[name] = sorted(
        {
            round(t.GetWidth() / 1e6, 3)
            for t in adapter.GetTracks()
            if t.GetNetname() == name and not isinstance(t, k.PCB_VIA)
        }
    )
    assert min(widths[name]) >= 0.43
out = {
    "native": "KiCad pcbnew",
    "loader_rows_verified": 40,
    "four_fenced_proof_nets": sorted(isolated),
    "all_layer_left_to_right_copper_gap_lower_bound_mm": clearance,
    "power_trace_widths_mm": widths,
    "adapter_copper_layers": adapter.GetCopperLayerCount(),
    "shim_copper_layers": shim.GetCopperLayerCount(),
    "adapter_copper_segments_and_vias": len(list(adapter.GetTracks())),
    "shim_copper_segments_and_vias": len(list(shim.GetTracks())),
    "physical_module_footprint_centres_mm": {
        f: [
            (v - o) / 1e6
            for v, o in zip(xy(truth[f].FindPadByNumber("1")), (100000000, 80000000))
        ]
        for f in ["J1", "J2", "J3", "J4", "J5", "K1", "K2"]
    },
    "PCB_SHA256": {
        m: hashlib.sha256((P / m / (m + ".kicad_pcb")).read_bytes()).hexdigest()
        for m in ["adapter", "shim"]
    },
}
print(json.dumps(out, indent=2))
