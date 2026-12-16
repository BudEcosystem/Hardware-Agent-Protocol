"""Collect remaining metal/end-stop/stock intersections from the reopened native."""
from pathlib import Path
import numpy as np, bpy,sys,json
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parents[2]));from slide_path import local_mesh
case=json.loads(Path(sys.argv[sys.argv.index('--screen')+1]).read_text())
out=Path(sys.argv[sys.argv.index('--npz')+1]);s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
objnames=set(n for name in case['source_intersections'] for n in name.split(' <> '))
objnames.update(o.name for o in s.objects if o.get('jaw_group'))
objnames.update(['Glass slide','Frosted slide label','FD21','Jaw • finger','Jaw • finger.001','Pickup | FP01 fixed channel with two keeper tines','Cassette | printable shell'])
objs={n:o for n in objnames if (o:=bpy.data.objects.get(n)) and o.type=='MESH'}
mesh={};index={};cache={}
frames=[1,55,130,134,135,136,137,138,164,188,189,190,191,195,196,292,295,296,297,298,312]
for fr in frames:
 s.frame_set(fr);g=bpy.context.evaluated_depsgraph_get()
 for j,(n,o) in enumerate(sorted(objs.items())):
    e=o.evaluated_get(g);m=np.asarray(e.matrix_world);key=f'{fr}_{j}';v,f=local_mesh(e,{} if o.data.shape_keys else cache)
    st=e.matrix_world;mesh[key+'v']=(v@m[:3,:3].T+m[:3,3]).astype(np.float32);mesh[key+'f']=np.array(f,dtype=np.int32)
    index[key]=n
np.savez_compressed(out,**mesh);out.with_suffix('.json').write_text(json.dumps(index))
