"""Continuous tube-to-hardware and moving nosepiece-selector clearance for the modified installed Bowden route."""
import hashlib,json,sys
from pathlib import Path
import bpy
import numpy as np
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import check as w
NAME='beam selector • low-friction cable sheath'
END_A=('beam selector • cable stop','beam selector • inner cable')
END_B=('Beam selector • pushrod','Beam selector • ferrule bracket','beam selector • ferrule')
def controls():
    path=bpy.data.objects[NAME];assert abs(path.data.bevel_depth-1.75)<.00001
    pts=path.data.splines[0].bezier_points
    return [np.array([pts[i].co,pts[i].handle_right,pts[i+1].handle_left,pts[i+1].co]) for i in range(len(pts)-1)]
def split(c):
    a=(c[0]+c[1])/2;b=(c[1]+c[2])/2;d=(c[2]+c[3])/2
    ab=(a+b)/2;bd=(b+d)/2;m=(ab+bd)/2
    return np.array([c[0],a,ab,m]),np.array([m,bd,d,c[3]])
def stations(cs):
    v=[];error=[];bend=[];length=[0.,0.]
    for s,c in enumerate(cs):
        sections=[c]
        for i in range(9):sections=[r for sub in sections for r in split(sub)]
        sub=np.asarray(sections)
        d1=3*np.diff(sub,axis=1);d2=2*np.diff(d1,axis=1)
        # Distance to origin of the derivative control-point interval box bounds speed from below.
        vlo=np.maximum(0,np.maximum(d1.min(1),-d1.max(1)))
        vmax=np.linalg.norm(np.cross(d1[:,:,None],d2[:,None,:]),axis=3).max((1,2))
        bend.append(float((np.linalg.norm(vlo,axis=1)**3/np.maximum(vmax,1e-30)).min()))
        chord=np.linalg.norm(sub[:,-1]-sub[:,0],axis=1);poly=np.linalg.norm(np.diff(sub,axis=1),axis=2).sum(1)
        length[0]+=chord.sum();length[1]+=poly.sum()
        # Every curve point lies within the half arclength of one sampled endpoint.
        v.extend(sub[:,0]);error.extend(np.maximum(poly,.00001)/2)
    v.append(cs[-1][-1]);error.append(error[-1])
    return np.asarray(v),max(error),bend,length
def route_hits(parts,points,step):
    active={'Cartridge | Removable thumb cap','Cartridge | M1.2 retaining screw','Spindle | 03 Tapped selector fork'}
    direction=np.asarray(bpy.data.objects['Nosepiece index'].matrix_world)[:3,2]
    best=(1e3,'');nearest_wheel=(1e3,'');moving=(1e3,'');ends={};all_min={}
    for obj in parts:
        if obj.name==NAME:continue
        terminal=obj.name in END_A+END_B
        baseline=points
        if terminal:
            # Only the last/first 5 mm of the lead may contact its intended local cable termination.
            if obj.name in END_A:baseline=points[np.linalg.norm(points-np.array((62.,82.,197.)),axis=1)>5.]
            else:baseline=points[np.linalg.norm(points-np.array((59.,-21.,264.)),axis=1)>5.]
        travels=np.linspace(0,2.35,25) if obj.name in active and obj.instance_root=='Nosepiece index' else [0.]
        for d in travels:
            line=baseline-d*direction
            marg=1.75+step+2.35/48
            mask=(np.maximum(0,np.maximum(obj.low-line,line-obj.high)).max(1)<5.0+marg)
            if not np.any(mask):continue
            surf=w.mounts.surface(obj)
            gap=min(surf.find_nearest(v)[3] for v in line[mask])-1.75-step-(2.35/48 if len(travels)>1 else 0)
            all_min[obj.name]=min(float(gap),all_min.get(obj.name,1e3))
            if terminal:
                ends[obj.name]=round(float(gap),4)
            if gap<best[0]:best=(float(gap),obj.name)
            if obj.name=='Nosepiece • endless belt' and gap<nearest_wheel[0]:nearest_wheel=(float(gap),obj.name)
            if len(travels)>1 and gap<moving[0]:moving=(float(gap),obj.name)
    return best,nearest_wheel,moving,ends,all_min
def lower_station(parts):
    from mathutils import Vector
    names=['saddle','crank wheel','bearing','crank shaft','crank clevis','inner cable','cable stop']
    items={k:next(q for q in parts if q.name=='beam selector • '+k) for k in names}
    bounds={n:np.round([q.low,q.high],4).tolist() for n,q in items.items()}
    def material_at(q,point):
        direction=Vector((.9173,.2732,.2917)).normalized();pos=Vector(point);cnt=0
        for j in range(60):
            hit,_,fi,_=w.mounts.surface(q).ray_cast(pos,direction)
            if fi is None:break
            cnt+=1;pos=hit+.0001*direction
        return cnt%2==1
    tests=[('crank wheel',(53,85.5,224)),('inner cable',(62,82,207)),('cable stop',(62,82,197))]
    result=[]
    for n,pt in tests:
        assert material_at(items[n],pt) and material_at(items['saddle'],pt),(n,pt)
        gap=w.mounts.surface(items['saddle']).find_nearest(Vector(pt))[3]
        result.append(dict(part=n,interior_test_point_mm=pt,also_inside_solid_saddle=True,point_distance_to_saddle_boundary_mm=round(gap,4)))
    return dict(bounds_xyz_mm=bounds,shared_interior_witnesses=result,crank_eccentricity_mm=float(np.hypot(9,7)),
        exposed_inner_core_axis_length_mm=20,lower_run_matched_donor=True,
        interpretation='The original saddle occupies the moving crank wheel and free inner wire. The fixed stop also shares solid volume. These components show the lower placement concept. A real operable pocket, attachments and travel require measurement on the stand.')
def main():
    current=Path(bpy.data.filepath);bpy.ops.wm.open_mainfile(filepath=str(w.BASE));prev=controls();_,_,oldbend,len0=stations(prev)
    bpy.ops.wm.open_mainfile(filepath=str(current));bpy.context.scene.frame_set(350);after=controls();parts,_=w.gather()
    for a,b in zip(prev[:3],after[:3]):assert np.array_equal(a,b)
    assert np.array_equal(prev[0][0],after[0][0]) and np.array_equal(prev[-1][-1],after[-1][-1])
    v,e,bends,lens=stations(after);full,_,_,_,all_min=route_hits(parts,v,e)
    best,belt,manual,terms,_=route_hits(parts,v[3*512:],e)
    print('SHEATH',best,belt,manual,terms,bends,lens,e,flush=True)
    assert min(best[0],belt[0],manual[0])>.3 and min(bends[3:])>10
    upper=after[-1][-1]-after[-1][-2];assert np.allclose(upper/np.linalg.norm(upper),[0,0,1])
    data=dict(native_sha256=w.sha(current),source_sha256=w.sha(w.BASE),lower_remote_beam_lever=lower_station(parts),matched_first_three_source_spans=True,source_curve_span_radius_lower_bounds_mm=oldbend,
       final_curve_span_radius_lower_bounds_mm=bends,original_curve_length_bounds_mm=len0,final_curve_length_bounds_mm=lens,
       original_fixed_endpoints_mm=[prev[0][0].tolist(),prev[-1][-1].tolist()],final_ferrule_tangent=[0,0,1],
       changed_three_spans_nearest_obstacle_after_endpoint_exclusions=best,
       complete_route_existing_lower_intersections_or_negative_bounds={key:val for key,val in all_min.items() if val<0},
       complete_route_nearest_bound_including_inherited_saddle=full,nosepiece_belt_bound_mm=belt[0],
       selector_full_2p35_mm_stroke_bound_mm=manual[0],nosepiece_selector_minimum_part=manual[1],
       fixed_terminals_after_excluding_5mm_at_their_own_interface=terms,
       curve_to_chord_sampling_radius_bound_mm=e,selector_translation_sampling_allowance_mm=2.35/48,other_routing_clearance_qualification='Tube radius 1.75 mm; continuous curve subdivision and 25 selector translations. No measured Bowden specifications or installed bend-force data.')
    (P/'review/Bowden-clearance.json').write_text(json.dumps(data,indent=2)+'\n')
if __name__=='__main__':main()
