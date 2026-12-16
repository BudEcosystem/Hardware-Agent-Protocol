"""Export the exact six-piece Bézier centerline and metal tube as separate fabrication STEP files."""
from pathlib import Path
import sys,json,math
import numpy as np
import cadquery as cq
P=Path(__file__).resolve().parent;D=Path(sys.argv[1]);C=P/'cad'
j=json.loads((D/'curve.json').read_text());points=np.array(j['after']).reshape(-1,4,3)
curves=[cq.Edge.makeBezier([cq.Vector(*p.tolist()) for p in seg]) for seg in points]
axis=cq.Wire.assembleEdges(curves);origin=cq.Vector(*points[0,0].tolist());t=cq.Vector(*(points[0,1]-points[0,0]).tolist()).normalized()
out=cq.Wire.makeCircle(1.75,origin,t);bore=cq.Wire.makeCircle(1.15,origin,t)
tube=cq.Solid.sweep(out,[bore],axis,True,False)
assert tube.isValid() and len(tube.Solids())==1
cq.exporters.export(axis,str(C/'Formed-conduit-centerline.step'));cq.exporters.export(tube,str(C/'Formed-conduit.step'))
again=cq.importers.importStep(str(C/'Formed-conduit.step')).val();assert again.isValid() and len(again.Solids())==1
assert abs(again.Volume()/(math.pi*(1.75**2-1.15**2))-axis.Length())<.012
print('STEP length and formed shell volume',axis.Length(),again.Volume())
