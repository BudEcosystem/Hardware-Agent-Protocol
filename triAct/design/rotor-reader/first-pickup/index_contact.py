"""Localize actual material contacts and the intentional inactive glass registration plane."""
from pathlib import Path
import hashlib,json,sys
import numpy as np,bpy
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parent
sys.path[:0]=[str(P),str(P.parents[1]),str(P.parents[1]/'magazine-travel')]
from slide_path import local_mesh
from index_check import box_intersects,check_sweep
def native(name,g):
 e=bpy.data.objects[name].evaluated_get(g);m=np.asarray(e.matrix_world);v,f=local_mesh(e,{})
 v=v@m[:3,:3].T+m[:3,3];return v,f
def dy(p,z):
 v,f=p;v=v+[0.,0.,z];return dict(v=v,f=f,lo=v.min(0),hi=v.max(0),tree=None)
def segments(a,b):
 # Project finite edges onto the opposite finite triangle (coplanar edge is
 # counted separately by the BVH). Accuracy here is only for localizing cuts.
 p=a;q=b;e1=q[1]-q[0];e2=q[2]-q[0];out=[]
 for k in range(3):
  d=p[(k+1)%3]-p[k];h=np.cross(d,e2);det=np.dot(e1,h)
  if abs(det)<1e-12:continue
  sep=p[k]-q[0];u=np.dot(sep,h)/det;rr=np.cross(sep,e1);v=np.dot(d,rr)/det;t=np.dot(e2,rr)/det
  if min(t,u,v,1-u-v,1-t)>=-1e-8:out.append(p[k]+d*t)
 return out
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(164);g=bpy.context.evaluated_depsgraph_get()
name='Pickup | FP01 fixed channel with two keeper tines';fy=native(name,g);q=dy(fy,0);q['tree']=BVHTree.FromPolygons(q['v'],q['f'],all_triangles=True)
rack=native('Cassette | printable shell',g);out=[]
for z in np.linspace(-15,22.5,151):
 a=dy(rack,z);b=q
 a['tree']=BVHTree.FromPolygons(a['v'],a['f'],all_triangles=True)
 pair=a['tree'].overlap(b['tree'])
 pts=[]
 for i,j in pair:
  aa,bb=a['v'][a['f'][i]],b['v'][b['f'][j]];pts.extend(segments(aa,bb));pts.extend(segments(bb,aa))
 if pair:out.append(dict(index_z=z,triangles=len(pair),points=len(pts),intersection_bbox=[np.round(np.min(pts,axis=0),4).tolist(),np.round(np.max(pts,axis=0),4).tolist()] if pts else []))
stock=[]
for n in [o.name for o in bpy.data.objects if o.name.startswith('Stored slide')]:
 v,f=native(n,g);r=dy((v+[.001,0,0],f),0)
 stock.append([n,check_sweep(r,q,-15,22.5) if box_intersects(r,q,-15,22.5) else None])
cert={}
for x in (0.,-.001,-.040):
 v,f=rack;r=dy((v+[x,0,0],f),0)
 def intersects(lo,hi):
  return box_intersects(r,q,lo,hi) and bool(check_sweep(r,q,lo,hi))
 spans=[]
 for lo in np.arange(-15,22.5,.25):
  hi=float(lo+.25)
  if intersects(float(lo),hi):spans.append([float(lo),hi])
 cert[str(x)]=spans
(P/'review/index-contact.json').write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),rack_against_keeper=out,continuous_shell_x_shift_to_occupied_index_intervals=cert,inactive_glass_shifted_in_by_0p001=stock),indent=2)+'\n')
