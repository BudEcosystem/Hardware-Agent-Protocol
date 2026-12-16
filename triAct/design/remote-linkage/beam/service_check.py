"""Native installation-tool, bore and engagement checks on the reopened scene. Probes represent bare shafts."""
from pathlib import Path
import math,sys,json,hashlib
import numpy as np,bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import patch
sys.path.insert(0,str(P.parents[1]/'service-fit/workstation'));import check as w
G=patch.g
def shaft(start,direction,length,radius):
    axis=np.array(direction,dtype=float);org=np.asarray(start,dtype=float);p=np.array((0.,0.,1.)) if not abs(axis[2])>.9 else np.array((1.,0.,0.))
    a=np.cross(axis,p);a/=np.linalg.norm(a);b=np.cross(axis,a);n=64;rr=radius/math.cos(math.pi/n)
    ring=np.array([rr*(math.cos(i*math.tau/n)*a+math.sin(i*math.tau/n)*b) for i in range(n)])
    vs=np.vstack([org+ring,org+length*axis+ring]);fs=[list(range(n-1,-1,-1)),list(range(n,2*n))]+[[i,(i+1)%n,n+(i+1)%n,n+i] for i in range(n)]
    return vs,BVHTree.FromPolygons(vs.tolist(),fs)
def blockers(parts,start,direction,length,radius,ignores):
    vs,tree=shaft(start,direction,length,radius);lo,hi=vs.min(0),vs.max(0);out=[]
    for v in parts:
        if v.name in ignores or np.any(v.low>hi) or np.any(v.high<lo):continue
        sf=w.mounts.surface(v);mid=np.asarray(start)+np.asarray(direction)*length/2
        if tree.overlap(sf) or w.mounts.contains_center(sf,mid,mid):out.append(v.name)
    return sorted(set(out))
def contains(p,pt):
    sf=w.mounts.surface(p);hits=[]
    for direction in [(1,.123,.022),(-.215,.913,.717),(.413,.112,-1)]:
        d=Vector(direction).normalized();base=Vector(pt);count=0
        for i in range(120):
            h,_,idx,dist=sf.ray_cast(base,d)
            if idx is None:break
            count+=1;base=h+.0001*d
        hits.append(bool(count%2))
    return all(hits)
def run():
    path=Path(bpy.data.filepath);patch.pose(-1);parts,_=w.gather()
    tool=[]
    for x in (37.,44.):tool.append((f'Yoke bracket M3 at X{x}',[x,71.42,224],[0,-1,0],18,1.48))
    for x in (-18.45,18.45):tool.append((f'Photo clamp M3 at X{x}',[x,-5.57,288.7],[0,1,0],14,1.47))
    for y in (37.,79.):
        for sign in (-1,):
            face=(34.5 if y==37. or sign<0 else 46.5)
            tool.append((f'Clamp tie Y{y} side {sign}',[sign*(face+2.96),y,194],[sign,0,0],12,3.8))
    report={}
    for n,start,d,l,r in tool:
        exempt=[patch.PRE+'Stand M3 tie '+n.split('Y')[1].split(' ')[0]] if n.startswith('Clamp tie') else []
        report[n]=dict(start_mm=start,axis=d,length_mm=l,diameter_mm=2*r,hits=blockers(parts,start,d,l,r,exempt))
    for q in (-1.,0.,1.):
        patch.pose(q);parts,_=w.gather()
        for y in (-27.85,-14.15):
            n=f'Selector jaw M2 Y{y}, q={q}';start=[42.5-G.selector_travel_mm(18.)+G.selector_travel_mm(G.input_angle_deg(q)),y,268.0]
            report[n]=dict(start_mm=start,axis=[0,0,1],length_mm=12,diameter_mm=1.5,hits=blockers(parts,start,[0,0,1],12,.75,[]))
    patch.pose(-1.);parts,_=w.gather()
    casting=next(v for v in parts if v.name=='Arm • baked enamel')
    pad=[]
    for side in (-1,1):
        sf=w.mounts.surface(casting)
        for y in (52.,58.,65.):
            for z in (195.,197.5,200.):
                point=Vector((side*35,y,z));hit,_,_,dist=sf.ray_cast(point,Vector((-side,0,0)));pad.append(abs(abs(hit.x)-28.))
    assert max(pad)<.0001
    m=bpy.data.objects['Optical path selector'].matrix_world
    cuff=next(v for v in parts if v.name=='small • ribbed cuff' and v.instance_root=='Optical path selector')
    free_rad=[];sf=w.mounts.surface(cuff)
    for axial in (2.2,4.55,6.90,9.25):
        radii=[]
        for i in range(96):
            a=2*math.pi*(i+.3187)/96;d=m.to_3x3()@Vector((math.cos(a),math.sin(a),0))
            radii.append(sf.ray_cast(m@Vector((0,0,axial)),d)[3])
        free_rad.append([float(min(radii)),float(max(radii))])
    gdict=dict(native_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bare_tools=report,casting_pad_sample_count=len(pad),max_pad_to_casting_face_error_mm=max(pad),
        mounted_cuff_rib_radius_range_mm=free_rad,
        service_order='Install D-crank, M2 axial retaining screw, gland and follower pin on removed B01. Fit the assembled B01 to the clamped tower. Pin and grip verification required physically.')
    (P/'review/Service-access.json').write_text(json.dumps(gdict,indent=2)+'\n')
    assert all(not row['hits'] for row in report.values()),report
    print('TOOL',[(n,v['hits']) for n,v in report.items() if v['hits']],'CUFF',free_rad,flush=True)
if __name__=='__main__':run()
