"""Native assembled clearance screen with named positive and negative contacts."""
from pathlib import Path
import bpy,json,hashlib,sys
import numpy as np
from mathutils.bvhtree import BVHTree
from types import SimpleNamespace as S
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[2]))
from slide_path import local_mesh
from mathutils import Vector
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
cache={};fixed_cache={}
def geometry(o,g):
    e=o.evaluated_get(g);m=np.asarray(e.matrix_world)
    v,f=local_mesh(e,{} if o.type=='MESH' and o.data.shape_keys else cache)
    if len(v)==0:return None
    v=v@m[:3,:3].T+m[:3,3];return S(n=o.name,v=v,f=f,lo=v.min(0),hi=v.max(0),tree=None)
def hit(a,b):
    if not a or not b or np.any(a.lo>=b.hi-.0008) or np.any(b.lo>=a.hi-.0008):return False
    for k in (a,b):
        if k.tree is None:k.tree=BVHTree.FromPolygons(k.v,k.f,all_triangles=True)
    return bool(a.tree.overlap(b.tree))
s.frame_set(1)
new=[o for o in s.objects if o.type=='MESH' and (o.get('jaw_group') or o.get('jh1_finished_capture_finger'))]
other=[]
for o in s.objects:
    if o.type not in ('MESH','CURVE') or o in new:continue
    p=o.evaluated_get(bpy.context.evaluated_depsgraph_get());m=np.asarray(p.matrix_world);bb=np.asarray(p.bound_box)@m[:3,:3].T+m[:3,3];lo=bb.min(0);hi=bb.max(0)
    if all(lo<[-20,-2,225]) and all(hi>[-360,-198,110]):other.append(o)
    elif o.name.startswith(('Jaw •','Gripper •','Pickup |','Cassette |','Stored slide','Dock | heel','Dock | far','Dock | near','Y •','Lift •','Stage holder','Stage register','Dock motion')):other.append(o)
frames=list(range(1,313)) if '--full' in sys.argv else [1,27,55,83,89,110,127,130,134,135,136,137,138,145,164,181,188,189,190,191,195,196,222,235,248,280,290,292,295,296,297,298,312]
states={};contacts={};internal={}
slots=[int(sys.argv[sys.argv.index('--slot')+1])] if '--slot' in sys.argv else [4]
lift=bpy.data.objects['Magazine Z indexing carriage']
for slot in slots:
 for frame in frames:
    s.frame_set(frame);lift.location.z=(4-slot)*7.5;bpy.context.view_layer.update();g=bpy.context.evaluated_depsgraph_get()
    N=[geometry(o,g) for o in new];O=[geometry(o,g) for o in other]
    if slot!=4:
        dz=(4-slot)*7.5
        for b in O:
            if not b or not b.n.startswith(('Stored slide','Frosted label field','Label • scan bars','Neighbour ','Shelved ','Stage label quiet')):continue
            index=round(4+((b.lo[2]+b.hi[2])/2-dz-156)/7.5)
            if index==slot:b.v[:,2]+=dz;b.lo[2]+=dz;b.hi[2]+=dz
    for i,a in enumerate(N):
        for b in O:
            if hit(a,b):contacts.setdefault((a.n,b.n),[]).append(frame)
        for b in N[i+1:]:
            if hit(a,b):internal.setdefault((a.n,b.n),[]).append(frame)
    if frame in (1,55,130,136,164,188,189,190,191,195,196,292,295,296,297,298,312):states[str((slot,frame))]=[round(float(bpy.data.objects['JH | traveling lock datum'].location.x),4),round(float(bpy.data.objects['Slide jaw far'].location.y),4)]
def pack(d):return {a+' <> '+b:[min(fr),max(fr),len(fr)] for (a,b),fr in sorted(d.items())}
fn=Path(sys.argv[sys.argv.index('--out')+1]) if '--out' in sys.argv else P/'review/mesh-screen.json'
fn.write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),frame_count=len(frames),slots=slots,host_mesh_count=len(other),kit_mesh_count=len(new),states=states,source_intersections=pack(contacts),kit_intersections=pack(internal)),indent=2)+'\n')
print('JH SCREEN',len(other),len(contacts),len(internal),fn)
