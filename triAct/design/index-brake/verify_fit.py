"""Reopen the integrated brake study, sweep the rack and dog, and verify the two air windows."""
import hashlib
import json
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'magazine-travel'))
from index_check import tree, box_intersects, check_sweep
import slide_path

scene=bpy.context.scene
coll=bpy.data.collections['Index brake • load-side cassette arrestor']
dog=bpy.data.objects['Brake | dog stroke in +X']
lift=bpy.data.objects['Magazine Z indexing carriage']
scene.frame_set(164)
BASE=np.array([[-52.,-188.,-.01],[45.,-107.,154.]])
D=.025
def fmt(x):return round(float(x),5)
def snapshot():
    dg=bpy.context.evaluated_depsgraph_get();cache={};ret=[];seen=set()
    for item in dg.object_instances:
        ob=item.object
        if ob.hide_render or ob.type not in ('MESH','FONT','CURVE'):continue
        m=np.asarray(item.matrix_world);key=(ob.original.as_pointer(),m.tobytes())
        if key in seen:continue
        seen.add(key);bb=np.array(ob.bound_box)@m[:3,:3].T+m[:3,3]
        if np.any(BT(bb.min(0),bb.max(0),BASE[0],BASE[1]) < 0): continue
        if ob.original.name.startswith(('Studio','Label • scan')) or ob.original.name=='Desk':continue
        v,f=slide_path.local_mesh(ob,cache)
        if not len(f):continue
        v=v@m[:3,:3].T+m[:3,3];f=np.array(f)
        if len(set(ob.original.users_collection)&{coll}):g=ob.original.get('classification')
        else:
            parents={o.name for o in slide_path.hierarchy(ob.original)}
            g='hostlift' if lift.name in parents or 'Specimen slide on stage' in parents else 'host'
        ret.append(dict(name=ob.name,g=g,v=v,f=f,lo=v.min(0),hi=v.max(0),tree=None))
    return ret
def BT(lo,hi,l,h):return np.minimum(hi,h)-np.maximum(lo,l)
def copy_axis(p,shift,axis):
    v=(p['v']+np.array(shift))[:,axis]
    return {**p,'v':v,'lo':v.min(0),'hi':v.max(0),'tree':None}
def sweep(parts,moving,others,low,high,axis):
    ma=[copy_axis(p,(0,0,0),axis) for p in moving];sta=[copy_axis(p,(0,0,0),axis) for p in others]
    hits=[];n=0
    for p in ma:
        for q in sta:
            if not box_intersects(p,q,low,high):continue
            n+=1
            why=check_sweep(p,q,low,high)
            if why:hits.append((p['name'],q['name'],why))
    return hits,n
def pick(parts,*groups):return [p for p in parts if p['g'] in groups]
def check_pose(liftz,dogx):
    dog.location.x=dogx;lift.location.z=liftz;bpy.context.view_layer.update()
    return snapshot()
def intersects(p,q):
    if (BT(p['lo'],p['hi'],q['lo'],q['hi'])<D).any():return False
    a,b=tree(p),tree(q)
    if not a.overlap(b): return False
    # Distinguish intended coplanar mounting faces from closure of solids.
    for pa,pb in ((p,q),(q,p)):
        v=pa['v'];idx=np.where(((v>pb['lo']+D)&(v<pb['hi']-D)).all(axis=1))[0];tb=tree(pb)
        for point in v[idx]:
            hit,norm,_,dist=tb.find_nearest(Vector(point))
            if dist>D and np.dot(np.asarray(point)-np.asarray(hit),np.asarray(norm)) < -D:return True
    return False
normal=check_pose(0,2.45)
if any(not len(p['f']) for p in normal):raise ValueError('empty mechanical mesh')
moving=pick(normal,'lift','hostlift');fixed=pick(normal,'static','catch','bias','dog','host')
# Restrict to pairs introduced by this sibling, preserving all imported host interfaces.
ap,n1=sweep(normal,pick(normal,'lift'),fixed,-15,22.5,[0,1,2])
bc,n2=sweep(normal,pick(normal,'hostlift'),pick(normal,'static','catch','bias','dog'),-15,22.5,[0,1,2])
dwell=[];nr=0
for offset in (-15,-7.5,0,7.5,15,22.5):
    p=check_pose(offset+.12,0)
    rack=pick(p,'lift','hostlift');obs=pick(p,'static','catch','host')
    a,c=sweep(p,pick(p,'dog'),rack+obs,0.035,2.45,[1,2,0]);nr+=c
    dwell.append(dict(seated_offset=offset,unloaded_height=offset+.12,contacts=a))
p=check_pose(0,0)
static_hits=[]; self_hits=[]
for i,a in enumerate(p):
    for b in p[i+1:]:
        if a['g'].startswith('host') and b['g'].startswith('host'):continue
        if intersects(a,b):
            (static_hits if a['g'].startswith('host') or b['g'].startswith('host') else self_hits).append([a['name'],b['name']])
# Mechanical positive controls: dog reaches an intact tooth when erroneously driven between stops.
bad=check_pose(1.25,0)
by={p['name']:p for p in bad}
crest=bool(tree(by['Brake | machined vertical rack']).overlap(tree(by['Brake | dog with steel tongue'])))
assert crest
# Cast through each real vane from its fork's emitter to receiver. No plane-only threshold used.
def beam(p,name,yy):
    obj=next(o for o in p if o['name']=='Brake | '+name+' window vane')
    t=tree(obj);clear=0
    for x in np.linspace(-28.15,-27.85,7):
        for z in np.linspace(88.30,89.30,5):
            if t.ray_cast(Vector([x,yy-1,z]),Vector((0,1,0)),2)[2] is None:clear+=1
    return clear
states=[]
for x in (0.,.4,1.1,1.8,2.45):
    p=check_pose(0,x)
    states.append([x,beam(p,'applied',-154.6),beam(p,'released',-139.4)])
assert states[0][1:]==[35,0] and states[-1][1:]==[0,35] and states[2][1:]==[0,0]
# Ray distances bind seating and both stop gaps directly to reopened geometry.
def down_up_gap(parts, moving, fixed, xy, z_start, toward):
    lookup={v['name']:v for v in parts}
    a=tree(lookup['Brake | '+moving]); b=tree(lookup['Brake | '+fixed])
    origin=Vector((*xy,z_start));direction=Vector((0,0,toward))
    p=a.ray_cast(origin,direction,80)[0]
    if p is None:raise RuntimeError(moving)
    q=b.ray_cast(p+direction*.0001,direction,30)[0]
    if q is None:raise RuntimeError(fixed)
    return fmt(abs(p.z-q.z))
stops={}
for h,side in ((-15.,'lower'),(22.5,'upper')):
    pp=check_pose(h,2.45)
    if side=='lower':
        stops['lower_clearance_mm']=down_up_gap(pp,'independent receiver landing bar','lower catcher plate',(-23,-169),108,-1)
    else:
        stops['upper_clearance_mm']=down_up_gap(pp,'independent receiver landing bar','folded base foot',(-23,-169),148,1)
assert abs(stops['lower_clearance_mm']-.65)<.005 and abs(stops['upper_clearance_mm']-.75)<.005,stops
seats=[]
for h in (-15.,-7.5,0.,7.5,15.,22.5):
    pp=check_pose(h+.12,0.)
    seats.append(down_up_gap(pp,'dog with steel tongue','machined vertical rack',(-41.,-147),85.,1))
assert max(abs(v-.12) for v in seats)<.003
# Moving onto the installed absorber after passive hard cut must occur before thread clearance runs out.
over=check_pose(-15.70,2.45);names={v['name']:v for v in over}
assert tree(names['Brake | lower catcher plate']).overlap(tree(names['Brake | independent receiver landing bar']))
def keeper_overlaps(h, opened):
    leaves=[o for o in coll.objects if o.name.startswith('Brake | anti-rebound spring leaf')]
    assert len(leaves)==2
    for ob in leaves:ob.data.shape_keys.key_blocks[1].value=1.0 if opened else 0.
    sample={p['name']:p for p in check_pose(h,2.45)}
    bar=tree(sample['Brake | independent receiver landing bar'])
    return [bool(bar.overlap(tree(sample[ob.name]))) for ob in leaves]
keeper={
    'overshoot_after_two_lips_mm':1.70,'clear_below_lips':keeper_overlaps(-16.70,False),
    'overshoot_on_rebound_mm':1.42,'two_lips_catch_rebound':keeper_overlaps(-16.42,False),
    'manually_released_1_1mm':keeper_overlaps(-16.42,True)}
assert keeper['two_lips_catch_rebound']==[True,True] and not any(keeper['clear_below_lips']+keeper['manually_released_1_1mm']),keeper
keeper_overlaps(0.,False)
maxpose=check_pose(22.5,2.45)
# The nominal cassette can be extracted upward by the original 12 mm corridor at neutral,
# independently of this rigid attachment to the receiver.
report=dict(six_supported_flank_gaps_mm=seats,physical_end_stops=stops,anti_rebound_geometry=keeper,native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    parent_sha256=scene['index_brake_source_sha256'],rack_sweep_mm=[-15.,22.5],
    moving_brake_vs_all_narrow_tests=n1,original_moving_vs_new_narrow_tests=n2,
    rack_sweep_contacts=ap+bc,slot_dog_sweeps=dwell,dog_narrow_tests=nr,
    nominal_static_component_intrusions=static_hits,nominal_local_intrusions=self_hits,
    half_pitch_wrong_lock_detected=crest,applied_released_clear_rays_of_35=states)
dst=HERE/'review'/'fit.json';dst.write_text(json.dumps(report,indent=2)+'\n')
if ap or bc or static_hits or self_hits or any(r['contacts'] for r in dwell):
    raise ValueError('Review interferences in fit.json')
print(json.dumps({k:v for k,v in report.items() if k not in ('parent_sha256','native_sha256')},indent=1),flush=True)
