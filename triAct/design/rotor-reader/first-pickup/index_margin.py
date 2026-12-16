"""Independent continuous index SAT on actual triangles, including bounded simultaneous XY error."""
from pathlib import Path
import hashlib,json,sys
import numpy as np,bpy
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]))
from slide_path import local_mesh

def native(o,g):
 e=o.evaluated_get(g);m=np.asarray(e.matrix_world);v,f=local_mesh(e,{})
 v=v@m[:3,:3].T+m[:3,3]
 return v[f]
def contact(a,b,ex,ey):
 # Minkowski sum of a triangle and a full 3D translation box is convex.
 # Candidate normals are all faces of this sum and of the fixed triangle,
 # and all cross products of edges of the two polytopes. Extra directions
 # also provide valid separating planes. Dot products use double precision.
 half=np.array([ex,ey,18.75]);ctr=np.array([0.,0.,3.75])
 a=a+ctr;alo=a.min(1)-half;ahi=a.max(1)+half;total=0;hits=0;first=None;test=np.eye(3)
 for k,q in enumerate(b):
  ix=np.flatnonzero(np.all(ahi>=q.min(0)-2.e-8,axis=1)&np.all(alo<=q.max(0)+2.e-8,axis=1))
  if not len(ix):continue
  total+=len(ix);v=a[ix];ve=np.roll(v,-1,axis=1)-v;qe=np.roll(q,-1,axis=0)-q
  normal=np.cross(qe[0],qe[1]);axes=[np.cross(ve[:,0],ve[:,1]),np.broadcast_to(normal,(len(v),3))]
  for axis in test:
   axes.append(np.broadcast_to(axis,(len(v),3)))
   axes.extend(np.broadcast_to(np.cross(axis,e),(len(v),3)) for e in qe)
  for j in range(3):
   axes.extend(np.cross(ve[:,j],axis) for axis in [*test,*qe])
  dirs=np.stack(axes,axis=1)
  length=np.linalg.norm(dirs,axis=2)
  dirs=dirs/np.where(length>1.e-12,length,1.)[:,:,None]
  pa=np.einsum('ntc,nkc->nkt',v,dirs);pb=np.einsum('tc,nkc->nkt',q,dirs);r=np.abs(dirs)@half
  separated=(pa.min(2)-r>pb.max(2)+1.e-8)|(pb.min(2)>pa.max(2)+r+1.e-8)
  remaining=np.flatnonzero(~np.any(separated,axis=1))
  if len(remaining):
   hits+=len(remaining)
   if first is None:first=[int(ix[remaining[0]]),k]
 return dict(per_axis_xy_error_mm=[ex,ey],tested_triangle_pairs=total,overlapping_triangle_prisms=hits,first_pair=first)
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(164);g=bpy.context.evaluated_depsgraph_get()
a=native(bpy.data.objects['Cassette | printable shell'],g);b=native(bpy.data.objects['Pickup | FP01 fixed channel with two keeper tines'],g)
result=[contact(a,b,e,e) for e in (0.,.04,.10,.20,.30,.5,1.)]
# Two planar triangles in parallel horizontal planes, approached by our
# continuous vertical sweep; translate in X by 2 mm for a disjoint control.
t=np.array([[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]]]);base=t+np.array([0.,0.,10.])
positive=contact(t,base,0,0); negative=contact(t,base+[2.,0,0],0,0)
assert positive['overlapping_triangle_prisms']==1 and negative['overlapping_triangle_prisms']==0
(P/'review/index-margin.json').write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),fixed='welded keeper',moving='actual filled cassette shell surface mesh',z_interval=[-15,22.5],tests=result,positive_control=positive,negative_control=negative,precision='64-bit separating planes; uncertainty box inflates each translated triangle over every continuous XYZ offset. The filled cassette shell and the welded keeper begin externally separated. Intended loose-slide registration has its own check.'),indent=2)+'\n')
