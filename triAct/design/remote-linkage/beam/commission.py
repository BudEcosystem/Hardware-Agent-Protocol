"""Continuous service sweep of the nosepiece release and physical stop negative controls from native meshes."""
from pathlib import Path
import math,sys,json
import numpy as np,fcl
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]));import beam_geometry as g
D=Path(sys.argv[1]);meta=json.loads((D/'extract.json').read_text());A=np.load(D/'native.npz');items=[]
for row in meta['parts']:
    i=str(row['i']);v=A[i+'v'];f=A[i+'f'];mod=fcl.BVHModel();mod.beginModel(len(v),len(f));mod.addSubModel(v,f);mod.endModel()
    items.append((row,v,fcl.CollisionObject(mod)))
W=np.array([0.,g.LOWER_Y,g.LOWER_Z]);I=np.eye(3)
def gap(a,b):return float(fcl.distance(a,b,fcl.DistanceRequest(),fcl.DistanceResult()))
def get(name):return next(v for r,_,v in items if r['name']==name)
stops={}
for n,base,sign in [('Ocular',0.,1.),('Camera',g.selector_travel_mm(18.),-1.)]:
    slider=get('AX08 | B05 Lower square slotted plunger');stop=get('AX08 | Overtravel M2 adjuster '+n)
    def probe(travel):
        slider.setTransform(fcl.Transform(I,-base*W+sign*travel*W));return gap(slider,stop)
    distances=[probe(x) for x in (0,.14,.22)];assert distances[0]>.165 and distances[1]>.03 and distances[2]<.001,distances
    stops[n]=dict(commanded_endpoint_gap_mm=distances[0],extra_0p14_mm_gap_mm=distances[1],extra_0p22_mm_collision=distances[2]<.001)
# Nosepiece manual release is a guided 2.35 mm travel independent of the selector grip.
nose=[(r,v,o) for r,v,o in items if r['id'].startswith('Nosepiece index::') and r['name'] in ('Cartridge | Removable thumb cap','Cartridge | M1.2 retaining screw','Spindle | 03 Tapped selector fork')]
assert nose
direction=np.array(meta['manual_selector_axis'])
nearest=(1e6,'','',0.,0.)
for r,v,o in items:
    if not r['kit'] or v.min(0)[2]>295 or v.max(0)[2]<244:continue
    if r['group'] in ('upper','slide'):trans=np.linspace(0,g.selector_travel_mm(18.),121)
    else:trans=[0.]
    u=np.array([1,0,0]) if r['group']=='slide' else np.array([0,0,1])
    for nr,nv,no in nose:
        if np.any(v.min(0)>nv.max(0)+12) or np.any(nv.min(0)>v.max(0)+12):continue
        for t in trans:
            o.setTransform(fcl.Transform(I,u*float(t)))
            for d in np.linspace(0,2.35,49):
                no.setTransform(fcl.Transform(I,d*direction))
                bound=gap(o,no)-2.35/96-(0. if len(trans)==1 else g.selector_travel_mm(18.)/240)
                if bound<nearest[0]:nearest=(bound,r['name'],nr['name'],float(t),float(d))
assert nearest[0]>.15,nearest
jac=[g.CRANK_RADIUS_MM*math.cos(math.radians(g.CRANK_INDEX_DEG+a))/g.LOWER_Z for a in (-18,18)]
output=dict(native_sha256=meta['native_sha256'],adjustable_stop_negative_controls=stops,nosepiece_manual_stroke_vs_kit_min_bound_mm=nearest,
    selector_travel_mm=[g.selector_travel_mm(a) for a in (-18,0,18)],plunger_free_mm=[g.lower_free_mm(a) for a in (-18,0,18)],
    transmission_mm_per_rad=jac,ideal_force_N_at_5p294_mNm=[5.294/j for j in jac],
    qualification='Pointwise motion with exact C++ triangle distances; relative excursion between samples subtracted. The clamp, solder or bonded ferrules, compliant grip, real optical detents and moving force need physical measurement.')
(P/'review/Stops-and-service.json').write_text(json.dumps(output,indent=2)+'\n')
print('STOP/SERVICE',stops,nearest,flush=True)
