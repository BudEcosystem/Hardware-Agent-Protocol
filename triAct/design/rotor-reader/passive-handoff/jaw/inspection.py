"""Read true evaluated instance transforms, service tools and explicit cut states."""
from pathlib import Path
import bpy, math, sys, hashlib,json, numpy as np
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parents[2]));from slide_path import local_mesh
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
states={};cache={};ops={};inst_ct=0
frames=[1,32,55,83,90,115,129,130,134,135,136,137,138,145,164,187,188,189,190,191,195,196,199,222,235,248,280,289,292,295,296,297,298,312]
probes=[('stage toe 1',(-72.2,-62.6,121.9),(-72.2,-62.6,137.0),1.3),('stage toe 2',(-72.2,-57.3,121.9),(-72.2,-57.3,137.0),1.3)]
def tr(o,m):
    v,f=local_mesh(o,{} if o.type=='MESH' and o.data.shape_keys else cache);v=v@m[:3,:3].T+m[:3,3]
    if not len(f):return None
    return [v,f,v.min(0),v.max(0),None]
def hit(a,b):
    if np.any(a[2]>b[3]-.0005) or np.any(b[2]>a[3]-.0005):return False
    for h in (a,b):
        if h[4] is None:h[4]=BVHTree.FromPolygons(h[0],h[1],all_triangles=True)
    return bool(a[4].overlap(b[4]))
def cylinder(a,b,r):
    a,b=np.array(a),np.array(b);axis=(b-a)/np.linalg.norm(b-a);p=np.cross(axis,[0,1,0]);p/=np.linalg.norm(p);q=np.cross(axis,p)
    vv=np.array([c+r*(p*math.cos(t)+q*math.sin(t)) for c in (a,b) for t in np.arange(48)*2*math.pi/48]);ff=[]
    for i in range(48):
        j=(i+1)%48;ff.extend([(i,j,48+i),(j,48+j,48+i)])
        if 1<=i<47:ff.extend([(0,i+1,i),(48,48+i,48+i+1)])
    return [vv,ff,vv.min(0),vv.max(0),None]
for fr in frames:
 s.frame_set(fr);g=bpy.context.evaluated_depsgraph_get()
 kit=[]
 for o in s.objects:
    if o.type=='MESH' and (o.get('jaw_group') or o.get('jh1_finished_capture_finger')):
        e=o.evaluated_get(g);kit.append((o.name,tr(e,np.asarray(e.matrix_world))))
 instances=[]
 for ins in g.object_instances:
    o=ins.object
    if not ins.is_instance or o.type not in ('CURVE','MESH','FONT') or o.hide_render:continue
    m=np.asarray(ins.matrix_world);v=np.asarray(o.bound_box)@m[:3,:3].T+m[:3,3]
    if np.any(v.max(0)<[-320,-190,118]) or np.any(v.min(0)>[-24,-5,209]):continue
    h=tr(o,m)
    if h:instances.append((o.name,h))
 inst_ct=max(inst_ct,len(instances))
 for a,h in kit:
    for b,j in instances:
        if hit(h,j):ops.setdefault(a+' <> '+b,[]).append(fr)
 if fr in (1,55,130,136,164,188,189,190,191,195,196,292,295,296,297,298,312):
    states[str(fr)]={n:round(float(bpy.data.objects[name].evaluated_get(g).location[k]),5) for n,name,k in [
        ('travel_bolt_dx','JH | traveling lock datum',0),('cassette_key_return','JH | cassette key return',0),('jaw_half_open_mm','Slide jaw far',1),('cassette_shutter_lift_mm','Cassette • retaining comb',2),('x','Slide transfer X',0),('y','Slide transfer Y',1),('stage_clip_travel_mm','Slide retainer flexure',1)]}
    states[str(fr)]['glass_lift_mm']=round(float(bpy.data.objects['Specimen slide on stage'].evaluated_get(g).delta_location.z),5)
 if fr==1:
    tool={}
    direct=[]
    for o in s.objects:
        if o.type not in ('MESH','CURVE'):continue
        e=o.evaluated_get(g);m=np.asarray(e.matrix_world);v=np.array(e.bound_box)@m[:3,:3].T+m[:3,3]
        if np.any(v.max(0)<[-75,-65,121]) or np.any(v.min(0)>[-69,-55,137]):continue
        z=tr(e,m)
        if z:direct.append((o.name,z))
    for n,aa,bb,r in probes:
        h=cylinder(aa,bb,r);tool[n]=sorted(set(m for m,j in direct+instances if hit(h,j)))
assert abs(states['195']['travel_bolt_dx']+2.95)<.0001 and states['195']['cassette_shutter_lift_mm']>3.74 and states['195']['jaw_half_open_mm']==0
assert states['164']['travel_bolt_dx']==0 and states['164']['jaw_half_open_mm']==2
assert 0<states['136']['jaw_half_open_mm']<2
assert not any(i.packed_file is None and i.filepath for i in bpy.data.images if i.source=='FILE' and i.users)
# Sever/remove the cassette in this disposable replay. Six cam peaks are
# indexed individually, then all seven in-between/absent cases sampled.
s.frame_set(195);kc=bpy.data.objects['JH | cassette key return'];zt=bpy.data.objects['Magazine Z indexing carriage']
index={}
for dz in (-15.,-11.25,-7.5,-3.75,0.,.25,3.75,7.5,11.25,15.,18.75,22.5):
 zt.location.z=dz;bpy.context.view_layer.update();gg=bpy.context.evaluated_depsgraph_get();index[str(dz)]=[round(float(kc.evaluated_get(gg).location.x),6),round(float(bpy.data.objects['JH | traveling lock datum'].evaluated_get(gg).location.x),6)]
kc['cassette_installed']=0.;kc.update_tag();bpy.context.view_layer.update();index['cassette absent']=[float(kc.evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x),float(bpy.data.objects['JH | traveling lock datum'].evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x)]
assert all(index[str(z)]==[0.,-2.95] for z in (-15.,-7.5,0.,7.5,15.,22.5))
assert index['cassette absent']==[4.,0.] and index['3.75']==[4.,0.]
(P/'review/cut-poses.json').write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),frames=frames,states=states,positive_shelf_or_absence=index,source_instance_count=inst_ct,instance_triangle_contacts=ops,lower_stage_tool_probe=tool),indent=2)+'\n')
