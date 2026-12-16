"""FP01 stationary selecting mouth and FP02 individually profiled six-tooth comb."""
from pathlib import Path
import sys,json
import numpy as np
import cadquery as cq
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parent/'transfer-dock'))
from solids import box,cyl,hole,union
OUT=P/'cad'
FACE=-117.50
T=2.50
# Centerlines at Y=-153.60 and -138.60 outside the gripper's central heel.
TIN=[(-153.60,2.70),(-138.60,2.70)]
DOWNS=(111.6,151.70)
UPS=(161.72,196.65)
POS=[(-132,-177.8),(-109.0,-177.8),(-132,-168.),(-109.0,-168.)]
def fixed():
    # Unified welded or brazed stainless fixture. The cross webs overlap into
    # the spine. Screw centers are on clear areas of the existing loader deck.
    spine=box(-125,-175.7,20.75,12.,8.,178.5)
    foot=box(-136.,-181.,18.,30.5,16.,3.)
    base=union(spine,foot)
    for x,y in POS:base=hole(base,x,y,17.8,1.70,3.5)
    for z,h in [(109.,2.9),(196.5,2.9)]:base=union(base,box(FACE-T,-172.5,z,T,35.35,h))
    for y,w in TIN:
        for bot,top in [DOWNS,UPS]:
            # Symmetric lead-ins positive-seat an initially loose slide when it
            # moves from the open throat into a guarded adjacent shelf.
            outline=[(FACE-T,bot),(FACE-.85,bot),(FACE,bot+1.30),(FACE,top-1.30),(FACE-.85,top),(FACE-T,top)]
            tooth=cq.Workplane('XZ',origin=(0,y+w/2,0)).polyline(outline).close().extrude(w).val()
            base=union(base,tooth)
    plate=box(-135.,-180.4,1.,29.0,15.2,2.50)
    for x,y in POS:plate=hole(plate,x,y,.8,1.51,3.0)
    items={'FP01 fixed channel with two keeper tines':('cage',base),'FP01 common machined tapped backplate':('cage',plate)}
    for j,(x,y) in enumerate(POS,1):
        bolt=union(cyl(x,y,1.,1.48,20.),cyl(x,y,21.,2.65,2.8))
        items[f'FP01 M3 mounting screw {j}']=('cage',bolt)
    return items
def liners():
    rows={}
    for slot in range(1,7):
        z=156+(slot-4)*7.5
        for sign in (-1,1):
            # 0.40 steel + 0.010 nominal controlled bond at original y=±13.
            # Approach taper is within the original guide face.
            pts=[(-11.5,12.985),(-10.35,12.590),(35.10,12.590),(36.10,12.985),(36.10,13.0),(-11.5,13.0)]
            pts=[(x-80,-144+sign*y) for x,y in pts]
            sh=cq.Workplane('XY',origin=(0,0,z-.49)).polyline(pts).close().extrude(1.62).val()
            rows[f'FP04 shelf {slot} guide liner {sign}']=('magazine',sh)
    return rows
def export():
    items=fixed()
    from turn_gate import components
    items.update(components())
    items['FP03 0.51 mm hard heel limit']=('gripper',box(-41.71,-32.86,155.32,1.06,1.72,2.57))
    items.update(liners())
    rec={};arr={}
    for idx,(name,(grp,shape)) in enumerate(items.items()):
        assert shape.isValid() and len(shape.Solids())==1,name
        k=f'F{idx:02d}';vs,fs=shape.tessellate(.015,.12);arr[k+'v']=np.asarray([v.toTuple() for v in vs]);arr[k+'f']=np.array(fs)
        rec[k]=dict(name=name,group=grp,volume_mm3=shape.Volume())
        if 'M3 mounting' not in name:cq.exporters.export(shape,str(OUT/(k+'.step')))
    np.savez_compressed(OUT/'kit.npz',**arr);(OUT/'index.json').write_text(json.dumps(rec,indent=2)+'\n')
if __name__=='__main__':export()
