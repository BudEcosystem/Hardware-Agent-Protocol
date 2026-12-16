"""Continuous translation of the true native head/slide and parked cassette against changed parts."""
from pathlib import Path
from types import SimpleNamespace
import json,sys,hashlib
import numpy as np,bpy
P=Path(__file__).resolve().parent
sys.path[:0]=[str(P),str(P.parents[1]),str(P.parents[1]/'magazine-travel')]
from index_check import box_intersects,check_sweep
from slide_path import local_mesh

def mesh(o,graph,order,cache):
 e=o.evaluated_get(graph);m=np.asarray(e.matrix_world)
 v,f=local_mesh(e,{} if o.type=='MESH' and o.data.shape_keys else cache)
 v=(v@m[:3,:3].T+m[:3,3])[:,order].copy()
 return dict(name=o.name,v=v,f=f,lo=v.min(0),hi=v.max(0),tree=None)
def sweep(moving,fixed,u,v,required):
 findings=[]; narrow=0
 for a in moving:
  for b in fixed:
   if a['name']==b['name'] or not required(a['name'],b['name']) or not box_intersects(a,b,u,v):continue
   narrow+=1
   result=check_sweep(a,b,u,v)
   if result:findings.append([a['name'],b['name'],result])
 return dict(narrow_pairs=narrow,contacts=findings)
def relocated(a,dz,axis):
 a['v'][:,axis]+=dz;a['lo'][axis]+=dz;a['hi'][axis]+=dz
def run():
 s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s
 lift=bpy.data.objects['Magazine Z indexing carriage'];head=bpy.data.objects['Slide transfer Y']
 payload=bpy.data.objects['Specimen slide on stage'];out=[];cache={}
 rack=[o for o in lift.children_recursive if o.type=='MESH']
 tool=[o for o in bpy.data.objects if o.type=='MESH' and (o.name.startswith(('Gripper •','Jaw •')) or o.get('dock_group') in ('heel','near','far') or o.get('pickup_group')=='gripper')]
 glass=[o for o in payload.children_recursive if o.type=='MESH']
 keeper=[o for o in bpy.data.objects if o.get('pickup_group')=='cage']
 stationary=[o for o in bpy.data.objects if o.name.startswith(('Brake | folded base foot','Lift • top collar','Lift • base shroud','Lift • service cover'))]
 def change(n):return n.startswith(('Pickup |','Gripper • cantilever','Gripper • slider guide','Dock | heel','Cassette | printable comb'))
 # At full dock the tool references X=-80; it translates by -94 to park.
 for slot in range(1,7):
  dz=(4-slot)*7.5
  for fr,loaded in [(130,True),(188,False)]:
   s.frame_set(fr);lift.location.z=dz;bpy.context.view_layer.update();g=bpy.context.evaluated_depsgraph_get();order=[1,2,0]
   at=lambda objects:[mesh(o,g,order,cache) for o in objects]
   r=at(rack)
   for a in r:
    if not a['name'].startswith(('Stored slide','Frosted label field','Label • scan bars','Neighbour ','Shelved ','Stage label quiet')):continue
    z=(a['lo'][1]+a['hi'][1])/2;idx=round(4+(z-dz-156)/7.5)
    if idx==slot and slot!=4:relocated(a,dz,1)
   m=at(tool);fixed=r+at(keeper)
   if loaded:m.extend(at(glass))
   else:fixed.extend(at(glass))
   out.append(dict(slot=slot,phase='closed-jaw loaded' if loaded else 'open-jaw empty',frame=fr,travel_mm=[-94.,0.],**sweep(m,fixed,-94,0,lambda x,y:change(x) or change(y))))
   # Same jaws and payload after full X withdrawal. Move Y by +112 to the
   # stage lane. Reorder coordinates again so the ruled sweep is along Z.
   def turn(a,withdrawn):
    v=a['v'][:,[2,1,0]].copy()
    if withdrawn:v[:,0]-=94.
    return dict(name=a['name'],v=v,f=a['f'],lo=v.min(0),hi=v.max(0),tree=None)
   out.append(dict(slot=slot,phase='side transfer loaded' if loaded else 'side transfer empty',frame=fr,travel_mm=[0.,112.],
      **sweep([turn(a,True) for a in m],[turn(a,False) for a in fixed],0,112,lambda x,y:change(x) or change(y))))
 s.frame_set(164);g=bpy.context.evaluated_depsgraph_get();order=[0,1,2]
 at=lambda objects:[mesh(o,g,order,cache) for o in objects]
 out.append(dict(phase='parked full cassette index',frame=164,travel_mm=[-15.,22.5],**sweep(at(rack+glass),at(keeper+tool+stationary),-15,22.5,lambda x,y:change(x) or change(y))))
 return dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),method='Triangle endpoint surfaces and continuous ruled edges, reverse vertex crossings and initial containment; X approaches in both directions, frame 164 through all Z detents. Stop-face tangencies retained separately. Tests changed tool/keeper/rotor families against the cassette and tested access geometry; full-workstation unchanged donor has its own audit.',tests=out)
(P/'review/linear-sweeps.json').write_text(json.dumps(run(),indent=2)+'\n')
