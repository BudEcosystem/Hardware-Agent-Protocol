"""OpenCascade contact volumes and cut-power adversarial key/bolt tests (mm)."""
from pathlib import Path
import json, math, sys
import cadquery as cq
P=Path(__file__).resolve().parent
idx=json.loads((P/'cad/index.json').read_text())
pieces={r['name']:(r['group'],cq.importers.importStep(str(P/'cad'/r['step'])).val()) for r in idx.values()}
def volume(a,b):
    A=a.BoundingBox();B=b.BoundingBox()
    if A.xmin>=B.xmax-1e-6 or B.xmin>=A.xmax-1e-6 or A.ymin>=B.ymax-1e-6 or B.ymin>=A.ymax-1e-6 or A.zmin>=B.zmax-1e-6 or B.zmin>=A.zmax-1e-6:return 0.
    return sum(s.Volume() for s in a.intersect(b).Solids())
def pose(k,q,travel=0.,station='stage'):
    g,s=pieces[k]
    if g=='magazine':return s.translate((80,112,0)) if station=='cassette' else s
    if g in ('fixed','keycam'):
        return s.translate((80,112,0)) if station=='cassette' else s
    a=math.degrees(math.asin(q/5))
    if g=='rotor':s=s.rotate((0,-32,178),(1,-32,178),a)
    elif g in ('near','blade_near'):s=s.translate((0,-q,0))
    elif g in ('far','blade_far'):s=s.translate((0,q,0))
    elif g=='plunger':s=s.translate((-max(0,2.95+travel),0,0))
    return s.translate((travel,0,0))
def main():
    names=list(pieces);pairs={};vols={}
    for st in ('stage','cassette'):
        for q in (0.,1.,2.):
            solids=[pose(k,q,0,st) for k in names]
            for i,n in enumerate(names):
                for j in range(i+1,len(names)):
                    m=names[j];g=pieces[n][0];h=pieces[m][0]
                    if g==h and g in ('fixed','magazine','head') and (q!=0 or st=='cassette'):continue
                    if g in ('bias','spring','blade_near','blade_far') or h in ('bias','spring','blade_near','blade_far'):continue
                    v=volume(solids[i],solids[j])
                    if v>1e-4:pairs.setdefault(n+' <> '+m,{})[st+' / '+str(q)]=round(v,5)
    disk=next(k for k in names if k.startswith('01 '));key=next(k for k in names if k=='08 fixed transfer key stage');bolt=next(k for k in names if k.startswith('02 '))
    for q in (0.,.02,.05,.08,.1,.25, .5,1.,1.5,1.75,1.90,1.95,1.98,2.):
        moving=pose(disk,q,-1.4)
        hit=volume(moving,pose(key,q))
        bolt_violation=volume(pose(disk,q,-4),pose(bolt,q,-4))
        vols[str(q)]={'pulled_key_interference_mm3':round(hit,6),'projected_bolt_interference_mm3':round(bolt_violation,6)}
    assert vols['0.0']['pulled_key_interference_mm3']<.0001 and vols['2.0']['pulled_key_interference_mm3']<.0001
    assert all(min(vols[str(q)].values())>.001 for q in (.25,.5,1.,1.5,1.75))
    (P/'review/key-solids.json').write_text(json.dumps({'positive_solid_intersections_mm3':pairs,'challenged_unsupported_jaw_displacements':vols},indent=2)+'\n')
if __name__=='__main__':main()
