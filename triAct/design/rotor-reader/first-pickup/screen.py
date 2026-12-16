"""Native endpoint, both gate strokes, occupied-slot transfer and selected geometry interactions."""
from pathlib import Path
import sys,json,hashlib
import numpy as np,bpy
from mathutils.bvhtree import BVHTree
from types import SimpleNamespace as S
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parents[1]))
from slide_path import local_mesh
def part(o,g,cache):
    e=o.evaluated_get(g);m=np.asarray(e.matrix_world)
    v,f=local_mesh(e,{} if o.type=='MESH' and o.data.shape_keys else cache);v=v@m[:3,:3].T+m[:3,3]
    return S(n=o.name,v=v,f=f,lo=v.min(0),hi=v.max(0),b=None)
def hit(a,b):
    if np.any(a.lo>b.hi+1e-5) or np.any(b.lo>a.hi+1e-5):return False
    for o in (a,b):
        if o.b is None:o.b=BVHTree.FromPolygons(o.v,o.f,all_triangles=True)
    return bool(a.b.overlap(b.b))
def calc():
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
    lift=bpy.data.objects['Magazine Z indexing carriage'];gate=bpy.data.objects['Cassette • retaining comb']
    forest=[o for o in lift.children_recursive if o.type=='MESH']
    head=[o for o in bpy.data.objects if o.type=='MESH' and (o.name.startswith(('Jaw •','Gripper •')) or o.get('dock_group') in ('heel','near','far') or o.get('pickup_group')=='gripper')]
    fixed=[o for o in bpy.data.objects if o.get('pickup_group')=='cage']
    parents=[o for o in bpy.data.objects if o.name in ('Workstation • sand shell','Workstation • floating sole','Lift • top collar','Lift • base shroud','Brake | folded base foot','Brake | lock sensor mounting carriage','Lift • service cover')]
    datum=[o for o in bpy.data.objects['Specimen slide on stage'].children_recursive if o.type=='MESH']
    changed=[o for o in forest if o.name=='Cassette | printable comb' or o.get('pickup_group') in ('rotor','magazine')]
    shape_cache={};pairs={};report={}
    s.frame_set(130);g=bpy.context.evaluated_depsgraph_get()
    for a in [part(o,g,shape_cache) for o in fixed]:
        for b in [part(o,g,shape_cache) for o in parents]:
            if hit(a,b):pairs.setdefault(a.n+' <> '+b.n,[]).append('static')
    frames=[1,27,80,90,115,124,127,129,130,134,138,145,150,155,164,178,185,187,188,189,191,192,193,194,195,196,197,199,202,207,214,221,222,230,248,292,295]
    if '--full' in sys.argv:frames=list(range(1,313))
    opt=int(sys.argv[sys.argv.index('--slot')+1]) if '--slot' in sys.argv else None
    if opt:slots=[opt]
    else:slots=range(1,7)
    for slot in slots:
        dz=(4-slot)*7.5
        for fr in frames:
            s.frame_set(fr);lift.location.z=dz;bpy.context.view_layer.update();g=bpy.context.evaluated_depsgraph_get()
            L=[part(o,g,shape_cache) for o in forest];H=[part(o,g,shape_cache) for o in head];F=[part(o,g,shape_cache) for o in fixed];D=[part(o,g,shape_cache) for o in datum]
            # Move the reference stock from the selected shelf to the empty 04.
            for a in L:
                if not a.n.startswith(('Stored slide','Frosted label field','Label • scan bars','Neighbour ','Shelved ','Stage label quiet')):continue
                z=(a.lo[2]+a.hi[2])/2;idx=round(4+(z-dz-156)/7.5)
                if idx==slot and slot!=4:
                    a.v[:,2]+=dz;a.lo[2]+=dz;a.hi[2]+=dz
            for a in F:
                for b in L+H+D:
                    if hit(a,b):pairs.setdefault(a.n+' <> '+b.n,[]).append([slot,fr])
            for a in [o for o in L if o.n.startswith(('Cassette | printable comb','Pickup | FP02','Pickup | FP04'))]:
                for b in H+D:
                    if hit(a,b):pairs.setdefault(a.n+' <> '+b.n,[]).append([slot,fr])
                if a.n.startswith(('Cassette | printable comb','Pickup | FP02')):
                    for b in L:
                        if b==a or b.n.startswith(('Comb ','Comb actuator','Comb guide','Comb spring','Cassette | printable comb')):continue
                        if hit(a,b):pairs.setdefault(a.n+' <> '+b.n,[]).append([slot,fr])
            for a in H:
                if not (a.n.startswith('Pickup') or a.n.startswith(('Gripper • cantilever','Gripper • slider guide','Dock | heel'))):continue
                for b in L:
                    if hit(a,b):pairs.setdefault(a.n+' <> '+b.n,[]).append([slot,fr])
            if fr in (164,188,191,195,196):report[f'{slot}.{fr}']=[gate.location.z,bpy.data.objects['Slide transfer X'].location.x,bpy.data.objects['Slide jaw near'].location.y]
    name='sweep-preview' if not opt else f'sweep-{opt}'
    (P/'review'/(name+'.json')).write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),frames=frames,slots=list(slots),pairs=pairs,poses=report),indent=2)+'\n')
    print('PAIRS',list(pairs),flush=True)
calc()
