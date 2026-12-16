"""Reopen the native datum source and test actual STEP-source solids through both gate directions."""
from pathlib import Path
import sys,math,json
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));from turn_gate import components
from parts import box
its=components();F,R,L,J=[next(s for n,(g,s) in its.items() if name in n) for name in ('fixed bearing','swivel shaft','equal-arm','input yoke')]
output=[]
for h in [i*.05 for i in range(76)]:
 t=max(0,min(1,(h-2.)/1.61))*42.;a=R.rotate((-133.0,-121.,0),(-133.0,-121.,1),t).translate((0,0,-h));b=L.rotate((-118.75,-121.,185),(-118.75,-120.,185),-math.degrees(math.asin(h/14.25)));j=J.translate((0,0,h)); glass=box(-147.5,-156.5,155.5,75,25,1)
 d={'h':h,'theta':t}
 for name,x,y in [('shaft_vs_frame',a,F),('rocker_vs_frame',b,F),('rocker_vs_shaft',b,a),('rocker_vs_yoke',b,j),('stalled_glass_cut',a,glass)]:
  common=x.intersect(y);d[name]=[[round(s.Volume(),5),[round(q,3) for q in s.Center().toTuple()]] for s in common.Solids() if s.Volume()>1e-5]
 output.append(d)
import hashlib
receipt={'check':'OpenCascade intersections in mm³; each listed body gives common volume and centroid. All output travel and hard solids are sampled; the stopped mid-transfer glass tests spring return independently of commanded timing.',
         'samples':output,'native_sha256':hashlib.sha256((P/'review/First-pickup.blend').read_bytes()).hexdigest(),
         'stalled_glass_center':[-110,-144,156],'stalled_glass_dimensions':[75,25,1],
         'gate_angle_deg_per_state':'42 * clamp((lift-2.00)/1.61,0,1); rotor lowers by lift',
         'max_sample_spacing_mm':.05}
(P/'review/gate-solids.json').write_text(json.dumps(receipt,indent=2)+'\n')
