"""Screen all routed jackets continuously against one another and registered obstacle box envelopes."""
import argparse,json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
p=argparse.ArgumentParser(description=__doc__);p.add_argument('geometry',type=Path);p.add_argument('routes',type=Path);p.add_argument('output',type=Path)
args=p.parse_args();model=json.loads(args.geometry.read_text());rr=json.loads(args.routes.read_text())['routes']
def sampled(path):
 pts=[]
 for a,b in zip(path,path[1:]):
  v=b-a;d=np.linalg.norm(v)
  if d<1e-6:continue
  pts.extend(np.linspace(a,b,int(np.ceil(d/.24))+1)[:-1])
 return np.asarray([*pts,path[-1]])
def radius_pts(points):
 z=[]
 for a,b,c in zip(points,points[1:],points[2:]):
  u=b-a;v=c-b;cr=np.linalg.norm(np.cross(u,v));h=np.linalg.norm(u);k=np.linalg.norm(v)
  if cr>1.e-7 and min(h,k)>.0001:z.append(h*k*np.linalg.norm(c-a)/(2*cr))
 return min(z,default=999)
from harness_geometry import physical_obstacles, is_terminal_body
objects=[(q['name'],np.asarray(q['box'])) for q in physical_obstacles(model)]
scans={};rows=[];fail=[]
for r in rr:
 pts=np.asarray(r['points']);ss=sampled(pts);length=np.r_[0,np.cumsum(np.linalg.norm(np.diff(ss,axis=0),axis=1))]
 minval=999;worst='';exempt=[]
 for name,(lo,hi) in objects:
  tested=ss
  for i,term in enumerate(r['terminals']):
   if is_terminal_body(name,term):
    # Only the first or last insertion/stemming stroke is a mated contact.
    mask=length>9.0 if i==0 else length<length[-1]-9.0
    tested=ss[mask];exempt.append(name)
  if not len(tested):continue
  # Distance to the solid, centered round wire subtracted.
  raw=np.maximum(np.maximum(lo-tested,tested-hi),0)
  gap=np.linalg.norm(raw,axis=1).min()-r['radius']-.12
  if gap<minval:minval,worst=gap,name
  if gap<0:fail.append([r['name'],name,round(float(gap),3)])
 scans[r['name']]=(ss,cKDTree(ss),r['radius'])
 rows.append({'name':r['name'],'endpoints':r['terminals'],'centerline_mm':r['length_mm'],'OD_mm':2*r['radius'],'piecewise_min_bend_mm':round(radius_pts(pts),3),'nearest_fixed':worst,'clearance_bound_mm':round(float(minval),3),'terminal_contacts_limited_to_9mm':exempt})
pairs=[]
for i,(ki,(a,tree,ar)) in enumerate(scans.items()):
 for kj,(b,_,br) in list(scans.items())[i+1:]:
  val=float(tree.query(b)[0].min()-ar-br-.24);pairs.append((round(val,3),ki,kj))
  if val<0:fail.append([ki,kj,round(val,3)])
pairs.sort();report={'sampling_mm':.24,'pair_checked':len(pairs),'minimum_jacket_pair_bound_mm':pairs[0],'minimum_component_bound_mm':min(x['clearance_bound_mm'] for x in rows),'routes':rows,'flagged':fail};args.output.write_text(json.dumps(report,indent=1)+'\n')
print('FLAGS',fail,'MIN PAIR',pairs[0],flush=True)
if fail:
 raise ValueError(f'{len(fail)} internal harness clearance checks failed')
