"""Honeywell Figure 3 footprint and working, vented 6 x 7 mm force breakout."""

from pathlib import Path
import json
import pcbnew as k

P = Path(__file__).resolve().parent
L = P / "Witness.pretty"


def point(x, y):
    return k.VECTOR2I(k.FromMM(100 + x), k.FromMM(80 + y))


def footprint(name, pads, vent=False, paste=True):
    s = f'(footprint "{name}" (version 20240108)(generator pcbnew)(layer "F.Cu")(attr smd)'
    for n, x, y, w, h in pads:
        s += (
            f'(pad "{n}" smd rect(at {x} {y})(size {w} {h})(layers "F.Cu" "F.Mask" '
            + ('"F.Paste"' if paste else "")
            + "))"
        )
    if vent:
        s += '(pad "" np_thru_hole circle(at -0.89 0)(size 0.45 0.45)(drill 0.45)(layers "*.Cu" "*.Mask"))'
    (L / (name + ".kicad_mod")).write_text(s + ")\n")


footprint(
    "FMA15",
    [
        (1, -1.27, -1.70, 1.50, 1.20),
        (2, 1.27, -1.70, 1.50, 1.20),
        (3, 1.27, 1.70, 1.50, 1.20),
        (4, -1.27, 1.70, 1.50, 1.20),
        (5, 1.70, 0, 1.20, 1.50),
        (6, -1.86, 0, 1.0, 1.73),
    ],
    vent=True,
)
footprint(
    "ForceWire4",
    [
        (1, -1.7, 2.8, 0.9, 0.8),
        (2, 1.7, -2.8, 0.9, 0.8),
        (3, -1.7, -2.8, 0.9, 0.8),
        (4, 1.7, 2.8, 0.9, 0.8),
    ],
    paste=False,
)
footprint("C0402", [(1, -0.52, 0, 0.60, 0.62), (2, 0.52, 0, 0.60, 0.62)])
b = k.BOARD()
b.GetDesignSettings().SetBoardThickness(k.FromMM(0.8))
nets = {}
for n in ["READ_3V3", "HRET", "F_SCL", "F_SDA"]:
    v = k.NETINFO_ITEM(b, n)
    b.Add(v)
    nets[n] = v


def add(name, ref, value, xy, pins, back=False):
    v = k.FootprintLoad(str(L), name)
    v.SetFPID(k.LIB_ID("Witness", name))
    v.SetReference(ref)
    v.SetValue(value)
    v.SetPosition(point(*xy))
    b.Add(v)
    if back:
        v.Flip(point(*xy), k.FLIP_DIRECTION_TOP_BOTTOM)
    v.Reference().SetVisible(False)
    v.Value().SetVisible(False)
    for pad in v.Pads():
        if pad.GetNumber() in pins:
            pad.SetNet(nets[pins[pad.GetNumber()]])
    return {p.GetNumber(): p.GetPosition() for p in v.Pads()}


def route(n, layer, pts):
    for a, c in zip(pts, pts[1:]):
        q = k.PCB_TRACK(b)
        q.SetWidth(k.FromMM(0.18))
        q.SetStart(a)
        q.SetEnd(c)
        q.SetLayer(layer)
        q.SetNet(nets[n])
        b.Add(q)


def via(n, xy):
    v = k.PCB_VIA(b)
    v.SetPosition(point(*xy))
    v.SetWidth(k.FromMM(0.50))
    v.SetDrill(k.FromMM(0.25))
    v.SetNet(nets[n])
    b.Add(v)
    return point(*xy)


mp = {"1": "READ_3V3", "3": "HRET", "4": "F_SCL", "5": "F_SDA"}
u = add("FMA15", "U1", "FMAMSDXX015WC2C3", (0, 0), mp)
w = add("ForceWire4", "J1", "Incoming harness", (0, 0), dict(zip("1234", nets)), True)
z = add("C0402", "C1", "100nF", (0, 1.15), {"1": "READ_3V3", "2": "HRET"}, True)
for n, p, h, xy in [
    ("READ_3V3", "1", "1", (-1.7, -2.7)),
    ("HRET", "3", "2", (1.7, 2.7)),
    ("F_SCL", "4", "3", (-1.7, 2.7)),
    ("F_SDA", "5", "4", (2.5, 0)),
]:
    vv = via(n, xy)
    route(n, k.F_Cu, [u[p], vv])
    route(n, k.B_Cu, [vv, w[h]])
route("READ_3V3", k.B_Cu, [w["1"], point(-2.35, -1.9), point(-2.35, 0.45), z["1"]])
route("HRET", k.B_Cu, [w["2"], z["2"]])
corners = [(-3.0, -3.5), (3.0, -3.5), (3.0, 3.5), (-3.0, 3.5)]
for i, a in enumerate(corners):
    q = k.PCB_SHAPE()
    q.SetShape(k.SHAPE_T_SEGMENT)
    q.SetStart(point(*a))
    q.SetEnd(point(*corners[(i + 1) % 4]))
    q.SetLayer(k.Edge_Cuts)
    q.SetWidth(k.FromMM(0.05))
    b.Add(q)
stem = "force-head"
k.SaveBoard(str(P / (stem + ".kicad_pcb")), b)
pro = P / (stem + ".kicad_pro")
d = json.loads((P / "sensor-head.kicad_pro").read_text())
d["meta"]["filename"] = stem + ".kicad_pro"
pro.write_text(json.dumps(d, indent=2) + "\n")
