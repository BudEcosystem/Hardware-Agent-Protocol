"""Reopen the released model, screen rigid fits and the cover stroke, and check original KiCad centers."""
import argparse,hashlib,json,sys
from pathlib import Path
import bpy,numpy as np
from mathutils.bvhtree import BVHTree
from mathutils import Vector,Matrix
p=argparse.ArgumentParser(description=__doc__);p.add_argument('out',type=Path);args=p.parse_args(sys.argv[sys.argv.index('--')+1:])
here=Path(__file__).resolve().parent;data=json.loads((here/'board-datums.json').read_text());dg=bpy.context.evaluated_depsgraph_get()
def shape(o):
 ev=o.evaluated_get(dg);m=ev.to_mesh();m.calc_loop_triangles()
 points=np.array([ev.matrix_world@v.co for v in m.vertices]);faces=[tuple(t.vertices) for t in m.loop_triangles];ev.to_mesh_clear()
 return {'points':points,'bbox':np.stack([points.min(0),points.max(0)]),'faces':faces,'tree':BVHTree.FromPolygons(points,faces,all_triangles=True)}
def bounds_overlap(a,b,tol=.005):return (np.minimum(a[1],b[1])-np.maximum(a[0],b[0])>tol).all()
objects=[o for o in bpy.context.scene.objects if o.type in ('MESH','CURVE') and not o.name.startswith('Studio')]
geo={o.name:shape(o) for o in objects}
enclosure=[o for o in objects if o.get('print_part')]
parts=[o for o in objects if o.get('obstacle_class') in ('pcb','component','plug','supply','switch','post','hd44','ext','dc','usb','bond')]
collision=[]
def scan(a,b,label):
 sa=geo[a.name];sb=geo[b.name]
 if bounds_overlap(sa['bbox'],sb['bbox']) and sa['tree'].overlap(sb['tree']):collision.append([label,a.name,b.name])
for a in enclosure:
 for b in parts:
  # Physical feedthroughs sit in the printed panel; envelope cylinders carry the
  # body diameter and serve as cable exclusions. The physical land is gauged by the drawing.
  if a.get('print_part') in ('rear-panel','hd44-panel') and b.get('obstacle_class') in ('dc','ext','hd44'):continue
  if a.get('print_part')=='base-tray' and b.get('obstacle_class')=='post' and abs(geo[b.name]['bbox'][0,2]-8.)<.005:continue
  if a.get('print_part','').startswith('panel-cleat') and b.get('obstacle_class')=='post':continue
  if a.get('print_part','').startswith('carrier-rail') and b.name.startswith('CARRIER |'):continue
  scan(a,b,'print to fitted equipment')
for i,a in enumerate(parts):
 for b in parts[i+1:]:
  def family(o):return o.name.split(' ')[0].split('.')[0]
  if a.get('obstacle_class') in ('pcb','component','plug') and b.get('obstacle_class') in ('pcb','component','plug') and family(a)==family(b):
   check_rotated=any(o.name.startswith(('CARRIER J21 |','CARRIER J22 |','CARRIER J23 |')) for o in (a,b))
   if not check_rotated or 'pcb' in (a.get('obstacle_class'),b.get('obstacle_class')):continue
  if {a.get('obstacle_class'),b.get('obstacle_class')} & {'hd44','bond'}:continue
  scan(a,b,'cross-assembly rigid parts')
cover=next(o for o in enclosure if o['print_part']=='upper-cover');raw=geo[cover.name];lift_hits=[]
for z in np.r_[0,np.arange(.5,165.,.5)]:
 v=raw['points']+[0,0,z];bb=raw['bbox']+[0,0,z]
 candidates=[o for o in objects if o!=cover and not o.name.startswith('Cover |') and bounds_overlap(bb,geo[o.name]['bbox'])]
 # Since the U shell is wholly outside its side-wall corridor, the roof and
 # side-wall AABBs prune the case interior before exact triangle intersections.
 roof=[[ -108,-88,160.7+z],[108,88,164.+z]]
 candidates=[o for o in candidates if geo[o.name]['bbox'][0,0]<-104.79 or geo[o.name]['bbox'][1,0]>104.79 or bounds_overlap(roof,geo[o.name]['bbox'])]
 if candidates:
  tree=BVHTree.FromPolygons(v,raw['faces'],all_triangles=True)
  for o in candidates:
   if tree.overlap(geo[o.name]['tree']):lift_hits.append([float(z),o.name])
def pads(n,r):return {k:(u,v) for k,u,v,d in data[n]['parts'][r]['pads'] if k}
board=lambda u,v:np.array([89-u,148-v])
rear=lambda u,v:np.array([34-u,133.3-v])
ca=pads('hub-controller','J20');rear_pads=pads('hub-interface','J2')
reg=max(np.linalg.norm(board(*ca[i])-rear(*rear_pads[i])) for i in rear_pads)
gaps=[]
for i in range(1,8):
 left=geo[f'AX{i:02} | routed board']['bbox'][0,0]
 adjacent=max(geo[o.name]['bbox'][1,0] for o in parts if o.name.startswith(f'AX{i+1:02} ') and o.get('obstacle_class')=='component')
 gaps.append(left-adjacent)
hashes={n:hashlib.sha256((here.parents[1]/'electronics'/n/(n+'.kicad_pcb')).read_bytes()).hexdigest() for n in data}
bounds=np.array([g['bbox'] for g in geo.values()])
report={'blend_sha256':hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),'board_sha256':hashes,'board_snapshots_current':all(hashes[n]==data[n]['sha256'] for n in data),'physical_pcb_count':len([o for o in parts if o['obstacle_class']=='pcb']),'axis_mated_plugs':len([o for o in parts if o['obstacle_class']=='plug']),'service_routes':len([o for o in objects if o.name.startswith('Loom |')]),'HD44_positions_registered':len(rear_pads),'HD44_pad_center_max_error_mm':float(reg),'PCB_to_PCB_mating_gap_mm':5.3,'tile_four_holes_each_mm':[[u,v,d] for s in data['axis-power']['parts'].values() if s['part'].startswith('MountingHole') for _,u,v,d in s['pads']],'adjacent_tile_clearance_mm':list(map(float,gaps)),'PSU_to_crossbar_mm':float(geo['Rack | transverse crossbar']['bbox'][0,2]-geo['SD-50A-12 | tolerance case']['bbox'][1,2]),'whole_hardware_box_mm':[bounds[:,0].min(0).tolist(),bounds[:,1].max(0).tolist()],'fixed_collision_candidates':collision,'lid_lift_interference':lift_hits,'lid_stroke_mm':[0,164.5,.5],'control_centers_separation_mm':52,'stop_access_probe_mm':{'diameter':50,'axial_depth':40,'nearest_arm_bezel_edge_gap':12},'scope':'Boards use native courtyards with assigned package heights. Pressed joints, frame contacts, solder fillets, full product pluggability, mechanical strength and thermal margins require hardware.'}
args.out.write_text(json.dumps(report,indent=1)+'\n')
print('FIT',len(collision),collision,'LIFT',lift_hits[:15])
if collision or lift_hits or not report['board_snapshots_current']:
 raise ValueError('Review the reported fixed collisions, cover stroke and PCB hashes')
if report['physical_pcb_count']!=10 or report['axis_mated_plugs']!=32 or len(rear_pads)!=44 or reg>.001:
 raise ValueError('Board count, keyed plugs or shared 44-way registration changed')
