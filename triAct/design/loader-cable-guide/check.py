"""Inspect the reopened full assembly and a continuous two-ended service family."""
from collections import defaultdict
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

P = Path(__file__).resolve().parent
D = P.parent
sys.path.insert(0,str(P))
import route as rt

def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

ext=module("guide_ext",D/"loader-umbilical/verify.py")
dry=ext.dry
stand=module("guide_hd44",D/"stand-umbilical/layout.py")
source=D/"field-workstation/review/Field-workstation.blend"
native=Path(bpy.data.filepath)
JACKET="EXT LAPP 0031322 · jacket"
SHOE="Rear guide | lift-out radius shoe"

def gapbox(points, box):
    return np.linalg.norm(np.maximum(np.maximum(box[0]-points,points-box[1]),0),axis=1)

def evidence(parts):
    grouped=defaultdict(list)
    for p in parts:
        h=hashlib.sha256()
        h.update(np.round(p["v"],4).astype("<f4").tobytes());h.update(p["f"].astype("<i4").tobytes())
        grouped[p["name"]].append(h.hexdigest())
    return {k:sorted(v) for k,v in grouped.items()}

def bounds(parts):
    return np.array([np.min([p["lo"] for p in parts],axis=0),np.max([p["hi"] for p in parts],axis=0)])

def region_min(obs, points, minus, limit=95.):
    # Shape partition: on the right, service only removes a portion of the hub's
    # straight entry. All moving left-hand profiles translate purely in -X by
    # <=16 mm. A longest segment half-chord allowance covers between sample points.
    out=[]
    for left,mask,dx in ((False,points[:,0]>-429,0),(True,points[:,0]<-425,16)):
        near,who=ext.cable_metric(obs,points[mask],limit)
        out.append((near-minus-dx,who,"floating left hairpin" if left else "fixed bow / hub"))
    return min(out)

def conservative_bend(h,t):
    p,ss,k,hub,mid,tray=rt.path(theta,h,t,step=.2,stations=True)
    m=(ss[:-1]+ss[1:])/2
    def d2(x):
        x=np.clip(x,0,1);return 60*x*(1-x)*(1-2*x)
    d=-((rt.HUB[2]-rt.LOW_Z)/485**2)*d2((m-hub)/485)
    d-=((rt.TRAY[2]-rt.LOW_Z)/220**2)*d2((tray-m)/220)
    d-=rt.GUIDE_LIFT/135**2*d2((abs(m-mid)-38)/135)
    # All quintic eases are C² and bound |d³z/ds³| by 60*height/length³.
    jerk=60*((rt.HUB[2]-rt.LOW_Z)/485**3+(rt.TRAY[2]-rt.LOW_Z)/220**3+rt.GUIDE_LIFT/135**3)
    curvature=np.hypot(k,abs(d)+jerk*np.diff(ss)/2)
    return float(1/curvature.max()-rt.OD/2),float(rt.length(p))

def surface_cover(p, spacing=.45):
    # Triangulate each face into a barycentric grid. Any point lies within
    # spacing of a grid node because both small triangles have edges <=spacing.
    out=[]
    for tri in p["v"][p["f"]]:
        n=max(1,math.ceil(max(np.linalg.norm(tri-np.roll(tri,1,axis=0),axis=1))/spacing))
        for j in range(n+1):
            a=np.arange(n+1-j)[:,None]/n
            out.append(tri[0]+(tri[1]-tri[0])*a+(tri[2]-tri[0])*j/n)
    return np.unique(np.vstack(out).round(7),axis=0)

s=bpy.context.scene;s.frame_set(1)
assert sha(source)==s.collection["Rear guide parent SHA256"]
parts=dry.gathered();by={p["name"]:p for p in parts}
shoe,cable=by[SHOE],by[JACKET]
for p in parts: p["motion"]=dry.envelope(p);p["group"]=ext.locate(p)
theta=rt.angle()
coords=np.array([v.co[:3] for v in cable["original"].data.splines[0].points])
assert np.max(abs(coords-rt.path(theta,step=.65)))<.0001
assert abs(cable["original"].data.bevel_depth-rt.OD/2)<.0001
p=rt.path(theta,step=.30);segmax=np.max(np.linalg.norm(np.diff(p,axis=0),axis=1));minus=rt.OD/2+segmax/2
obstacles=[o for o in parts if o["name"] not in (SHOE,JACKET)
           and o["group"] not in ("Hub male plug","Tray female plug")]
host_gap=region_min(obstacles,p,minus)
moving_gap=region_min([q for q in obstacles if q["motion"][1]],p,minus,600.)
assert host_gap[0]>1 and moving_gap[0]>5,(host_gap,moving_gap)
# Guide to static and continuously swept installed geometry. For overlapping boxes
# refine the one close fixed loom using the full triangulated shoe surface.
cover=None;shoe_gap=[999,None]
for q in parts:
    if q["name"] in (SHOE,JACKET):continue
    box,moving=q["motion"]
    g=dry.gap((shoe["lo"],shoe["hi"]),box)
    if g<3:
        assert not moving and not ext.intersect(shoe,q),q["name"]
        if cover is None:cover=surface_cover(shoe)
        tree=dry.tree(q);g=min(tree.find_nearest(v)[3] for v in cover)-.4501
    if g<shoe_gap[0]:shoe_gap=[g,q["name"]]
assert shoe_gap[0]>1,shoe_gap
# Continuous service gap to stand umbilical, including the moving cubic’s full
# convex hull and all hood/insert positions during its 22 mm captive pull.
v=np.vstack([stand.polygon(d,a,b) for d in (0,stand.STROKE) for a in (67.817,101.281) for b in (30,105)])
hd_box=np.array([v.min(0)-stand.OD/2,v.max(0)+stand.OD/2]);hd=(999,None)
for q in parts:
    if not q["name"].startswith("Stand lead | "):continue
    box=np.array([q["lo"],q["hi"]]);box[1,1]+=stand.STROKE
    if "exposed jacket" in q["name"]:box=hd_box
    near=min(np.min(gapbox(p[p[:,0]>-429],box))-minus,np.min(gapbox(p[p[:,0]<-425],box))-minus-16)
    hd=min(hd,(near,q["name"]))
assert hd[0]>1,hd
# Whole-turret sweep and detector-leaf travel, independent of the commanded angle.
axis=np.array([0,-.42,.9075]);axis/=np.linalg.norm(axis);ctr=np.array([0.,-14.,218.])
rot_gap=999
for q in parts:
    group=q["original"].get("objective_group","")
    if not group:continue
    box=np.array([q["lo"],q["hi"]])
    if group.startswith("barrel"):
        u=q["v"]-ctr;t=u@axis;r=np.linalg.norm(u-np.outer(t,axis),axis=1)
        b=ctr+np.outer(t,axis);delta=np.outer(r,np.sqrt(1-axis*axis));box=np.array([(b-delta).min(0),(b+delta).max(0)])
    if group in ("follower","spring"):
        offsets=np.outer([-1.45,1.65],np.cross(axis,[1,0,0]));box[0]+=offsets.min(0);box[1]+=offsets.max(0)
    rot_gap=min(rot_gap,dry.gap(box,(shoe["lo"],shoe["hi"])),np.min(gapbox(p[p[:,0]>-429],box))-minus,
                np.min(gapbox(p[p[:,0]<-425],box))-minus-16)
assert rot_gap>3
# Seated tray/hub plug seals, CAD mesh boundaries and straight 0..16 mm pull.
mates=sorted(q["name"] for q in parts if q["name"]!=JACKET and ext.intersect(cable,q))
assert mates==["EXT Hub cable seal","EXT Tray cable seal"],mates
pull={}
for end,group,start in (("Hub","Hub male plug",rt.HUB),("Tray","Tray female plug",rt.TRAY)):
    vv=np.vstack([q["v"] for q in parts if q["group"]==group])
    plane=np.asarray(start);n=ext.N[end];terminal=float(np.max((vv-plane)@n))
    assert abs(terminal)<.001
    swept=np.array([np.minimum(vv.min(0),vv.min(0)+16*n),np.maximum(vv.max(0),vv.max(0)+16*n)])
    g=dry.gap(swept,(shoe["lo"],shoe["hi"]))
    assert g>100
    pull[end]=dict(rigid_body_to_shoe_mm=g,farthest_plug_projection_past_gland_mm=terminal)
# The cable passing through the shoe is fixed in space at every operating pull.
# Its entire lateral cross-section can be lifted vertically past the lip.
pp,ss,ks,hub,bottom,tray=rt.path(theta,step=.075,stations=True)
held=pp[abs(ss-bottom)<41];assert np.ptp(held[:,2])<.02
tree=dry.tree(shoe)
floor=min(tree.find_nearest(q)[3] for q in held)-rt.OD/2-.038
assert floor>.1,floor
# Axial length is unchanged because the added hairpin straights total h+t,
# exactly offsetting the shorter entry sections. All vertical eases lie on
# constant-length regions (hub, shoe, hairpin) or their horizontal continuations.
measures=[]
for h in (0,4,8,12,16):
    for t in (0,4,8,12,16):
        pos=rt.path(theta,h,t,step=.6);a,b=np.diff(pos[:2],axis=0)[0],np.diff(pos[-2:],axis=0)[0]
        assert np.allclose(pos[0],np.array(rt.HUB)+ext.N["Hub"]*h,atol=1e-6)
        assert np.allclose(pos[-1],np.array(rt.TRAY)+ext.N["Tray"]*t,atol=1e-6)
        assert np.allclose(a/np.linalg.norm(a),ext.N["Hub"]) and np.allclose(b/np.linalg.norm(b),-ext.N["Tray"])
        rho,length=conservative_bend(h,t);measures.append([float(h),float(t),rho,length])
bmin=min(i[2] for i in measures);lengths=[i[3] for i in measures]
assert bmin>=15*rt.OD and max(abs(v-rt.TARGET) for v in lengths)<.003
lift=999
for height in np.arange(0,14.001,.20):
    lift=min(lift,min(tree.find_nearest(q+[0,0,height])[3] for q in held))
lift-=rt.OD/2+.038+.101
assert lift>.02,lift
# An enclosure-safe layout drawn tighter at the rear is a real interference control.
rear=rt.REAR;rt.REAR=rear-4
neg=rt.path(rt.angle(),step=.30);negdist,negname=ext.cable_metric(obstacles,neg,20)
rt.REAR=rear
assert negdist<rt.OD/2,(negdist,negname)
# Compare original solids at the seated frame in their actual world positions.
s.frame_set(350);seated=dry.gathered();after=evidence(seated);env=bounds(seated)
render_camera=np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world).copy()
scene_name=s.name
obj_check=dry.imported("sight",dry.READER/"fit.py");obj_check.col=bpy.data.collections["Fixed slide identity station"]
count,clashes,occluders=obj_check.measure(s,bpy.data.objects["Stage UID mark"],True)
assert not clashes and not occluders,(clashes,occluders)
swept=env.copy();swept[0,0]=min(env[0,0],rt.LEFT-16-rt.OD/2)
bpy.ops.wm.open_mainfile(filepath=str(source));bpy.context.scene.frame_set(350)
prior=dry.gathered();before=evidence(prior);bb=bounds(prior)
assert not set(before)-set(after) and set(after)-set(before)=={SHOE}
changed=[n for n in before if before[n]!=after[n]];assert changed==[JACKET],changed
assert np.array_equal(render_camera,np.asarray(bpy.data.objects["Camera | Slide label"].matrix_world))
baseline=module("original_lead",D/"loader-umbilical/layout.py")
service_points=baseline.route(16,16)
old_both=np.array([min(bb[0,0],service_points[:,0].min()-rt.OD/2),bb[0,1],
                   bb[1,0],max(bb[1,1],service_points[:,1].max()+rt.OD/2)])
report=dict(source_XY_envelope_both_pulls_mm=(old_both[2:]-old_both[:2]).tolist(),native_sha256=sha(native),source_sha256=sha(source),scene=scene_name,
            existing_visible_evaluated_instances=sum(map(len,before.values())),only_changed_original=changed,
            added_visible_parts=[SHOE],dimensions_rest_mm=(env[1]-env[0]).tolist(),
            source_dimensions_rest_mm=(bb[1]-bb[0]).tolist(),bounds_rest_mm=env.tolist(),
            complete_XY_envelope_both_pulls_mm=(swept[1]-swept[0])[:2].tolist(),
            planar_area_saved_percent=100*(1-np.prod((env[1]-env[0])[:2])/np.prod((bb[1]-bb[0])[:2])),
            min_continuous_jacket_to_host_mm=host_gap,min_continuous_jacket_to_moving_host_mm=moving_gap,
            min_shoe_to_host_mm=shoe_gap,min_cable_to_swept_HD44_mm=hd,
            min_shoe_or_jacket_to_full_turret_sweep_mm=rot_gap,
            declared_mesh_contact=mates,guide_floor_or_side_clearance_lower_bound_mm=floor,
            guide_vertical_extraction_clearance_lower_bound_mm=lift,guide_vertical_extraction_mm=14,
            required_occasional_flex_inside_radius_mm=15*rt.OD,continuous_inside_radius_bound_mm=bmin,
            jacket_nominal_OD_mm=rt.OD,jacket_bench_clearance_nominal_mm=rt.LOW_Z-rt.OD/2,
            jacket_length_range_mm=[min(lengths),max(lengths)],service_h_t_radius_length_grid_mm=measures,
            each_end_independent_stroke_mm=[0,16],rigid_ends=pull,
            unmodified_gland_to_first_bend_worst_case_mm={"hub":rt.REAR-rt.R_HUB-rt.HUB[1]-16,
                                                        "loader":rt.TRAY[0]-rt.LEFT-rt.R_LOADER-8},
            guide_datum_xy_mm=[rt.CENTRE,rt.bottom_y(theta)],negative_4mm_tighter_rear={"jacket_overlap_mm":rt.OD/2-negdist,"with":negname},
            seated_camera={"visible_instances":count,"occluders":occluders,"stationary_camera_transform_unchanged":True},
            passed=True)
(P/"review/fit.json").write_text(json.dumps(report,indent=2)+"\n")
print("GUIDE COMPLETE",host_gap,shoe_gap,hd,bmin,report["dimensions_rest_mm"],flush=True)
