"""Fair flexible wire centerlines subject to conservative solid and interwire exclusions."""
import argparse,json
from pathlib import Path
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree
p=argparse.ArgumentParser(description=__doc__);p.add_argument('model',type=Path);p.add_argument('routes',type=Path);args=p.parse_args()
model=json.loads(args.model.read_text());doc=json.loads(args.routes.read_text());rows=doc['routes']
def measure_curve(pts):
 u=np.diff(pts,axis=0);a=u[:-1];b=u[1:];c=np.linalg.norm(np.cross(a,b),axis=1);good=(c>1e-8)
 return float((np.linalg.norm(a[good],axis=1)*np.linalg.norm(b[good],axis=1)*np.linalg.norm((a+b)[good],axis=1)/(2*c[good])).min()) if good.any() else 999.
def sample(pts,ds):
 p=np.asarray(pts);dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))]
 s=np.linspace(0,dist[-1],int(np.ceil(dist[-1]/ds))+1)
 return s,np.vstack([np.interp(s,dist,p[:,i]) for i in range(3)]).T
from harness_geometry import physical_obstacles, is_terminal_body
obs=[(q['name'],np.asarray(q['box'])) for q in physical_obstacles(model)]
index={r['name']:(cKDTree(sample(r['points'],.35)[1]),r['radius']) for r in rows}
for r in rows:
 if r['group']=='isolated':continue
 name=r['name'];rad=r['radius'];orig=np.asarray(r['points']);s,src=sample(orig,.8);best=measure_curve(orig);bestpts=orig
 # Reserve the known quarter bend at screw terminals, and maintain final interface end positions.
 ramp=2.6;start_hold=3.0 if name.startswith('AX') else .4;end_hold=6.1 if r['terminals'][-1].count('.')==2 else 3.0 if name.startswith('AX') else .40
 strength=np.clip((s-start_hold)/ramp,0,1)*np.clip((s[-1]-s-end_hold)/ramp,0,1)
 strength=strength**2*(3-2*strength)
 for radius in (15.,12.,10.,8.,7.,6.,5.,4.,3.,2.):
  blended=src+(gaussian_filter1d(src,radius/.8,axis=0,mode='nearest')-src)*strength[:,None];cv=measure_curve(blended)
  if cv<=best:continue
  loc,ss=sample(blended,.35);lo=ss.min(0)-rad-.5;hi=ss.max(0)+rad+.5;ok=True
  for obj,bb in obs:
   if not ((hi>bb[0])&(lo<bb[1])).all():continue
   q=ss
   if is_terminal_body(obj,r['terminals'][0]):q=ss[loc>9.]
   if is_terminal_body(obj,r['terminals'][-1]):q=ss[loc<loc[-1]-9.]
   if (np.linalg.norm(np.maximum(np.maximum(bb[0]-q,q-bb[1]),0),axis=1)<rad+.35).any():ok=False;break
  if ok:
   for other,(tree,rr) in index.items():
    if other!=name and tree.query(ss)[0].min()<rad+rr+.70:ok=False;break
  if ok:best,bestpts=cv,blended
 r['points']=np.round(bestpts,5).tolist();r['length_mm']=round(np.linalg.norm(np.diff(bestpts,axis=0),axis=1).sum(),2)
 index[name]=(cKDTree(sample(bestpts,.35)[1]),rad)
 print(name,'fair bend',round(best,2),flush=True)
args.routes.write_text(json.dumps(doc,separators=(',',':'))+'\n')
