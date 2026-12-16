"""Export the native board outline, component envelopes and pad positions in rotary pod millimetres."""
import argparse
import hashlib
import json
from pathlib import Path
import pcbnew as k

HERE=Path(__file__).resolve().parent
BOARD=HERE/'pod-internal.kicad_pcb'
def xy(v):
    return [round(v.x/1e6-100,6),round(80-v.y/1e6,6)]

def read():
    b=k.LoadBoard(str(BOARD))
    poly=k.SHAPE_POLY_SET()
    assert b.GetBoardPolygonOutlines(poly) and poly.OutlineCount()==1 and poly.HoleCount(0)==1
    assert b.GetDesignSettings().GetBoardThickness()==800000
    verts=lambda line:[xy(i) for i in line.CPoints()]
    parts={}
    for f in b.GetFootprints():
        ref=f.GetReference()
        back=f.GetLayer()==k.B_Cu
        layer=k.B_CrtYd if back else k.F_CrtYd
        dim=f.GetCourtyard(layer).BBox()
        if ref in ('C1','C2','C14','C15'):height=2.75
        elif ref=='L1':height=2.15
        elif ref in ('U8','U9'):height=.8
        elif ref=='U1':height=1.65  # ST table 78 gives 1.60 mm max; 0.05 mm assembly allowance.
        elif ref in ('U2','U4'):height=1.85
        elif ref.startswith(('U','Q')):height=1.6
        elif ref.startswith('TP') or ref=='J4':height=.04
        elif ref.startswith('J'):height=.55
        else:height=.95
        parts[ref]={"x_y":xy(f.GetPosition()),"degree":f.GetOrientationDegrees(),"side":"back" if back else "front",
                    "footprint":str(f.GetFPID().GetLibItemName()),"part":f.GetValue(),"height_mm":height,
                    "xy_bounds":[dim.GetLeft()/1e6-100,80-dim.GetBottom()/1e6,dim.GetRight()/1e6-100,80-dim.GetTop()/1e6],
                    "pads":{p.GetNumber():{"xy":xy(p.GetPosition()),"drill_mm":round(p.GetDrillSize().x/1e6,5),
                                             "net":p.GetNetname()} for p in f.Pads() if p.GetNumber() or ref.startswith('H')}}
    return {"board_sha256":hashlib.sha256(BOARD.read_bytes()).hexdigest(),"z_bottom_mm":39.84,"thickness_mm":.80,
            "outline":verts(poly.COutline(0)),"bore":verts(poly.CHole(0,0)),"parts":parts}
if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--out",type=Path,default=HERE/'review/geometry.json')
    out=ap.parse_args().out;out.parent.mkdir(exist_ok=True);out.write_text(json.dumps(read(),indent=2)+'\n')
