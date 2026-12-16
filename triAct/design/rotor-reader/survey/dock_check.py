"""Read-only nominal right-rail/short-end dock interference in the actual loaded specimen pose."""
from pathlib import Path
import json,hashlib,sys
import bpy,numpy as np
from mathutils.bvhtree import BVHTree
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parents[1]))
from slide_path import local_mesh
def run():
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(292);cache={}
    def body(name):
        dg=bpy.context.evaluated_depsgraph_get()
        for k in dg.object_instances:
            if k.object.original.name==name:
                v,f=local_mesh(k.object,cache);m=np.asarray(k.matrix_world);return np.asarray(v)@m[:3,:3].T+m[:3,3],np.asarray(f)
        raise KeyError(name)
    def tree(v,f):return BVHTree.FromPolygons(v,f,all_triangles=True)
    v,fs=body('Glass slide');lo=v.min(0);hi=v.max(0);assert np.allclose((lo+hi)/2,[0,-32,156],atol=2e-4)
    tests={}
    for axis,name in [(0,'Slide register • short edge'),(1,'Slide register • long edge')]:
        w,g=body(name);a=w.min(0);t=tree(v,fs)
        assert abs(a[axis]-hi[axis])<1e-4
        rows=[]
        for shift in [-.35,-.10,.10,.35]:
            offset=np.zeros(3);offset[axis]=shift
            pairs=t.overlap(tree(w+offset,g));signed=float(a[axis]+shift-hi[axis])
            assert bool(pairs)==(shift<0)
            rows.append(dict(holder_displacement_mm=shift,normal_clearance_mm=signed,surface_crossing=bool(pairs),intersecting_triangle_pairs=len(pairs)))
        tests[name]=rows
    native=Path(bpy.data.filepath)
    (P/'loader-dock.json').write_text(json.dumps(dict(native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),frame=292,glass_center_mm=((lo+hi)/2).tolist(),glass_size_mm=(hi-lo).tolist(),register_tests=tests,qualification='Rigid nominal world-positioned glass during fixed-loader reinsertion. Contact force, spring travel, insertion, hand interference and actual glass dimensions are unmeasured. No positive fitted XY docking range is authorized.'),indent=2)+'\n')
run()
