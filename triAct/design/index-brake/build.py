"""Build the load-side cassette arrestor in the saved installed workstation (Blender mm)."""
import hashlib
import importlib.util
import math
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / 'review'
OUT.mkdir(exist_ok=True)
spec = importlib.util.spec_from_file_location('solid', HERE.parent / 'motor-fit/build.py')
solid = importlib.util.module_from_spec(spec)
spec.loader.exec_module(solid)
source = Path(bpy.data.filepath)
scene = bpy.context.scene
assert scene.name == 'Installed workstation'
scene.frame_set(164)
source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
collection = bpy.data.collections.new('Index brake • load-side cassette arrestor')
scratch = bpy.data.scenes.new('Index tooling workspace')
bpy.context.window.scene=scratch
scratch.collection.children.link(collection)
for name in ('Magazine location','Magazine Z indexing carriage','Workstation • sand shell','Workstation • floating sole','Lift • receiver carriage'):
    scratch.collection.objects.link(bpy.data.objects[name])
bpy.context.view_layer.update()
lift = bpy.data.objects['Magazine Z indexing carriage']
palette = {'steel': (.40,.49,.53), 'body': (.10,.15,.16), 'brass': (.64,.40,.15),
           'orange': (.91,.25,.055), 'black': (.035,.045,.05), 'ivory': (.80,.81,.72),
           'copper': (.54,.25,.12), 'PCB': (.035,.28,.21)}
materials = {}
for k,col in palette.items():
    mat = bpy.data.materials.new('Index brake | '+k)
    mat.diffuse_color = (*col,1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*col,1)
    shader.inputs['Metallic'].default_value = .6 if k in ('steel','brass','copper') else .12
    materials[k]=mat

def keep(o,name,group='static',material='steel'):
    o.name = 'Brake | '+name
    for c in list(o.users_collection):
        c.objects.unlink(o)
    collection.objects.link(o)
    o.data.materials.clear()
    o.data.materials.append(materials[material])
    o.color=materials[material].diffuse_color
    o['classification']=group
    return o

def box(n,x0,x1,y0,y1,z0,z1,g='static',m='steel'):
    return keep(solid.extrusion(n,[(x0,y0),(x1,y0),(x1,y1),(x0,y1)],z0,z1),n,g,m)

def cyl(n,a,b,r,g='static',m='steel',sides=48):
    a,b=Vector(a),Vector(b)
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides,radius=r,depth=(b-a).length,location=(a+b)*.5)
    o=bpy.context.object
    o.rotation_euler=(b-a).to_track_quat('Z','Y').to_euler()
    bpy.context.view_layer.update()
    return keep(o,n,g,m)

def X(n,x0,x1,y,z,r,*args):
    return cyl(n,(x0,y,z),(x1,y,z),r,*args)

def Z(n,x,y,z0,z1,r,*args):
    return cyl(n,(x,y,z0),(x,y,z1),r,*args)

def yz_profile(name,x0,x1,profile,group,material):
    vs=[(x,y,z) for x in (x0,x1) for y,z in profile]
    n=len(profile)
    faces=[tuple(reversed(range(n))),tuple(range(n,2*n))]
    faces.extend((j,(j+1)%n,(j+1)%n+n,j+n) for j in range(n))
    area=sum(profile[j][0]*profile[(j+1)%n][1]-profile[(j+1)%n][0]*profile[j][1] for j in range(n))
    if area<0:faces=[tuple(reversed(f)) for f in faces]
    return keep(solid.mesh(name,vs,faces),name,group,material)

def cut(o,t): return solid.boolean(o,t,'DIFFERENCE')
def union(o,t): return solid.boolean(o,t,'UNION')

def wire(n,pts,rad,g='static',m='steel'):
    curve=bpy.data.curves.new(n,'CURVE');curve.dimensions='3D'
    curve.bevel_depth=rad;curve.bevel_resolution=3;curve.use_fill_caps=True
    s=curve.splines.new('POLY');s.points.add(len(pts)-1)
    for point,p in zip(s.points,pts):point.co=(*p,1)
    o=bpy.data.objects.new(n,curve);collection.objects.link(o)
    return keep(o,n,g,m)

def spring(n,a,b,od,diam,turns,axis,g):
    """Rendered spring axis starts and ends half a wire diameter inside the seats."""
    start,end=Vector(a),Vector(b)
    u=Vector((0,1,0));v=Vector((0,0,1)) if axis=='X' else Vector((1,0,0))
    axial=(end-start).normalized();start+=axial*diam/2;end-=axial*diam/2
    pts=[]
    for i in range(turns*18+1):
        t=i/(turns*18)
        pts.append(start+(end-start)*t+(u*math.cos(t*math.tau*turns)+v*math.sin(t*math.tau*turns))*(od-diam)/2)
    return wire(n,pts,diam/2,g,'copper')

def parent_keep(o,p):
    bpy.context.view_layer.update()
    w=o.matrix_world.copy();o.parent=p;o.matrix_world=w

def pivot(name):
    p=bpy.data.objects.new('Brake | '+name,None);collection.objects.link(p)
    p.empty_display_size=1.3
    return p

dog=pivot('dog stroke in +X');dog['stroke_mm']=2.45;dog['state']='X=0 applied; X=2.45 free'
base=bpy.data.objects['Workstation • sand shell'];sole=bpy.data.objects['Workstation • floating sole']
receiver=bpy.data.objects['Lift • receiver carriage']
# Keep every original moving datum, spindle, nut and guide. Drill only the revised sibling.
foot=box('folded base foot',-46,12,-176,-126,18,21.2,'static','body')
heat=box('coil sink and anchor column',-8.75,-5.55,-185.1,-108.9,21.12,124,'static','steel')
union(foot,heat)
cut(foot,box('front shell undercut',-9.0,-5.3,-122.,-108.,0.,45.))
# Rack landing spring ledge plus positive upper travel end on a fixed external rib.
union(foot,box('lower anvil shelf',-36,-7,-177,-161.4,89.65,92.85))
union(foot,box('upper stop rib',-13,-7.7,-173,-165,118,150.6))
union(foot,box('upper stop roof',-33,-9,-173,-165,149.25,152.25))
# At frame 1 the positive contact comes 0.75 mm above slot 1. Mount stud axes clear the rack.
for yy in (-158,-172):
    for ob in (base,sole,foot):cut(ob,Z('drill',-42,yy,-3,24,1.68))
    Z('M3 retained fastener',-42,yy,1.1,21.2,1.47)
    Z('M3 head',-42,yy,21.2,23.95,2.7,'static','black')
    n=Z('M3 backing nut',-42,yy,.83,3.5,3.17,'static','steel',6)
    cut(n,Z('tap envelope',-42,yy,.5,3.6,1.49))
for yy in (-173,-129):
    standoff=Z('bench standoff',7,yy,.2,18,3,'static','body')
    union(standoff,Z('bench foot',7,yy,.06,.9,3.8,'static','black'))
cut(foot,X('coil bulkhead bore',-10,-4,-147,85,7.25))
# Cut the 2.50-mm pitch pockets from a single 10-mm-thick steel rack.
rack=box('machined vertical rack',-45,-40,-150.5,-143.5,51,126,'lift','steel')
for j in range(-12,13):
    z=85+j*2.5-.495
    cut(rack,box('rack opening',-42.4,-39.5,-152.5,-141.5,z-.82,z+.82))
# Underside carriage hanger; the catcher has an independent tie to the host.
hanger=box('rack attachment flange',-45,-38.2,-154.9,-137.2,122,126,'lift','steel')
union(rack,hanger)
shoulder=box('independent receiver landing bar',-45,-14,-162.8,-155.1,122,126,'lift','brass')
union(shoulder,box('catcher contact finger',-31.4,-14.8,-170.5,-159.2,122,126))
for o,holes in ((rack,[(-41.8,-139.4),(-41.8,-152.9)]),(shoulder,[(-43,-160.1),(-40,-157.1)])):
    for x,y in holes:
        # One side has a shallow overlapping flange; drill both all the way through.
        for b in (rack,shoulder):
            cut(b,Z('clearance',x,y,121.8,126.3,1.20))
        cut(receiver,Z('receiver blind thread',x,y,125.95,129.25,1.03))
        Z('M2 hanger screw',x,y,122,129.0,.97,'lift')
        Z('M2 hanger screw head',x,y,120.1,122,1.82,'lift','black')
# A separate nose is retained after a deep drop. The normal six positions clear both leaves.
union(shoulder,box('anti-rebound tab arm',-31.3,-15,-177.0,-168.5,123.8,125.85))
union(shoulder,box('anti-rebound vertical link',-31.3,-15,-177.0,-175.8,121.45,125.75))
union(shoulder,box('anti-rebound tongue',-31.3,-15,-178.6,-175.9,121.45,122.0))
for x in (-28.3,-19.0):
    union(foot,box('leaf support',x-3.3,x+3.3,-182.,-161.5,80.,82.4))
    union(foot,box('leaf seated backstop',x-3.3,x+3.3,-182,-180.50,81.,86.3))
    leaf=yz_profile('anti-rebound spring leaf',x-3.4,x+3.4,[
        (-180.50,82.4),(-179.70,82.4),(-179.70,105.48),(-177.85,105.48),
        (-177.85,105.61),(-179.70,106.20),(-180.50,106.20)],'static','copper')
    for ob in (leaf,foot):cut(ob,cyl('clamp screw hole',(x,-182.4,84.7),(x,-179.1,84.7),1.06))
    cyl('leaf clamp screw',(x,-181.85,84.7),(x,-179.70,84.7),.96)
    cyl('leaf clamp head',(x,-179.70,84.7),(x,-178.3,84.7),1.72,'static','black')
    # A specimen fixture can reproduce the proof travel time without moving the host.
    basis=leaf.shape_key_add(name='Rest')
    flex=leaf.shape_key_add(name='Manual catch release — 1.1 mm')
    for i,v in enumerate(leaf.data.vertices):
        t=max(0,min(1,(v.co.z-86.3)/(105.48-86.3)))
        flex.data[i].co.y-=1.1*t*t*(3-t)/2
# Guided steel lower landing plate. Four retainers react the spring preload.
cap=box('lower catcher plate',-36.0,-10.0,-175.7,-161.6,103.35,106.35,'catch','brass')
for x in (-30.5,-23,-15.5):
    spring('LCM110C 03 music wire',(x,-169,92.85),(x,-169,103.35),6,1.1,4,'Z','catch')
for x in (-34.1,-12):
    for yy in (-173.4,-164.7):
        cut(cap,Z('sliding guide',x,yy,102.8,106.8,1.09))
        cut(foot,Z('guide blind tapped hole',x,yy,90.1,93,0.98))
        Z('captured shoulder pin',x,yy,90.2,106.35,.94)
        Z('cap upper fastener head',x,yy,106.35,107.9,1.68,'static','black')
for x in (-26.7,-19.2):
    Z('hard stop below cap',x,-173.,92.85,101.15,1.45)
# Machined dog body held by boxway. Vertical load closes into full-width lower guide shoe.
blade=box('dog with steel tongue',-41.55,-29.9,-150.4,-143.6,84.675,85.325,'dog','brass')
union(blade,box('dog load section',-39.82,-30,-150.4,-143.6,83.20,86.80))
union(blade,box('dog crossbar',-32.5,-30.3,-162.15,-131.85,82.8,87.2))
cut(blade,X('clevis sweep pocket',-31.68,-24.5,-147,85,4.04))
union(blade,box('clevis draw tongue',-30.5,-24.7,-147.84,-146.16,83.35,86.65))
cut(blade,cyl('clevis cross pin bore',(-26.8,-149,85),(-26.8,-145,85),1.20))
guide=box('hardened dog guide',-39.15,-32.5,-152.7,-141.3,81.25,88.75,'static','body')
cut(guide,box('dog sliding bore',-39.3,-32.4,-150.55,-143.45,83.05,86.95))
# Guide cantilever is integral with the rear plate; two beams pass outside spring rows.
for yy in (-162.,-132.):
    union(foot,box('guide support beam',-39.0,-8.5,yy-1.25,yy+1.25,79.0,81.4))
union(foot,box('guide support bridge',-39.,-33.,-163.1,-130.9,79.0,81.25))
# Integral hardened guide is bolted through its two narrow side cheeks to the bridge.
for yy in (-151.55,-142.45):
    cut(guide,Z('M2 counterbore',-36,yy,87.3,89,1.0))
    cut(guide,Z('M1.4 guide clearance',-36,yy,80.8,88,0.76))
    cut(foot,Z('M1.4 guide tap',-36,yy,79.4,81.45,.72))
    Z('guide screw',-36,yy,79.5,87.3,.66)
    Z('guide screw head',-36,yy,87.3,88.6,.94,'static','black')
for yy in (-159.1,-134.9):
    union(foot,X('brass spring seat',-12.4,-8.6,yy,85,2.58))
    X('spring pilot',-16.0,-12.4,yy,85,1.65)
    X('dog spring pilot',-30.3,-26.7,yy,85,1.65,'dog')
    spring('LCM035B 09 music wire',(-30.30,yy,85),(-12.4,yy,85),4.60,.35,7,'X','bias')
housing=X('Ledex 195204-230 body',-5.30,34.07,-147,85,9.78,'static','black')
nose=X('Ledex 9-16 UNF nose',-14.82,-5.30,-147,85,7.12,'static','steel')
shim=X('coil seating shim',-5.55,-5.30,-147,85,9.78)
cut(shim,X('shim bore',-5.65,-5.2,-147,85,7.24))
cut(housing,X('lead exit',33.15,34.2,-147,82,1.05))
for ob in (housing,nose):
    cut(ob,X('armature bore',-31,6,-147,85,3.99))
nut=X('Ledex bulkhead jam nut',-12.9,-8.75,-147,85,10.2,'static','brass',6)
cut(nut,X('thread envelope',-13,-8.65,-147,85,7.22))
arm=X('Ledex moving clevis',-31.58,1.8,-147,85,3.90,'dog','steel')
cut(arm,box('clevis slot',-31.65,-21.9,-148.17,-145.83,80.8,89.2))
cut(arm,cyl('cross bore',(-26.8,-152,85),(-26.8,-142,85),1.21))
cyl('2.30 mm clevis crosspin',(-26.8,-151,85),(-26.8,-143,85),1.15,'dog','steel')
# Compact through-beam sensors on two independent parallel vanes fixed to the dog.
board=box('endpoint reader PCB',-36,-18,-161.3,-132.7,91.25,92.25,'static','PCB')
for x,y in ((-33.5,-159),(-20.3,-135.0)):
    cut(board,Z('PCB hole',x,y,91.0,92.5,1.15))
    union(foot,box('PCB support arm',x-1.8,-8.5,y-1.8,y+1.8,88.3,89.8))
    cut(foot,Z('PCB screw pilot',x,y,89.1,89.95,.98))
    collar=Z('PCB stand-off',x,y,89.8,91.25,1.7)
    cut(collar,Z('hole',x,y,89.6,91.5,1.05))
    Z('PCB screw',x,y,89.3,92.25,.96)
    Z('PCB screw head',x,y,92.25,93.6,1.8,'static','black')
for yy,offset,tag in ((-154.6,0.,'applied'),(-139.4,2.45,'released')):
    # Head packages are mounted on underside, with central slot opening downward.
    xx=-28.0
    fork=box(tag+' EE-SX1320',xx-2,xx+2,yy-2.55,yy+2.55,87.25,91.25,'static','black')
    cut(fork,box('2mm optical slot',xx-2.05,xx+2.05,yy-1,yy+1,87.15,90.25))
    cut(blade,box('vane receiver',-31.51,-24.09,yy-.165,yy+.165,86.29,87.31))
    flag=box(tag+' window vane',-31.5,-24.1,yy-.15,yy+.15,86.85,89.95,'dog','copper')
    cut(flag,box('wire EDM optical aperture',xx-offset-.375,xx-offset+.375,yy-.25,yy+.25,87.8,89.80))
    union(flag,box('vane stake',-31.5,-30.4,yy-.16,yy+.16,86.3,87.3))
for xy in [(-24.0,-154.),(-24.0,-140.3),(-30.0,-155.6)]:
    box('signal conditioning',xy[0]-1.1,xy[0]+1.1,xy[1]-.7,xy[1]+.7,92.25,93.15,'static','black')
# One printable removable connector strain relief, and the two local cable ends.
clamp=box('field pigtail clamp',-5.55,.0,-165,-159,93.,107.,'static','orange')
for z in (96.,104.):
    cut(clamp,X('M2.5 clearance',-5.8,.3,-162,z,1.37))
    cut(foot,X('M2.5 clearance',-8.9,-5.4,-162,z,1.37))
    X('clamp fastener',-8.7,.04,-162,z,1.2)
    X('clamp screw cap',.04,1.9,-162,z,2.2,'static','black')
cut(clamp,box('tie slot',-3.5,-1.6,-165.1,-158.9,98.8,101.2))
wire('coil flying lead',[(33.5,-147,82),(37,-147,82),(41,-150,82),(42,-154,85),(40,-158,89),(31,-161,94),(9,-162,100),(1,-162,100)],.9,'static','black')
# Local ends only. The bench loom must be cut to length after installation.
for o in list(collection.objects):
    g = o.get('classification')
    if g=='lift':parent_keep(o,lift)
    if g=='dog':parent_keep(o,dog)
    if g=='bias':
        # Global-X curve transform fixes the stationary spring seat as the dog retracts.
        var=o.driver_add('scale',0).driver;v=var.variables.new();v.name='u';v.targets[0].id=dog;v.targets[0].data_path='location[0]';var.expression='1-u/17.9'
        var=o.driver_add('location',0).driver;v=var.variables.new();v.name='u';v.targets[0].id=dog;v.targets[0].data_path='location[0]';var.expression='-12.4*u/17.9'
# Removable PETG drilling template and handling coupon; steel is required for the working rack/dog.
solid.export_stl(clamp,OUT/'pigtail-clamp.stl')
gauge=box('service drill guide',-45.8,-37.2,-175.8,-153.2,0,4.0,'tool','orange')
for yy in (-158,-172):cut(gauge,Z('drill guide sleeve',-42,yy,-.2,4.2,1.68))
solid.export_stl(gauge,OUT/'base-drill-guide.stl');bpy.data.objects.remove(gauge,do_unlink=True)
# A full-size three-pocket steel-fit coupon is printable as a gauge only.
coupon=box('three-pocket fit gauge',-45,-40,-150.5,-143.5,80.2,89.8,'tool','orange')
for j in (-1,0,1):
    z=85+j*2.5-.495
    cut(coupon,box('gauge pocket',-42.4,-39.5,-151,-143,z-.82,z+.82))
# Lay its broad machined side on the bed so the measuring edges are formed in XY.
coupon.rotation_euler.x=math.pi/2
solid.export_stl(coupon,OUT/'three-pocket-fit-gauge.stl');bpy.data.objects.remove(coupon,do_unlink=True)
# Return the review to the installed geometry, saved at the applied slot-04 position.
bpy.context.window.scene=scene
scene.collection.children.link(collection)
bpy.data.scenes.remove(scratch)
overview=scene.camera
cam=bpy.data.cameras.new('Index brake service lens')
camera=bpy.data.objects.new('Index brake service camera',cam)
scene.collection.objects.link(camera)
target=Vector((-29,-149,87))
camera.location=target+Vector((-58,-161,76))
camera.rotation_euler=(target-camera.location).to_track_quat('-Z','Y').to_euler()
cam.type='ORTHO';cam.ortho_scale=132
scene['workstation_overview_camera']=overview.name
scene.camera=camera
scene['index_brake_source_sha256']=source_sha;scene['index_brake_travel_mm']=[-15.,22.5]
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(OUT/'Index-brake.blend'),compress=True)
