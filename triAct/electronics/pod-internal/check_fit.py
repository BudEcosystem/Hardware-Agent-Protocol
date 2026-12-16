"""Run in Blender 4.5 with the PM15S cartridge open; write the integrated editable assembly and clearance report."""
import argparse
import hashlib
import importlib.util
import json
import math
import sys
from itertools import combinations
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE=Path(__file__).resolve().parent
SOURCE=HERE.parents[1]/'design/motor-cartridge'
spec=importlib.util.spec_from_file_location('cartridge_build',SOURCE/'build.py')
cartridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(cartridge)
base=cartridge.base
a=argparse.ArgumentParser(description=__doc__)
a.add_argument('--out',type=Path,default=HERE/'review')
args=a.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
out=args.out;out.mkdir(parents=True,exist_ok=True)
source_blend=Path(bpy.data.filepath)
assert source_blend.name=='PM15S-cartridge.blend'
native=json.loads((HERE/'review/geometry.json').read_text());parts=native['parts']
assert hashlib.sha256((HERE/'pod-internal.kicad_pcb').read_bytes()).hexdigest()==native['board_sha256']
def protected_geometry():
    # Rear termination bores are inside the existing illustrative jack insert.
    selected=sorted([o for o in bpy.context.scene.objects if o.type=='MESH'
                     and o.name.startswith(('Housing •','Handwheel •','Stay •','Cup •','Cable port • keyed','Release •'))],
                    key=lambda o:o.name)
    digest=hashlib.sha256()
    for o in selected:
        verts,faces,_=base.geometry(o);digest.update(o.name.encode())
        digest.update(np.asarray(verts,dtype='<f4').tobytes());digest.update(np.asarray(faces,dtype='<i4').tobytes())
    return len(selected),digest.hexdigest()
protected_before=protected_geometry()
for obj in list(bpy.context.scene.objects):
    if obj.name==cartridge.HEAD or 'VCNT2020 envelope' in obj.name:
        bpy.data.objects.remove(obj,do_unlink=True)
fixed=[o for o in bpy.context.scene.objects if o.type in ('MESH','CURVE') and not any('Bench gauges' in c.name for c in o.users_collection)]
green=('Internal controller / mask',(.05,.23,.16));black=('Internal controller / IC',(.05,.065,.075));gold=('Internal controller / termination',(.78,.56,.22))
blue=('Internal controller / field insulation',(.11,.36,.59));orange=('Internal controller / winding insulation',(.64,.28,.11))
z0=native['z_bottom_mm'];z1=z0+native['thickness_mm']
board=base.extrusion('Integrated PCB | 0.80 mm FR4',native['outline'],z0,z1)
base.boolean(board,base.extrusion('shaft cutter',native['bore'],z0-.4,z1+.4),'DIFFERENCE')
for d in parts.values():
    for pad in d['pads'].values():
        if pad['drill_mm']>0:
            x,y=pad['xy'];base.boolean(board,base.cyl('hole',x,y,pad['drill_mm']/2,z0-.35,z1+.35,40),'DIFFERENCE')
base.color(board,*green)
hardware=[]
for ref in ('H1','H2','H3'):
    if ref!='H3':continue
    x,y=parts[ref]['x_y']
    post=base.cyl('Third PCB mounting boss',x,y,1.75,21.15,z0)
    base.boolean(post,base.cyl('M1.6 thread pilot',x,y,.625,35.6,z0+.1),'DIFFERENCE')
    seat=bpy.data.objects[cartridge.SEAT]
    base.boolean(seat,post,'UNION')
    # The same nominal M1.6 fastener as both original read-head mounts.
    original=bpy.data.objects['Read head 1 | M1.6 screw']
    screw=original.copy();screw.data=original.data.copy();screw.name='Controller mount | third M1.6 screw'
    bpy.context.scene.collection.objects.link(screw)
    sx,sy=parts['H1']['x_y'];screw.location.x+=x-sx;screw.location.y+=y-sy
    hardware.append(screw)
fixed+=hardware
devices={}
for ref,d in parts.items():
    if ref.startswith('H'):continue
    x,y=d['x_y'];back=d['side']=='back'; h=d['height_mm']
    if ref in ('U8','U9'):
        ca=math.cos(math.radians(-60));sa=math.sin(math.radians(-60))
        outline=[(x+ca*u-sa*v,y+sa*u+ca*v) for u,v in ((-1.25,-1),(1.25,-1),(1.25,1),(-1.25,1))]
        obj=base.extrusion(ref+' | VCNT2020',outline,z0-.8,z0)
    elif ref.startswith(('J','TP')):continue
    else:
        x0,y0,x1,y1=d['xy_bounds']
        obj=cartridge.box(ref+' | '+d['part'],x0,x1,y0,y1,z0-h if back else z1,z0 if back else z1+h)
    devices[ref]=base.color(obj,*black)
# Plot real board contacts in both service and cable regions.
lands={}
for ref in ['J1','J2','J4']:
    for pin,pad in parts[ref]['pads'].items():
        x,y=pad['xy'];dia=.53 if ref=='J4' else .63
        land=base.cyl(ref+'.'+pin+' | land',x,y,dia,z1,z1+.025,40)
        if ref!='J4':
            base.boolean(land,base.cyl('drill',x,y,.335,z1-.1,z1+.15,40),'DIFFERENCE')
        base.color(land,*gold);lands[(ref,int(pin))]=land
def tube(name,points,r,material):
    data=bpy.data.curves.new(name,'CURVE');data.dimensions='3D';data.bevel_depth=r;data.bevel_resolution=3;data.resolution_u=14;data.use_fill_caps=True
    spline=data.splines.new('BEZIER');spline.bezier_points.add(len(points)-1)
    for bp,pt in zip(spline.bezier_points,points):
        bp.co=pt;bp.handle_left_type='AUTO';bp.handle_right_type='AUTO'
    obj=bpy.data.objects.new(name,data);bpy.context.scene.collection.objects.link(obj);base.color(obj,*material)
    return obj

lead_paths=json.loads((HERE/'lead-paths.json').read_text())
def fitted_lead(name,group,index,material):
    controls=np.asarray(lead_paths[group][index])
    t=np.linspace(0,1,161)
    def curve(n,pts):
        return np.stack([math.comb(n,i)*t**i*(1-t)**(n-i) for i in range(n+1)],axis=1)@pts
    coordinates=curve(5,controls)
    d=5*curve(4,np.diff(controls,axis=0)); dd=20*curve(3,np.diff(controls,n=2,axis=0))
    curvature=np.linalg.norm(np.cross(d,dd),axis=1)/np.linalg.norm(d,axis=1)**3
    data=bpy.data.curves.new(name,'CURVE');data.dimensions='3D';data.bevel_depth=.265;data.bevel_resolution=3;data.use_fill_caps=True
    spline=data.splines.new('POLY');spline.points.add(len(coordinates)-1)
    for point,v in zip(spline.points,coordinates):point.co=(*v,1.)
    obj=bpy.data.objects.new(name,data);bpy.context.scene.collection.objects.link(obj)
    obj['minimum_bend_radius_mm']=float(1/curvature.max());obj['conductor_OD_mm']=.53
    return base.color(obj,*material),coordinates
samples=[]
jack=bpy.data.objects['Cable port • recessed insulator']
links=[];tips=[];tails=[];jack_wires=[];fillets=[]
for i in range(6):
    theta=math.radians(30+i*60);x=2*math.cos(theta);z=32+2*math.sin(theta)
    base.boolean(jack,cartridge.axis_bore('contact bore',x,23.5,z,.272,(0,1,0),1.64),'DIFFERENCE')
    pin=cartridge.axis_bore('Jack pin %d | rear solder tail'%(i+1),x,23.22,z,.265,(0,1,0),1.80);base.color(pin,*gold);tails.append(pin)
    if i==5:continue
    jack_wires.append(tube(f'Field {i+1} | rear solder joint',[(x,22.28,z),(x,22.73,z)],.135,gold))
    px,py=parts['J1']['pads'][str(i+1)]['xy']
    link,points=fitted_lead('Field %d | insulated pigtail'%(i+1),'field',i,blue)
    assert np.linalg.norm(points[0]-[x,22.31,z])<.001 and np.linalg.norm(points[-1]-[px,py,z0-.62])<.001
    links.append(link);samples.append(points)
    tips.append(tube('Field %d | stripped tip'%(i+1),[(px,py,z0-.64),(px,py,z1+.25)],.135,gold))
for i in range(4):
    x,y=base.xy(-14,8.25);z=33.5-i*1.05;px,py=parts['J2']['pads'][str(i+1)]['xy']
    link,points=fitted_lead('Motor %d | continuous insulated lead'%(i+1),'motor',i,orange)
    assert np.linalg.norm(points[0]-[x,y,z])<.001 and np.linalg.norm(points[-1]-[px,py,z0-.62])<.001
    links.append(link);samples.append(points)
    tips.append(tube('Motor %d | stripped tip'%(i+1),[(px,py,z0-.64),(px,py,z1+.25)],.135,gold))
for ref,n in [('J1',5),('J2',4)]:
    for i in range(1,n+1):
        x,y=parts[ref]['pads'][str(i)]['xy']
        fillets.append(base.color(base.cyl(f'{ref}.{i} | solder fillet',x,y,.51,z1+.008,z1+.18,40),*gold))
bpy.context.view_layer.update()
def volume(obj):
    obj=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh=obj.to_mesh();mesh.calc_loop_triangles()
    verts=[obj.matrix_world@v.co for v in mesh.vertices];tri=[tuple(t.vertices) for t in mesh.loop_triangles]
    flat=np.array(verts);tree=BVHTree.FromPolygons(verts,tri,all_triangles=True)
    obj.to_mesh_clear()
    return verts,flat.min(0),flat.max(0),tree
groups=[board,*devices.values(),*links,*tips,*tails,*jack_wires,*fillets,*lands.values()]
geoms={o.name:volume(o) for o in groups+fixed}
def collide(x,y):
    vx,lo,hi,bx=geoms[x.name];vy,ql,qh,by=geoms[y.name]
    if (hi<ql-.001).any() or (qh<lo-.001).any():return False
    if bx.overlap(by):return True
    # Handle complete containment even when there is no intersecting triangle.
    for v,tree in ((vx[0],by),(vy[0],bx)):
        hit,n,_,d=tree.find_nearest(v)
        if hit is not None and (v-hit).dot(n)<-.004:return True
    return False
intentional=[];hard=[]
def register(x,y,allowed=False):
    if collide(x,y):
        (intentional if allowed else hard).append([x.name,y.name])
for obj in [board,*devices.values(),*links,*tips,*tails]:
    for item in fixed:
        if item.type=='CURVE' and not 'Insulated lead' in item.name:continue
        if obj==board and (item.name==cartridge.SEAT or 'M1.6 screw' in item.name):
            register(obj,item,True);continue
        allowed=False
        if obj in links and obj.name.startswith('Motor'):
            allowed=item.name==('Terminal '+obj.name.split()[1]+' | Insulated lead')
        if obj in tails:
            nn=tails.index(obj)
            allowed=item.name==('Cable port • keyed signal/power pin'+('.%03d'%nn if nn else '')) or item==jack
        register(obj,item,allowed)
for x,y in combinations(links,2):register(x,y)
for x in links+tips:
    for y in devices.values():register(x,y)
    register(x,board)
for i,link in enumerate(links):
    for j,tip in enumerate(tips):register(link,tip,i==j)
    for j,tail in enumerate(tails):register(link,tail,i<5 and i==j)
for i,joint in enumerate(jack_wires):
    assert collide(joint,tails[i]) and collide(joint,links[i]), joint.name
    for j,tail in enumerate(tails):register(joint,tail,j==i)
    for j,link in enumerate(links):register(joint,link,j==i)
    for j,other in enumerate(jack_wires):
        if i<j:register(joint,other)
for i,fillet in enumerate(fillets):
    pad=lands[('J1',i+1)] if i<5 else lands[('J2',i-4)]
    assert collide(fillet,pad) and collide(fillet,tips[i]), fillet.name
    register(fillet,pad,True);register(fillet,tips[i],True)
    for item in [*fixed,*devices.values()]:register(fillet,item)
for x,y in combinations(devices.values(),2):register(x,y)
# Axisymmetric conservative envelopes around the gear/shaft and both clutch extremes.
sweeps=[base.cyl('audit | driven gear full rotation',0,0,12.15,25.4,29.2),
        base.cyl('audit | collar and dogs through full stroke',0,0,5.65,28.95,36.41),
        cartridge.box('audit | selector external arm stroke',6.8,26.65,-1.50,1.50,31.39,35.78)]
for s in sweeps:
    geoms[s.name]=volume(s)
    for o in [board,*devices.values(),*links,*tips]:register(o,s)
    bpy.data.objects.remove(s,do_unlink=True)
inflation_hits=[]
for r,obj in devices.items():
    v,lo,hi,tree=geoms[obj.name]
    # An axis-aligned envelope of each already conservative package courtyard.
    grow=.15
    probe=cartridge.box('inflated '+r,lo[0]-grow,hi[0]+grow,lo[1]-grow,hi[1]+grow,lo[2]-grow,hi[2]+grow)
    bpy.context.view_layer.update()
    geoms[probe.name]=volume(probe)
    for hardware_item in fixed:
        if collide(probe,hardware_item):inflation_hits.append([r,hardware_item.name])
    bpy.data.objects.remove(probe,do_unlink=True)
minimum_gap=float('inf')
for a,b in combinations(samples,2):
    # Distance between continuous polylines is at least node distance less half
    # each segment's maximum endpoint spacing.
    distances=np.linalg.norm(a[:,None,:]-b[None,:,:],axis=2)
    gap=distances.min()-.5*np.max(np.linalg.norm(np.diff(a,axis=0),axis=1))-.5*np.max(np.linalg.norm(np.diff(b,axis=0),axis=1))-.53
    minimum_gap=min(minimum_gap,float(gap))
assert protected_geometry()==protected_before
result={'protected_housing_wheel_mount_cup_selector_mesh_count':protected_before[0], 'protected_geometry_sha256_before_and_after':protected_before[1], 'cartridge_input_sha256':hashlib.sha256(source_blend.read_bytes()).hexdigest(),'pcb_sha256':native['board_sha256'],
        'sensed_track_radius_mm':7.,'sensor_center_separation_deg':33.75,'sensor_center_chord_mm':2*7*math.sin(math.radians(33.75/2)),
        'nominal_optical_face_to_mark_mm':.50,'substrate_z_mm':[39.84,40.64],
        'devices_screened':len(devices),'field_and_motor_insulated_cores':len(links),'retained_items':len(fixed),'minimum_interlead_jacket_gap_mm_lower_bound':round(minimum_gap,4),
        'minimum_formed_lead_bend_radius_mm':round(min(link['minimum_bend_radius_mm'] for link in links),4),
        'package_expansion_mm_per_face':.15,'expanded_package_contacts_with_retrofit':inflation_hits,
        'front_and_rear_soldered_field_joins':5,'motor_pads_joined_to_motor_leads':4,'intended_paired_contacts':intentional,'unexpected_contacts':hard}
(out/'packaging.json').write_text(json.dumps(result,indent=2)+'\n')
if hard or inflation_hits:
    print('HARD',json.dumps(hard,indent=2))
    raise RuntimeError(f'{len(hard)} unexpected contacts')
# Prototype seat STL contains the original cartridge and the newly joined threaded pilot boss.
base.export_stl(bpy.data.objects[cartridge.SEAT],out/'three-post-seat.stl')
collection=bpy.data.collections.new('Integrated controller • board and leads')
bpy.context.scene.collection.children.link(collection)
for obj in [board,*devices.values(),*links,*tips,*tails,*jack_wires,*fillets,*lands.values()]:
    for c in list(obj.users_collection):c.objects.unlink(obj)
    collection.objects.link(obj)
# Select the PCB on open so the assembly can be isolated with the collection.
bpy.ops.object.select_all(action='DESELECT');board.select_set(True);bpy.context.view_layer.objects.active=board
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str((out/'Integrated-pod.blend').resolve()),compress=True)
print('PASS',len(devices),'parts and',len(links),'insulated leads')
