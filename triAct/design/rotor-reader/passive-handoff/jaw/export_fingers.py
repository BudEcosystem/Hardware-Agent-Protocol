"""Absolute-world, neutral-GRIP closed mesh of each completed donor finger with integral toes."""
from pathlib import Path
import bpy, numpy as np,sys, struct,hashlib,json
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parents[2]));from slide_path import local_mesh
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(1);g=bpy.context.evaluated_depsgraph_get()
rows={}
for side,suffix in [('near',''),('far','.001')]:
 o=bpy.data.objects['Jaw • finger'+suffix];assert o['jh1_finished_capture_finger']==side
 e=o.evaluated_get(g);m=np.asarray(e.matrix_world);v,f=local_mesh(e,{});v=v@m[:3,:3].T+m[:3,3];v=v[f]
 normals=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0]);l=np.linalg.norm(normals,axis=1)
 use=l>1e-10;v=v[use];normals=normals[use]/l[use,None]
 path=P/'cad'/('finished-'+side+'-finger.stl')
 with path.open('wb') as file:
  file.write(b'JH1 finished finger, original donor at neutral GRIP; mm'.ljust(80,b'\0'));file.write(struct.pack('<I',len(v)))
  for normal,verts in zip(normals,v):file.write(struct.pack('<12fH',*normal,*verts.ravel(),0))
 rows[side]={'stl':path.name,'triangles':len(v),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
(P/'review/finished-fingers.json').write_text(json.dumps({'native_sha256':hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),'parts':rows},indent=2)+'\n')
