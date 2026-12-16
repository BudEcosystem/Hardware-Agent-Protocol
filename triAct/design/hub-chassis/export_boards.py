"""Export mating datums, routed board contours and conservative component courtyards in millimetres."""
import hashlib
import json
from pathlib import Path
import pcbnew as k
HERE=Path(__file__).resolve().parent
def extract(name):
    p=HERE.parents[1]/'electronics'/name/(name+'.kicad_pcb');b=k.LoadBoard(str(p))
    poly=k.SHAPE_POLY_SET();assert b.GetBoardPolygonOutlines(poly)
    edge=poly.COutline(0)
    left=min(v.x for v in edge.CPoints());top=min(v.y for v in edge.CPoints())
    def xy(v):return [round((v.x-left)/1e6,5),round((v.y-top)/1e6,5)]
    parts={}
    for f in b.GetFootprints():
        bb=f.GetCourtyard(k.F_CrtYd if f.GetLayer()==k.F_Cu else k.B_CrtYd).BBox()
        parts[f.GetReference()]={'xy':xy(f.GetPosition()),'part':f.GetValue(),'foot':str(f.GetFPID().GetLibItemName()),'angle':f.GetOrientationDegrees(),
               'bcu':f.GetLayer()==k.B_Cu,'bbox':[xy(k.VECTOR2I(bb.GetLeft(),bb.GetTop())),xy(k.VECTOR2I(bb.GetRight(),bb.GetBottom()))],
               'pads':[[p.GetNumber(),*xy(p.GetPosition()),p.GetDrillSize().x/1e6] for p in f.Pads() if p.GetNumber() or p.GetDrillSize().x]}
    return {'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'outline':[xy(v) for v in edge.CPoints()],'parts':parts}
if __name__=='__main__':
    out=HERE/'board-datums.json';out.write_text(json.dumps({n:extract(n) for n in ('hub-controller','hub-interface','axis-power')},separators=(',',':'))+'\n')
