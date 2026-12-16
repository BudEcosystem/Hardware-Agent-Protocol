"""Read the real trimmed cantilever through the neighboring glass's adverse Z band."""
from pathlib import Path
import sys,json,hashlib
import bpy,numpy as np
P=Path(__file__).resolve().parent
sys.path[:0]=[str(P),str(P.parents[1])]
from slide_path import local_mesh
from bounds import evaluate
s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(130)
o=bpy.data.objects['Gripper • cantilever'].evaluated_get(bpy.context.evaluated_depsgraph_get());m=np.asarray(o.matrix_world)
v,f=local_mesh(o,{});v=v@m[:3,:3].T+m[:3,3]
zmin,zmax=162.80,164.20
points=[]
for face in f:
 t=v[face]
 points.extend([p for p in t if zmin<=p[2]<=zmax])
 for a,b in zip(t,np.roll(t,-1,axis=0)):
  for z in (zmin,zmax):
   if (a[2]<z<b[2]) or (b[2]<z<a[2]):points.append(a+(b-a)*(z-a[2])/(b[2]-a[2]))
xx=max(q[0] for q in points)
w=evaluate();max_slope=(25.21-24.90)/44.50
# One closed gate toe at Y=+9.95, outer glass at opposite Y boundary.
# Keeper(open gate) is more favorable. Leave fixture deflection and position
# uncertainties on the adverse side of both the closed and open cases.
end=-80.-37.72-(9.95+25.10/2+.305)*max_slope-.035-.050
r=dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
 frame=130,nose_part=o.name,adverse_stock_world_z_band=[zmin,zmax],
 all_triangle_clip_vertices=len(points),native_nose_max_world_x=xx,
 source_front_world_x_lower=end,nose_placement_error_allowance=.100,
 remaining_neighbor_x_clearance_lower=end-xx-.100,source='Accepted registration bands from stock-bounds.json. ±0.20 mm neighboring glass vertical envelope and 0.10 mm tool placement are first-article acceptance conditions.')
(P/'review/nose-clearance.json').write_text(json.dumps(r,indent=2)+'\n')
