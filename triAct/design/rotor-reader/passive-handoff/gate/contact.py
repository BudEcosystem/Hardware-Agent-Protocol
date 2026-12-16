"""Report native mesh contacts for the gang interlock against the full assembly."""
from pathlib import Path
import itertools,sys,json,hashlib
import numpy as np,bpy
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(P.parents[1]))
from slide_path import local_mesh
from mathutils import Matrix
def in_box(lo,hi):return np.all(lo<[-33,47,239]) and np.all(hi>[-358,-189,93])
def main():
 s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
 X=bpy.data.objects['Slide transfer X'];Y=bpy.data.objects['Slide transfer Y'];Z=bpy.data.objects['Magazine Z indexing carriage'];G=bpy.data.objects['Cassette • retaining comb']
 cache={};out={};states=[]
 poses=[(4,0,-112,h) for h in (0,.2,1.3,1.875,2.8,3.75)]
 poses+=[(4,dx,-112,h) for h in (0,3.75) for dx in (.25,.6,1.0,1.5,2.,2.7,3.4,3.75,5,6,8,10,18,46,94)]
 poses+=[(4,94,y,3.75) for y in (-100,-86,-72,-56,-40,-22,0)]
 poses+=[(i,0,-112,h) for i in (1,6) for h in (0,1.875,3.75)]+[(i,94,-112,0) for i in (1,6)]
 if '--quick' in sys.argv:poses=[poses[k] for k in (0,3,5,8,19,34,37,42,44,46,48,50)]
 for ix,(slot,dx,yy,h) in enumerate(poses):
  s.frame_set(130);X.location.x=-80-dx;Y.location.y=yy;Z.location.z=(4-slot)*7.5;G.location.z=h;bpy.data.objects['Slide jaw far'].location.y=2. if h==0 and dx>0 else 0.;bpy.data.objects['Slide jaw near'].location.y=-bpy.data.objects['Slide jaw far'].location.y;bpy.context.view_layer.update();g=bpy.context.evaluated_depsgraph_get()
  parts={};candidates={}
  for q in g.object_instances:
   e=q.object;o=e.original;m=np.asarray(q.matrix_world);n=o.name
   if o.hide_render or o.type not in ('MESH','CURVE') or 'backdrop' in n.lower() or n.startswith('Photo '):continue
   gb=o.get('gate_group','');bb=np.asarray(e.bound_box);pts=bb@m[:3,:3].T+m[:3,3];lo,hi=pts.min(0),pts.max(0)
   if not in_box(lo,hi):continue
   k=n,tuple(np.round(m[:3,3],3))
   if k in parts:continue
   parts[k]=dict(e=e,o=o,n=n,m=m,lo=lo,hi=hi,group=gb,b=None)
   if gb:candidates[k]=parts[k]
  def tree(t):
   if t['b'] is None:
    e=t['e'];v,f=local_mesh(e,{} if e.type=='MESH' and e.data.shape_keys else cache);m=t['m'];v=v@m[:3,:3].T+m[:3,3]
    t['b']=BVHTree.FromPolygons(v,f,all_triangles=True)
   return t['b']
  for k,a in candidates.items():
   for k2,b in parts.items():
    if k==k2 or (b['group'] and k2<k) or np.any(a['lo']>b['hi']+1e-5) or np.any(b['lo']>a['hi']+1e-5):continue
    if a['group']==b['group'] and ix!=0:continue
    if a['n'].startswith('Gate | S') and b['n'].startswith('Gate | S'):continue
    c=tree(a).overlap(tree(b));pair=' <> '.join(sorted([a['n'],b['n']]))
    if c:out.setdefault(pair,[]).append([ix,len(c)])
  states.append(dict(slot=slot,withdrawal=dx,transfer_y=yy,gate=h,count=len(parts),index=ix))
 dest=Path(sys.argv[sys.argv.index('--')+1]) if '--' in sys.argv else P/'review/gate-contacts.json'
 dest.write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),states=states,contacts=out),indent=2)+'\n')
main()
