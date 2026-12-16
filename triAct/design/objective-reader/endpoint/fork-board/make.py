"""Build one identical two-layer 9.20 × 4.40 × 1.00 mm head for any fork."""

from pathlib import Path
import pcbnew as k

P = Path(__file__).resolve().parent
b = k.BOARD()
b.GetDesignSettings().SetBoardThickness(k.FromMM(1.0))
net = {}


def point(x, y):
    return k.VECTOR2I(k.FromMM(100.0 + x), k.FromMM(100.0 + y))


for n in ("A", "K", "E", "C"):
    net[n] = k.NETINFO_ITEM(b, n)
    b.Add(net[n])


def feature(ref, val):
    f = k.FOOTPRINT(b)
    f.SetReference(ref)
    f.SetValue(val)
    f.Reference().SetVisible(False)
    f.Value().SetVisible(False)
    f.SetPosition(point(0, 0))
    b.Add(f)
    return f


def pad(f, num, n, x, y, w, h, drill=0):
    q = k.PAD(f)
    q.SetNumber(num)
    q.SetNet(net[n])
    q.SetPosition(point(x, y))
    q.SetSize(k.VECTOR2I(k.FromMM(w), k.FromMM(h)))
    if drill:
        q.SetShape(k.PAD_SHAPE_CIRCLE)
        q.SetAttribute(k.PAD_ATTRIB_PTH)
        q.SetDrillSize(k.VECTOR2I(k.FromMM(drill), k.FromMM(drill)))
        q.SetLayerSet(q.PTHMask())
    else:
        q.SetShape(k.PAD_SHAPE_RECT)
        q.SetAttribute(k.PAD_ATTRIB_SMD)
        q.SetLayerSet(q.SMDMask())
    f.Add(q)


def edge(a, z):
    s = k.PCB_SHAPE(b)
    s.SetShape(k.SHAPE_T_SEGMENT)
    s.SetLayer(k.Edge_Cuts)
    s.SetWidth(k.FromMM(0.05))
    s.SetStart(point(*a))
    s.SetEnd(point(*z))
    b.Add(s)


def track(n, a, z):
    t = k.PCB_TRACK(b)
    t.SetLayer(k.F_Cu)
    t.SetNet(net[n])
    t.SetWidth(k.FromMM(0.20))
    t.SetStart(point(*a))
    t.SetEnd(point(*z))
    b.Add(t)


q = feature("U1", "EE-SX1320")
r = feature("R1", "215k 1% 0402")
j = feature("J1", "4 individual soldered leads")
corners = [(-4.6, -2.2), (4.6, -2.2), (4.6, 2.2), (-4.6, 2.2)]
for i, a in enumerate(corners):
    edge(a, corners[(i + 1) % 4])
for num, n, x, y in [
    ("1", "A", -1, -1),
    ("2", "K", -1, 1),
    ("3", "E", 1, 1),
    ("4", "C", 1, -1),
]:
    pad(q, num, n, 2.55 * x, 1.1 * y, 2.0, 1.6)
    pad(j, num, n, 3.96 * x, 1.1 * y, 0.78, 0.78, 0.34)
    track(n, (2.55 * x, 1.1 * y), (3.96 * x, 1.1 * y))
for num, n, y in [("1", "C", -0.50), ("2", "E", 0.50)]:
    pad(r, num, n, 3.95, y, 0.56, 0.60)
    track(n, (3.96, 1.1 if y > 0 else -1.1), (3.95, y))
# Pin 1 triangle at the free tip of the non-detector end; leave package pads bare.
for a, z in [
    ((-4.37, -0.22), (-4.05, 0)),
    ((-4.05, 0), (-4.37, 0.22)),
    ((-4.37, 0.22), (-4.37, -0.22)),
]:
    ln = k.PCB_SHAPE(b)
    ln.SetLayer(k.F_SilkS)
    ln.SetShape(k.SHAPE_T_SEGMENT)
    ln.SetWidth(k.FromMM(0.1))
    ln.SetStart(point(*a))
    ln.SetEnd(point(*z))
    b.Add(ln)
k.SaveBoard(str(P / "EE-SX1320.kicad_pcb"), b)

# Native pcbnew emits a project on first save. Persist the supplier fabrication rules.
import json

project = P / "EE-SX1320.kicad_pro"
if project.exists():
    conf = json.loads(project.read_text())
    conf["board"]["design_settings"]["rules"].update(
        min_copper_edge_clearance=0.25,
        min_clearance=0.15,
        min_track_width=0.18,
        min_via_annular_width=0.14,
    )
    project.write_text(json.dumps(conf, indent=2) + "\n")
