"""Check two inherited coarse-cup contacts in both native assemblies using interior witness balls."""
from itertools import product
from pathlib import Path
import json,sys
import bpy
from mathutils import Vector
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P))
import check as station
PAIRS=[
    (('Condenser height','Stay • clamp washer'),('Focus • coarse','coarse • integral keyed cup'),(-48.65,28.7,114.)),
    (('Focus • coarse','coarse • integral keyed cup'),(None,'iris • saddle'),(-56.1,80.1,113.3))]
def inside(surface,point):
    for direction in ((.9112,.2737,.255),(-.273,.355,.893),(.341,-.824,.483)):
        axis=Vector(direction).normalized();origin=point;count=0
        for i in range(100):
            hit,_,face,d=surface.ray_cast(origin,axis)
            if face is None:break
            if d<0.000005:return False
            count+=1;origin=hit+0.0001*axis
        if count%2!=1:return False
    return True
def facts(filename):
    bpy.ops.wm.open_mainfile(filepath=str(filename));bpy.context.scene.frame_set(350)
    parts,_=station.gather();out=[]
    for first,second,seed in PAIRS:
        solids=[station.mounts.surface(next(o for o in parts if (o.instance_root,o.name)==identifier)) for identifier in (first,second)]
        best=(0,None,None)
        for offsets in product((-.4,-.2,0,.2,.4),repeat=3):
            pt=Vector(seed)+Vector(offsets);ds=[s.find_nearest(pt)[3] for s in solids]
            if min(ds)>best[0] and all(inside(s,pt) for s in solids):best=(min(ds),list(pt),ds)
        assert best[0]>.05,(first,second,best)
        out.append(dict(members=[first,second],interior_point_world_mm=best[1],point_boundary_distances_mm=best[2],common_interior_ball_radius_mm=best[0]))
    return out
if __name__=='__main__':
    native=Path(bpy.data.filepath)
    before=facts(station.BASE);after=facts(native);assert before==after
    report=dict(native_sha256=station.sha(native),host_sha256=station.sha(station.BASE),frame=350,
        identical_source_and_option_witnesses=after,
        method='Candidate points must be inside both evaluated surfaces by odd parity in three oblique directions. The smaller nearest-surface distance gives a ball within the shared volume. It is a lower bound at the named point, not a required repositioning or maximum intrusion.')
    (P/'review/Inherited-cup-contacts.json').write_text(json.dumps(report,indent=2)+'\n')
    print('OVERLAP',[(item['members'],item['common_interior_ball_radius_mm']) for item in after],flush=True)
