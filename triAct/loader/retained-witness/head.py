"""Emit a two-copper-layer 4.20 x 3.40 mm sensor head using KiCad 9 pcbnew."""

import json
from shutil import copyfile
from pathlib import Path
import pcbnew as k

P = Path(__file__).resolve().parent
libs = P / "Witness.pretty"
libs.mkdir(exist_ok=True)

copyfile(
    P.parents[1] / "electronics/pod-phase/Pod.pretty/VCNT2020.kicad_mod",
    libs / "VCNT2020.kicad_mod",
)


def local(name, pads):
    text = f'(footprint "{name}" (version 20240108)(generator pcbnew)(layer "F.Cu")(attr smd) '
    for n, x, y, w, h in pads:
        text += (
            f'(pad "{n}" smd rect (at {x} {y})(size {w} {h})(layers "F.Cu" "F.Mask" '
            + ('"F.Paste"' if name == "EOL0402" else "")
            + "))"
        )
    (libs / (name + ".kicad_mod")).write_text(text + ")\n")


local("EOL0402", [(1, 0, -0.52, 0.62, 0.58), (2, 0, 0.52, 0.62, 0.58)])
# Flipping in KiCad mirrors Y. Keep numbers matching VCNT terminal identities.
local(
    "WireLand4",
    [
        (1, -1.40, 0.78, 0.78, 0.78),
        (2, -1.40, -0.78, 0.78, 0.78),
        (3, 1.40, 0.78, 0.78, 0.78),
        (4, 1.40, -0.78, 0.78, 0.78),
    ],
)
(P / "fp-lib-table").write_text(
    '(fp_lib_table (version 7)(lib (name "Witness")(type "KiCad")(uri "${KIPRJMOD}/Witness.pretty")(options "")(descr "Local head lands")))\n'
)


def pos(x, y):
    return k.VECTOR2I(k.FromMM(100 + x), k.FromMM(80 + y))


b = k.BOARD()
b.GetDesignSettings().SetBoardThickness(k.FromMM(0.60))
nets = {}
for n in ["HRET", "SENSE", "LED_A", "LED_K"]:
    net = k.NETINFO_ITEM(b, n)
    b.Add(net)
    nets[n] = net


def fp(name, ref, value, back, pinnets):
    f = k.FootprintLoad(str(libs), name)
    f.SetFPID(k.LIB_ID("Witness", name))
    f.SetReference(ref)
    f.SetValue(value)
    f.SetPosition(pos(0, 0))
    b.Add(f)
    if back:
        f.Flip(pos(0, 0), k.FLIP_DIRECTION_TOP_BOTTOM)
    f.Reference().SetVisible(False)
    f.Value().SetVisible(False)
    for pad in f.Pads():
        pad.SetNet(nets[pinnets[int(pad.GetNumber()) - 1]])
    return {int(p.GetNumber()): p.GetPosition() for p in f.Pads()}


ports = list(nets)
u = fp("VCNT2020", "Q1", "VCNT2020", False, ports)
r = fp("EOL0402", "R1", "Position-coded EOL", True, ["SENSE", "HRET"])
w = fp("WireLand4", "J1", "Four landed wires", True, ports)


def route(a, c, layer, n):
    v = k.PCB_TRACK(b)
    v.SetStart(a)
    v.SetEnd(c)
    v.SetWidth(k.FromMM(0.18))
    v.SetLayer(layer)
    v.SetNet(nets[n])
    b.Add(v)


for i, n in enumerate(ports, 1):
    x = (-1 if i <= 2 else 1) * 1.40
    y = (-1 if i in (1, 3) else 1) * 0.78
    pt = pos(x, y)
    v = k.PCB_VIA(b)
    v.SetPosition(pt)
    v.SetWidth(k.FromMM(0.50))
    v.SetDrill(k.FromMM(0.25))
    v.SetNet(nets[n])
    b.Add(v)
    route(u[i], pt, k.F_Cu, n)
    route(w[i], pt, k.B_Cu, n)
    if i < 3:
        route(pt, r[3 - i], k.B_Cu, n)
corners = [(-2.1, -1.7), (2.1, -1.7), (2.1, 1.7), (-2.1, 1.7)]
for i, a in enumerate(corners):
    g = k.PCB_SHAPE()
    g.SetShape(k.SHAPE_T_SEGMENT)
    g.SetStart(pos(*a))
    g.SetEnd(pos(*corners[(i + 1) % 4]))
    g.SetLayer(k.Edge_Cuts)
    g.SetWidth(k.FromMM(0.05))
    b.Add(g)
k.SaveBoard(str(P / "sensor-head.kicad_pcb"), b)

project = P / "sensor-head.kicad_pro"
doc = json.loads(project.read_text())
doc["board"]["design_settings"]["rules"].update(
    min_through_hole_diameter=0.25,
    min_copper_edge_clearance=0.25,
    min_via_diameter=0.50,
    min_via_annular_width=0.125,
    min_track_width=0.18,
    min_clearance=0.15,
)
project.write_text(json.dumps(doc, indent=2) + "\n")
