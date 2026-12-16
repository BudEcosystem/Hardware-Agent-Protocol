"""Integrate the real objective carrier with a derivative of the released covered workstation."""
import bpy,hashlib,json,math,sys
import numpy as np
from pathlib import Path
from mathutils import Vector
P=Path(__file__).resolve().parent
g=Path(sys.argv[sys.argv.index('--')+1])
parent=P.parent/'loader-cover/review/Covered-field-workstation.blend'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(parent)==json.loads((P.parent/'loader-cover/review/fit.json').read_text())['covered_sha256']
bpy.ops.wm.open_mainfile(filepath=str(parent));s=bpy.context.scene;s.frame_set(350)
s.collection['Objective acquisition parent']=sha(parent)
assembly=bpy.data.collections.new('Objective acquisition • deck enclosure');s.collection.children.link(assembly)
def col(n):
    c=bpy.data.collections.new('OR1 • '+n);assembly.children.link(c);return c
groups={}
def group(k):
    if k not in groups:groups[k]=col(k)
    return groups[k]
def put(o,k):
    for c in list(o.users_collection):c.objects.unlink(o)
    group(k).objects.link(o);o['or1_part']=k;return o
def material(n,c,metal=0):
    m=bpy.data.materials.new('OR1 • '+n);m.use_nodes=True;m.diffuse_color=(*c,1)
    bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*c,1);bs.inputs['Roughness'].default_value=.42;bs.inputs['Metallic'].default_value=metal
    return m
materials={n:material(n,c,met) for n,c,met in [
    ('base',(.060,.078,.077),0),('lid',(.64,.665,.615),0),('tin',(.65,.67,.67),.70),('metal',(.38,.41,.41),.71),
    ('gold',(.65,.40,.12),.68),('board',(.023,.177,.145),.07),('pico',(.090,.31,.14),.06),('cream',(.89,.85,.72),0),
    ('ic',(.042,.054,.054),0),('rubber',(.056,.06,.061),0),('tan',(.42,.27,.13),.08),('silk',(.88,.89,.76),0),
    ('mark',(.075,.15,.14),0)]}
# Replace the dimensional head-only proxy. Machine the *existing nominally tapped* post envelope.
orig=bpy.data.objects['Cover | recessed M3 socket.001'];assert np.allclose(orig.matrix_world.translation[:2],(200,41))
orig.hide_render=True;orig.hide_viewport=True
post=bpy.data.objects['Chassis | M3 tapped aluminium cover post.001'];assert np.allclose(post.matrix_world.translation[:2],(200,41))
post.data=post.data.copy()
bpy.ops.mesh.primitive_cylinder_add(vertices=72,radius=1.535,depth=8.5,location=(200,41,157.40))
cut=bpy.context.object
mod=post.modifiers.new('M3 nominal pitch envelope, source tapped post','BOOLEAN');mod.operation='DIFFERENCE';mod.solver='EXACT';mod.object=cut
bpy.context.view_layer.objects.active=post
bpy.ops.object.modifier_apply(modifier=mod.name);bpy.data.objects.remove(cut,do_unlink=True)
records=json.loads((P/'review/print-datums.json').read_text())
for n,v in records.items():
    bpy.ops.wm.stl_import(filepath=str(P/'print'/(n+'.stl')));o=bpy.context.selected_objects[0]
    o.name='OR1 | acquisition '+('base' if n.endswith('base') else 'lid')
    o.location=v['origin'];o.rotation_euler.x=0 if v['sign'][2]==1 else math.pi
    k=n.split('-')[-1];put(o,k);o.data.materials.append(materials[k])
dat=np.load(g/'hardware.npz');meta=json.loads((g/'hardware.json').read_text())
for key,row in meta.items():
    mesh=bpy.data.meshes.new(row['name']);mesh.from_pydata(dat[key+'v'].tolist(),[],dat[key+'f'].tolist());mesh.update()
    o=bpy.data.objects.new('OR1 | '+row['name'],mesh);put(o,row['group']);o.data.materials.append(materials[row['mat']])
p=np.loadtxt(g/'usb.csv',delimiter=',');cu=bpy.data.curves.new('Parked 300 mm host lead','CURVE');cu.dimensions='3D';cu.bevel_depth=1.75;cu.resolution_u=1;cu.bevel_resolution=4;cu.use_fill_caps=True
sp=cu.splines.new('POLY');sp.points.add(len(p)-1);sp.points.foreach_set('co',np.column_stack((p,np.ones(len(p)))).reshape(-1))
o=bpy.data.objects.new('OR1 | USB 2.0 host cable jacket',cu);put(o,'USB lead');cu.materials.append(materials['rubber'])
def label(txt,loc,sz,k,mat,align='LEFT'):
    cu=bpy.data.curves.new(txt,'FONT');cu.body=txt;cu.size=sz;cu.align_x=align;cu.extrude=.01
    o=bpy.data.objects.new('OR1 | legend '+txt,cu);put(o,k);o.location=loc;cu.materials.append(materials[mat]);return o
label('OBJECTIVE READER',(239,32,203.27),3.5,'lid marks','mark')
for i,t in enumerate(['4×','10×','40×','PHASE','SEAT']):label(t,(204,-16+12*i,203.27),2.55,'lid marks','mark')
label('USB',(270.5,-27.6,203.27),2.55,'lid marks','mark','CENTER')
label('MCP3008',(251.,11.,180.92),1.15,'board marks','silk','CENTER')
label('Pico H',(270.5,21.1,189.08),1.25,'Pico H removable','silk','CENTER')
for i in range(5):label('J'+str(i+1),(229,-16+12*i-.5,177.04),1.2,'board marks','silk')
label('OR1',(247.,33.,177.04),2.8,'board marks','silk')
def cam(n,eye,focus,scale):
    c=bpy.data.cameras.new(n);c.type='ORTHO';c.ortho_scale=scale;c.clip_end=5000
    o=bpy.data.objects.new('OR1 | '+n,c);group('inspection cameras').objects.link(o);o.location=eye;o.rotation_euler=(Vector(focus)-o.location).to_track_quat('-Z','Y').to_euler();return o
cam('service view',(337.,-138.,351.),(246.,0.,179.),151)
cam('case and host',(108.,-219.,340.),(258.,-.5,178.),190)
s.camera=bpy.data.objects['Cover | operator overview']
s.collection['OR1 KiCad SHA256']=json.loads((P/'review/kicad-datums.json').read_text())['sha256']
bpy.ops.object.select_all(action='DESELECT');bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(P/'review/Objective-carrier-workstation.blend'),compress=True)
