"""Check every mounted cartridge against the standalone and all remaining workstation geometry against its donor."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import hashlib,json,sys
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parent;D=P.parents[1];sys.path.insert(0,str(D));sys.path.insert(0,str(P))
import mount_check as mounts
from slide_path import local_mesh
from mathutils import Vector
CART=P.parent/'review/Low-play-cartridge.blend';BASE=D/'drive-load/review/Relieved-workstation.blend'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(v,f):
    h=hashlib.sha256();h.update(np.ascontiguousarray(v,dtype='<f4').tobytes());h.update(np.ascontiguousarray(f,dtype='<i4').tobytes());return h.hexdigest()
def stations():return {o.name:o for o in bpy.context.scene.objects if o.get('cartridge')=='shared rotary drive'}
def gather():
    cache={};shapes={};p=[];rows=[];roots=stations();dg=bpy.context.evaluated_depsgraph_get()
    for inst in dg.object_instances:
        q=inst.object
        if q.type not in ('MESH','CURVE','FONT') or q.hide_render:continue
        o=q.original
        if o.name.startswith('Studio') or o.name in ('Desk','Ground','Infinite ground'):continue
        st=inst.parent.name if inst.parent and inst.parent.name in roots else None
        m=np.asarray(inst.matrix_world)
        if o.as_pointer() not in shapes:
            v,f=local_mesh(q,cache)
            if len(f):shapes[o.as_pointer()]=(v,np.asarray(f),digest(v,f))
            else:shapes[o.as_pointer()]=None
        shape=shapes[o.as_pointer()]
        if shape is None:continue
        v,f,h=shape;w=v@m[:3,:3].T+m[:3,3]
        name=o.get('service_fit_part',o.name)
        p.append(SimpleNamespace(name=name,xyz=w,faces=f,low=w.min(0),high=w.max(0),matrix=m,tree=None,instance_root=st,group=o.get('assembly_group') or ('service cartridge' if o.get('service_fit_part') else None),motion=o.get('cup_motion'),core=o.get('service_fit_part'),local=h))
        rows.append((st,name,h,m))
    return p,rows
def stationdata():return {n:(n,np.asarray(o.matrix_world)) for n,o in stations().items()}
def host_invariants(rows):return Counter((n,h,m.astype('<f4').tobytes()) for st,n,h,m in rows if st is None and n!='beam selector • low-friction cable sheath')
def cup_invariants(rows):return Counter((st,n,h,m.astype('<f4').tobytes()) for st,n,h,m in rows if st and any(n.startswith(k+' • ') for k in ('coarse','fine','small')))
def studio():
    return {o.name:np.round(np.asarray(o.matrix_world),7).tolist() for o in bpy.context.scene.objects if o.type in ('CAMERA','LIGHT')}
def physical_deps():
    # Weak append provenance is metadata. Loaded linked ID blocks, fonts and external images are runtime dependencies.
    libs=[(l.name,l.filepath,len(l.users_id)) for l in bpy.data.libraries if l.users_id]
    images=[i.name for i in bpy.data.images if i.source in ('FILE','SEQUENCE','MOVIE','TILED') and not i.packed_file]
    fonts=[f.name for f in bpy.data.fonts if f.filepath not in ('','<builtin>') and not f.packed_file]
    others=[item.name for typ in ('cache_files','movieclips','sounds','volumes','pointclouds') for item in getattr(bpy.data,typ) if getattr(item,'filepath','') and not getattr(item,'packed_file',None)]
    assert not any((libs,images,fonts,others)),(libs,images,fonts,others)
    return dict(linked_libraries=libs,external_images=images,external_fonts=fonts,external_other_assets=others)
def solid_hit(a,b):
    if mounts.surface(a).overlap(mounts.surface(b)):return True
    # A connected solid whose boundary does not intersect can also lie entirely inside the other.
    for small,big in ((a,b),(b,a)):
        if not (np.all(small.low>=big.low) and np.all(small.high<=big.high)):continue
        v=Vector(small.xyz[0]);dir=Vector((.9173,.2732,.2917)).normalized();count=0
        for j in range(150):
            location,_,fi,d=mounts.surface(big).ray_cast(v,dir)
            if fi is None:break
            if d<1e-5:break
            count+=1;v=location+1e-4*dir
        if count%2:return True
    return False
def outside_contacts(parts):
    aabb_lo=np.array([x.low for x in parts]);aabb_hi=np.array([x.high for x in parts])
    roots=np.array([x.instance_root or '' for x in parts]);hits=set()
    for q in parts:
        if not q.instance_root:continue
        surveyed=(np.all(aabb_lo<=q.high+1e-4,axis=1)&np.all(aabb_hi>=q.low-1e-4,axis=1)&(roots!=q.instance_root))
        for idx in np.flatnonzero(surveyed):
            other=parts[idx]
            if solid_hit(q,other):hits.add((q.instance_root,q.name,other.instance_root or '',other.name))
    return hits
def installed_mounts(parts,st):
    from service_pin import blockers
    mounts.keeper_service=blockers
    mounts.world_parts=lambda:(parts,st)
    result=mounts.check()
    for name,station in result['stations'].items():
        service=station['keeper_service']
        assert not service['keeper_external_blockers']
        for length,plan in service['pin_lengths_mm'].items():
            assert not plan['pin_and_drawer_full_transverse_stroke'] and not plan['straight_approach_closed'],(name,length,plan)
            expected=['02 | Lift-off service cover'] if name=='Stage Y' and length=='38.7' else []
            assert plan['straight_approach_open']==expected,(name,length,plan)
    result['keeper_service_mm'].update(pin_axis_y_when_engaged=[-2.7,23.3],straight_approach_from_positive_y=26.,
        common_cut_stock_pin_length=26.,long_reference_pin_length=38.7)
    result['scope'] += ' Straight release-pin strokes use a 64-sided circumscribed solid at both keeper endpoints. The long pin meets the Stage Y cover on open-keeper insertion. A single 26 mm cut of the same stock clears all nine.'
    return result
def main():
    native=Path(bpy.data.filepath);bpy.ops.wm.open_mainfile(filepath=str(CART))
    dg=bpy.context.evaluated_depsgraph_get();maps={};cache={}
    for o in bpy.context.scene.objects:
        if o.type not in ('MESH','CURVE','FONT') or o.name.startswith('Gauge |') or o.get('assembly_group')=='Cup':continue
        q=o.evaluated_get(dg);v,f=local_mesh(q,cache)
        maps[o.name]=(digest(v,f),np.asarray(q.matrix_world))
    assert len(maps)==258
    bpy.ops.wm.open_mainfile(filepath=str(BASE));s=bpy.context.scene;s.frame_set(350);old,old_rows=gather()
    prior_contacts=outside_contacts(old)
    base_host=host_invariants(old_rows);base_cups=cup_invariants(old_rows);base_st=stationdata();before_studio=studio();del old,old_rows
    bpy.ops.wm.open_mainfile(filepath=str(native));s=bpy.context.scene;assert s.frame_current==350
    assert s.collection['Workstation donor SHA256']==sha(BASE) and s.collection['Cartridge donor SHA256']==sha(CART)
    p,rows=gather();st=stationdata();root_objs=stations()
    assert host_invariants(rows)==base_host,'Changed host geometry or transform'
    assert cup_invariants(rows)==base_cups,'Changed original receiver or its registration'
    assert studio()==before_studio and s.camera.name=='Cover | operator overview'
    assert len(st)==9 and all(np.array_equal(m,base_st[k][1]) for k,(_,m) in st.items())
    common=set();counts={};registers={};max_register=0.
    for n,(key,m) in st.items():
        own={a.core:a for a in p if a.instance_root==n and a.core};assert set(own)==set(maps),(n,set(maps)-set(own))
        for part,(h,lm) in maps.items():
            actual=own[part];err=np.abs(actual.matrix-m@lm).max();assert actual.local==h and err<.00005,(n,part,err)
            max_register=max(max_register,float(err))
        # Stand cable body mating axis is molded +Y on every cartridge.
        pos=(m@np.array([0.,26.,32.,1.]))[:3]
        backshell=next(q for q in p if q.name==n+' • cable backshell')
        delta=backshell.matrix[:3,3]-pos
        assert np.linalg.norm(delta)<.00006,(n,delta)
        axisdot=float(np.dot(backshell.matrix[:3,2],m[:3,1]));assert axisdot>.99999,(n,axisdot)
        counts[n]=dict(variant=root_objs[n]['service_fit_variant'],physical_common_parts=len(own),installed_controller_and_connections=111,
            original_mount=np.round(m,7).tolist(),plug_mating_datum_error_mm=float(np.linalg.norm(delta)),plug_axis_dot=axisdot)
    assert Counter(x['variant'] for x in counts.values())=={'fine':1,'small':7,'coarse':1}
    final_contacts=outside_contacts(p);added=sorted(final_contacts-prior_contacts)
    print('ADDED CONTACTS',added,flush=True)
    # Require a source assessment for every new cross-station interface before publication.
    assert not added,added
    del p,rows
    s.frame_set(1);p,_=gather();mount_result=installed_mounts(p,stationdata())
    result=dict(native_sha256=sha(native),baseline_sha256=sha(BASE),cartridge_sha256=sha(CART),nonpod_visible_instances_preserved=sum(base_host.values()),original_cup_instances_preserved=sum(base_cups.values()),world_registration_max_abs_matrix_delta=max_register,
        nine_installed_common_cartridges=counts,all_new_core_parts_and_transforms_match=True,original_cameras_and_lights_preserved=len(before_studio),
        seated_cross_station_contacts_after=sorted(final_contacts),new_cross_station_contacts=added,mounts=mount_result,runtime_assets=physical_deps(),host_exception='Two interior guide knots and the receiving terminal tangent of the existing optical-path selector Bowden sheath. See Bowden-clearance.json.')
    (P/'review/Station-fit.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS',result['native_sha256'],len(final_contacts),sum(base_host.values()),flush=True)
if __name__=='__main__': main()
