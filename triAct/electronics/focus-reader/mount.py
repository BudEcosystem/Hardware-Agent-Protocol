"""Build a four-point, fixed bench mount for the USB reader from its KiCad mechanical datums."""
import hashlib,importlib.util,json,math
from pathlib import Path
import bpy,bmesh
from mathutils import Vector
here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('solid',here.parents[1]/'design/motor-fit/build.py')
solid=importlib.util.module_from_spec(spec);spec.loader.exec_module(solid)
out=here/'review';data=json.loads((out/'board-datums.json').read_text())
bpy.ops.wm.read_factory_settings(use_empty=True);scene=bpy.context.scene;scene.unit_settings.system='METRIC';scene.unit_settings.scale_length=.001
assembly=bpy.data.collections.new('Focus reader • fixed bench tray');scene.collection.children.link(assembly)
def finish(obj,mat):
 for c in list(obj.users_collection):c.objects.unlink(obj)
 assembly.objects.link(obj);obj.data.materials.append(mat);return obj
def mat(name,rgb):
 m=bpy.data.materials.new(name);m.diffuse_color=(*rgb,1);m.use_nodes=True;m.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value=(*rgb,1);return m
dark=mat('Reader graphite',(.045,.065,.073));green=mat('Reader PCB',(.025,.18,.125));black=mat('Reader black',(.02,.025,.03));metal=mat('Reader metal',(.43,.51,.55));ivory=mat('Reader ivory',(.86,.84,.73))
def box(n,x0,x1,y0,y1,z0,z1,m=dark):
 return finish(solid.extrusion(n,[(x0,y0),(x1,y0),(x1,y1),(x0,y1)],z0,z1),m)
def cyl(n,x,y,lo,hi,r,m=dark,seg=40):
 bpy.ops.mesh.primitive_cylinder_add(vertices=seg,radius=r,depth=hi-lo,location=(x,y,(lo+hi)/2))
 o=bpy.context.object;o.name=n;return finish(o,m)
def cut(body,tool):solid.boolean(body,tool,'DIFFERENCE')
def join(body,tool):solid.boolean(body,tool,'UNION')
def outline(w,h,r):
 pts=[]
 for x,y,phase in ((w/2-r,h/2-r,0),(-w/2+r,h/2-r,90),(-w/2+r,-h/2+r,180),(w/2-r,-h/2+r,270)):
  for i in range(11):
   a=math.radians(phase+i*9);pts.append((x+r*math.cos(a),y+r*math.sin(a)))
 return pts
def tr(u,v):return (u-25,32-v)
tray=finish(solid.extrusion('Reader | anchored bench tray',outline(68,82,5),0,3),dark)
board=finish(solid.extrusion('Reader | 50 × 64 mm routed PCB',[tr(*q) for q in data['outline']],9.0,10.6),green)
mounts=[]
for ref,part in data['parts'].items():
 if ref.startswith('H'):
  pin,u,v,dr=part['pads'][0];x,y=tr(u,v)
  join(tray,cyl('Boss',x,y,2.8,9.0,3.25));cut(tray,cyl('M2.5 tap',x,y,2,9.5,1.04))
  cut(board,cyl('Clearance',x,y,8.7,11.,dr/2))
  cyl('Reader | M2.5 cheesehead',x,y,10.60,12.05,2.2,metal);mounts.append([round(x,2),round(y,2)])
  continue
 if ref=='U1':continue
 (u,v),(U,V)=part['bbox']; x0,y1=tr(u,v);x1,y0=tr(U,V)
 h=(6.0 if ref.startswith('J') else 4.10 if ref=='L1' else 2.30 if ref.startswith('D') else 1.75 if ref in ('C4','C5') else 1.45 if ref[0] in 'UQ' else .9)
 zb,zt=(9.-h,9.) if part['bcu'] else (10.6,10.6+h)
 box(f'{ref} | '+part['part'],x0,x1,y0,y1,zb,zt,ivory if ref.startswith('J') else black)
 if ref.startswith('J'):
  for pn,uu,vv,d in part['pads']:
   x,y=tr(uu,vv);cyl(f'{ref} | pin {pn}',x,y,16.4,16.82,.22,metal,12)
# Create the tall removable module, USB shell and button distinctly; the pin header is its support.
u,v=data['parts']['U1']['xy'];cx,cy=tr(u,v)
for dx in (-8.89,8.89):box('Pico H | 20-contact socket',cx+dx-1.3,cx+dx+1.3,cy-25.4,cy+25.4,10.6,19.1,black)
box('Pico H | RP2040 module',cx-10.5,cx+10.5,cy-25.5,cy+25.5,19.1,20.1,green)
box('Pico H | Micro USB facing upper board edge',cx-3.9,cx+3.9,cy+20.5,cy+25.75,20.1,22.95,metal)
box('Pico H | RP2040',cx-3.7,cx+3.7,cy-3.7,cy+3.7,20.1,21.2,black)
box('Pico H | BOOTSEL',cx+3.0,cx+5.9,cy+8.4,cy+12.5,20.1,22.0,ivory)
# Open sides keep the four wired leads and boot/reset accessible. Through slots accept bench
# restraint straps; an existing nonmoving service surface can instead use the external screws.
for x in (-31.,31.):
 for y in (-15,15):
  cut(tray,box('Tie slot',x-1.,x+1.,y-4.8,y+4.8,-1,4))
for x in (-23,23):
 for y in (-37.,37.):cut(tray,cyl('Bench M3 clearance',x,y,-1.,4.,1.65))
for x in (-30.,30.):
 for y in (-32.,32.):
  join(tray,cyl('Guard pillar',x,y,2.9,14.0,2.1))
solid.export_stl(tray,out/'reader-tray.stl')
bm=bmesh.new();bm.from_mesh(tray.data);nonman=sum(not e.is_manifold for e in bm.edges);bm.free();assert nonman==0
# This assembly is local. workstation.py places it on the fixed bench behind the stand.
bpy.context.preferences.filepaths.save_version=0
scene.name='Fixed focus reader';bpy.ops.wm.save_as_mainfile(filepath=str(out/'Focus-reader.blend'),compress=True)
desc={'board_sha256':data['sha256'],'blend_sha256':hashlib.sha256((out/'Focus-reader.blend').read_bytes()).hexdigest(),'stl_sha256':hashlib.sha256((out/'reader-tray.stl').read_bytes()).hexdigest(),'outside_mm':[68,82,22.95],'PCB_mm':[50,64,1.6],'mount_holes_mm':mounts,'board_floor_clearance_mm':6.0,'bottom_inductor_to_tray_floor_mm':1.9,'THT_tail_allowance_mm':2.0,'nonmanifold_edges':nonman,'desk_origin_proposal_mm':[209,118,0],'scope':'On-bench tray. The optical and SPDT devices remain mounted to the stand independently. Purchased lead lengths, real plug housings, screw engagement and tolerance require parts.'}
(out/'tray-fit.json').write_text(json.dumps(desc,indent=2)+'\n')
