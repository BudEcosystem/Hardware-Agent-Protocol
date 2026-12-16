"""Continuous translational extraction, donor geometry, vents, registration and access."""
import hashlib,importlib.util,json,math
from collections import defaultdict
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

P=Path(__file__).resolve().parent;D=P.parent
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
ext=load("case_ext",D/"loader-umbilical/verify.py");dry=ext.dry
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
src=D/"loader-cable-guide/review/Guided-field-workstation.blend";native=Path(bpy.data.filepath)
s=bpy.context.scene;s.frame_set(1)
assert sha(src)==s.collection["Loader cover parent SHA256"]
ctrl=bpy.data.objects["Cover | service travel"]
obj=bpy.data.objects["Cover | vented lift-off shell"]
driver_nodes=[]
for u in (0.,.5,1.,1.5,2.,2.5,3.):
    ctrl["Removal stage"]=u;ctrl.update_tag();bpy.context.view_layer.update()
    xyz=np.array(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation)
    expected=np.array([-240,74+35*np.clip(u-1,0,1),100+56*np.clip(u,0,1)+129*np.clip(u-2,0,1)])
    assert np.allclose(xyz,expected,atol=.0001),(u,xyz,expected)
    driver_nodes.append([u,*xyz.tolist()])
ctrl["Removal stage"]=0.;ctrl.update_tag();bpy.context.view_layer.update()
parts=dry.gathered();shell=next(q for q in parts if q["name"]=="Cover | vented lift-off shell")
others=[q for q in parts if q is not shell]
for p in others:p["motion"]=dry.envelope(p)
tree=lambda v,f:BVHTree.FromPolygons(v.tolist(),f.tolist(),all_triangles=True)
def boxpart(name,B):
    a,b=B;v=np.array([[x,y,z] for x in (a[0],b[0]) for y in (a[1],b[1]) for z in (a[2],b[2])])
    f=np.array([[0,1,3],[0,3,2],[4,6,7],[4,7,5],[0,4,5],[0,5,1],[2,3,7],[2,7,6],[0,2,6],[0,6,4],[1,5,7],[1,7,3]])
    return dict(name=name,v=v,f=f,lo=a,hi=b,tree=None)
def bbox(v):return np.array([v.min(0),v.max(0)])
def between(v,a,b):return np.all((v>=a-.00002)&(v<=b+.00002),axis=1)
def probe(points,r):
    v=dry.tree(shell);d=min(v.find_nearest(x)[3] for x in points)
    inc=float(np.linalg.norm(np.diff(points,axis=0),axis=1).max())
    return float(d-r-inc/2)
def line(a,b,steps=250):return np.linspace(a,b,steps)
def digest_mesh(parts):
    d=defaultdict(list)
    for q in parts:
        h=hashlib.sha256(np.round(q["v"],4).astype("<f4").tobytes());h.update(q["f"].astype("<i4").tobytes());d[q["name"]].append(h.hexdigest())
    return {n:sorted(v) for n,v in d.items()}
def overall(items):
    return np.array([np.min([p["lo"] for p in items],axis=0),np.max([p["hi"] for p in items],axis=0)])
fixed=[]
for q in others:
    box,mv=q["motion"];group=ext.locate(q)
    if group in ("Hub male plug","Tray female plug"):
        delta=16*ext.N[q["original"]["end"]];box[0]+=np.minimum(delta,0);box[1]+=np.maximum(delta,0);mv=True
    elif q["reader"]:
        box[1,2]+=18;mv=True
    fixed.append(boxpart(q["name"]+" [travel]",box) if mv else q)
# For any moving triangle/static triangle, its first contact is vertex/face or
# edge/edge. Test both vertex rays and the closed parallelogram swept by every
# moving edge. All containments are preceded by such a boundary encounter.
def sweep(a,b):
    V=shell["v"]+a;F=shell["f"];d=np.asarray(b)-a;L=np.linalg.norm(d);unit=d/L
    lo=np.minimum(V.min(0),V.min(0)+d);hi=np.maximum(V.max(0),V.max(0)+d)
    start=tree(V,F)
    edges=np.unique(np.sort(np.concatenate((F[:,[0,1]],F[:,[1,2]],F[:,[2,0]])),axis=1),axis=0)
    u,v=edges.T;nv=len(V);faces=np.vstack([F,F+nv,np.column_stack((u,v,v+nv)),np.column_stack((u,v+nv,u+nv))])
    side=tree(np.vstack((V,V+d)),faces);pairs=[];candidates=0
    for q in fixed:
        if dry.gap((lo,hi),(q["lo"],q["hi"]))>.00001:continue
        candidates+=1;qb=dry.tree(q)
        contacts=side.overlap(qb)
        if contacts:pairs.append([q["name"],"edge sweep / endpoint"]);continue
        near=q["v"][between(q["v"],lo,hi)]
        if any(start.ray_cast(x,-unit,L)[3] is not None for x in near):
            pairs.append([q["name"],"fixed vertex vs moving face"]);continue
        near=V[between(V,q["lo"]-np.maximum(d,0),q["hi"]-np.minimum(d,0))]
        if any(qb.ray_cast(x,unit,L)[3] is not None for x in near):
            pairs.append([q["name"],"moving vertex vs fixed face"])
    return dict(start_offset_mm=a.tolist(),end_offset_mm=b.tolist(),broad_phase_candidates=candidates,collisions=pairs)

seat=[q["name"] for q in others if ext.intersect(shell,q)]
assert seat==["Service deck"],seat
tree_shell=dry.tree(shell)
geo=json.loads((P/"review/geometry.json").read_text())
caps=[q for q in others if q["name"].startswith("M3 head") and len(q["original"].users_collection) and q["original"].get("tray_kind")=="fastener"]
assert len(caps)==4
register=[]
for x,y in geo["foot_centres_mm"]:
    cap=min(caps,key=lambda q:np.linalg.norm((q["lo"][:2]+q["hi"][:2])/2-[x,y]))
    rc=np.linalg.norm(cap["v"][:,:2]-[x,y],axis=1).max()
    wall=min(tree_shell.ray_cast((x,y,37.1),(math.cos(a),math.sin(a),0),6)[3] for a in np.linspace(.004,math.tau+.004,180,endpoint=False))
    roof=tree_shell.ray_cast((x,y,36.05),(0,0,1),4)[0].z
    register.append([x,y,wall-rc,roof-cap["hi"][2]])
assert all(q[2]>.43 and q[3]>.80 for q in register)
# At z36 the lid only intersects the flat deck at these four annular landing faces.
floor=shell["v"][shell["f"]].min(1)[:,2]<36.001
tri=shell["v"][shell["f"][floor]];flat=tri[(np.max(tri[:,:,2],axis=1)<36.001)]
areas=np.linalg.norm(np.cross(flat[:,1]-flat[:,0],flat[:,2]-flat[:,0]),axis=1)/2
c=flat.mean(1)[:,:2]
pad_area=[]
for x,y in geo["foot_centres_mm"]:pad_area.append(float(areas[np.linalg.norm(c-[x,y],axis=1)<5.0].sum()))
assert abs(sum(pad_area)-areas.sum())<.01 and min(pad_area)>30
# Check that the right front slot actually allows extra longitudinal error.
def radial_probe(x,y,a):
    return tree_shell.ray_cast((x,y,37.15),(math.cos(a),math.sin(a),0),12)[3]
front_right_x=radial_probe(-142.,-11.,.004)-2.65
front_right_y=radial_probe(-142.,-11.,math.pi/2+.004)-2.65
assert front_right_x>.85 and .44<front_right_y<.50 and min(r[2] for r in register[2:])>.95
three=[np.array(v,dtype=float) for v in ((0,0,.01),(0,0,56),(0,35,56),(0,35,185))]
legs=[sweep(a,b) for a,b in zip(three,three[1:])]
print("LEGS",legs,flush=True)
assert not any(l["collisions"] for l in legs),legs
# This negative test intentionally engages all four cap risers while the cover is down.
neg=dict(shell,v=shell["v"]+np.array([1.2,0,0]),lo=shell["lo"]+[1.2,0,0],hi=shell["hi"]+[1.2,0,0],tree=None)
bad=[q["name"] for q in caps if ext.intersect(neg,q)];assert len(bad)==4,bad
# True through-apertures in the actual saved mesh, including both side finger grips.
vents=[]
for x,y0,n in ((-294.,42.,11),(-198.,81.,9)):
    for i in range(n):
        y=y0+(i-(n-1)/2)*7.5
        assert tree_shell.ray_cast((x,y,103),(0,0,-1),8)[3] is None
        vents.append((x,y))
for x,u in ((-351,1),(-128,-1)):
    for y,z in [(15.,49.5),(55.,49.5),(138.,49.5),(98.,64.)]:
        assert tree_shell.ray_cast((x,y,z),(u,0,0),12)[3] is None
# Check what is available to the operator beside the existing left coarse wheel.
left=min([q for q in others if q["name"]=="Handwheel • dished face"],key=lambda q:abs(q["lo"][0]+118.3))
axis_y,axis_z=((left["lo"]+left["hi"])/2)[1:]
xf=left["lo"][0]-8
side=probe(line([xf-80,axis_y,axis_z+18],[xf,axis_y,axis_z+18]),8)
roll=probe(np.array([[xf,axis_y+18*math.cos(a),axis_z+18*math.sin(a)] for a in np.linspace(math.pi/4,3*math.pi/4,181)]),8)
# Front-side specimen envelope and existing 12 mm cassette extraction stay clear.
moving=[q for q in others if q["motion"][1]]
seatbox=(shell["lo"],shell["hi"])
move_gap=min((dry.gap(seatbox,q["motion"][0]),q["name"]) for q in moving)
assert min(side,roll,move_gap[0])>0,(side,roll,move_gap)
# Measure access to existing oculars and normal right fine-focus handwheel using
# the same dimensions as the original manual access study against the new shell.
graph=bpy.context.evaluated_depsgraph_get()
from mathutils import Vector
fine=next(i.matrix_world.copy() for i in graph.object_instances if i.object.name=="Focus • fine")
fine_gap=probe(np.asarray([fine@Vector((0,18,z)) for z in np.linspace(61.32,141.32,240)]),8)
eyegaps=[]
for inst in graph.object_instances:
    q=inst.object
    if not q.name.startswith("Coated eye lens"):continue
    M=inst.matrix_world;axis=M.to_3x3().col[2].normalized();face=M@Vector((0,0,max(v.co.z for v in q.data.vertices)))
    eyegaps.append(probe(np.asarray([face+axis*d for d in np.linspace(12,92,200)]),18))
assert len(eyegaps)==2 and min(fine_gap,*eyegaps)>5
# External service-jacket shape only shifts left of x=-425; the remainder is
# fixed except for a shortened hub straight at x358. Stationary jacket is included in CCD.
assert shell["lo"][0]>-425 and shell["hi"][0]<358-20
glandgap={}
for g in ("Hub male plug","Tray female plug"):
    glandgap[g]=min(dry.gap(seatbox,(p["lo"],p["hi"])) for q,p in zip(others,fixed) if ext.locate(q)==g)
assert min(glandgap.values())>20
# Compare the actually reopened, entire seated workstation and conditioned optical frame.
s.frame_set(350);seated=dry.gathered();after=digest_mesh(seated);full=overall(seated)
station=dry.imported("lid_sight",dry.READER/"fit.py");station.col=bpy.data.collections["Fixed slide identity station"]
count,clash,occluders=station.measure(s,bpy.data.objects["Stage UID mark"],True)
assert not clash and not occluders,(clash,occluders)
camera=np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world).copy()
bpy.ops.wm.open_mainfile(filepath=str(src));bpy.context.scene.frame_set(350);old=dry.gathered();before=digest_mesh(old)
assert set(after)-set(before)=={shell["name"]} and not set(before)-set(after)
changed=[n for n in before if after[n]!=before[n]];assert not changed,changed
assert np.array_equal(camera,np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world))
assert np.array_equal(full,overall(old))
report=dict(source_sha256=sha(src),covered_sha256=sha(native),stl_sha256=sha(P/"print/loader-cover.stl"),passed=True,
            source_instances_retained=sum(map(len,before.values())),changed_original_sources=changed,
            geometric_dimensions_mm=(full[1]-full[0]).tolist(),shell_bounds_mm=[shell["lo"].tolist(),shell["hi"].tolist()],
            stationary_contacts=seat,four_landing_areas_mm2=pad_area,foot_xy_radial_head_room_axial_head_room_mm=register,
            front_right_slot_X_Y_head_clearance_mm=[front_right_x,front_right_y],lateral_offset_control_mm=1.2,blocked_caps=bad,continuous_removal_legs=legs,service_control_stage_and_world_xyz=driver_nodes,
            moving_parts_to_installed_cover_lower_bound_mm=move_gap,rigid_plugs_swept_min_seated_cover_gaps_mm=glandgap,
            upper_left_coarse_80mm_approach_mm=side,left_coarse_upper_90deg_roll_mm=roll,
            established_right_fine_axial_approach_mm=fine_gap,ocular_approach_mm=eyegaps,
            roof_through_samples=len(vents),side_through_samples=8,seated_camera_instances=count,seated_occluders=occluders)
(P/"review/fit.json").write_text(json.dumps(report,indent=2)+"\n")
print("COVER CHECK",report,flush=True)
