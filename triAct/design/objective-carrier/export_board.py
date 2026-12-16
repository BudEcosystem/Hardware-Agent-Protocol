"""Extract released objective acquisition board datums, using KiCad's own reader."""
from pathlib import Path
from importlib.util import spec_from_file_location,module_from_spec
import json
import pcbnew as k
P=Path(__file__).resolve().parent
src=P.parent.parent/"electronics/objective-reader/objective-reader.kicad_pcb"
spec=spec_from_file_location("extract_tray",P.parent/"loader-tray/export_boards.py")
m=module_from_spec(spec);spec.loader.exec_module(m)
data=m.extract(src)
board=k.LoadBoard(str(src));poly=k.SHAPE_POLY_SET();assert board.GetBoardPolygonOutlines(poly)
pts=poly.COutline(0).CPoints();left=min(p.x for p in pts);top=min(p.y for p in pts)
for fp in board.GetFootprints():
    d=data["parts"][fp.GetReference()]
    d["pads"]=[dict(pin=pad.GetNumber(),x=(pad.GetPosition().x-left)/1e6,y=(pad.GetPosition().y-top)/1e6,drill=pad.GetDrillSize().x/1e6,net=pad.GetNetname().removeprefix("/")) for pad in fp.Pads()]
    d["rotation_deg"]=fp.GetOrientationDegrees()
data["thickness_mm"]=board.GetDesignSettings().GetBoardThickness()/1e6
(P/"review/kicad-datums.json").write_text(json.dumps(data,indent=2)+"\n")
for ref in ["J1","J2","J3","J4","J5","U1","U2","H1","H2","H3","H4"]:
    a=data["parts"][ref];print(ref,a["datum"],a["bounds"], [(t["pin"],t["x"],t["y"]) for t in a["pads"]][:4])
