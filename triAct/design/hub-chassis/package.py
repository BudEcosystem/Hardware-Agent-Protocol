"""Add the measured harness geometry, create print-oriented STLs and render product views."""
import argparse
import json
import math
import sys
from pathlib import Path
import bpy,bmesh
import numpy as np
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__);p.add_argument('routes',type=Path);p.add_argument('review',type=Path);p.add_argument('--render',action='store_true')
args=p.parse_args(sys.argv[sys.argv.index('--')+1:]);out=args.review.resolve();out.mkdir(exist_ok=True,parents=True)
stls=out.parent/'stl';stls.mkdir(exist_ok=True)
scene=bpy.context.scene;studio=bpy.data.collections.get('08  Studio');wires=bpy.data.collections['06  Service harnesses']
def material(name,rgb,metal=0,rough=.36):
 m=bpy.data.materials.new(name);m.diffuse_color=(*rgb,1);m.use_nodes=True
 bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*rgb,1);bs.inputs['Metallic'].default_value=metal;bs.inputs['Roughness'].default_value=rough;return m
mats={k:material('Harness | '+k,v,0,.49) for k,v in {'primary':(.12,.21,.23),'isolated':(.50,.53,.39),'converter':(.31,.16,.065),'USB':(.068,.068,.065),'supply':(.56,.16,.07),'loader':(.07,.27,.26),'controls':(.52,.36,.115)}.items()}
for r in json.loads(args.routes.read_text())['routes']:
 c=bpy.data.curves.new(r['name'],'CURVE');c.dimensions='3D';c.resolution_u=4;c.bevel_depth=r['radius'];c.bevel_resolution=3;c.use_fill_caps=True
 pts=r['points'];sp=c.splines.new('POLY');sp.points.add(len(pts)-1)
 for p,q in zip(sp.points,pts):p.co=(*q,1)
 o=bpy.data.objects.new('Loom | '+r['name'],c);wires.objects.link(o);o.data.materials.append(mats[r['group']]);o['terminals']=' to '.join(r['terminals']);o['length_mm']=r['length_mm'];o['OD_mm']=2*r['radius']
def stl(obj,key):
 dg=bpy.context.evaluated_depsgraph_get();evalu=obj.evaluated_get(dg)
 mesh=bpy.data.meshes.new_from_object(evalu,depsgraph=dg)
 rot=Matrix.Identity(4)
 if key=='upper-cover':rot=Matrix.Rotation(math.pi,4,'X')
 if key in ('control-panel','hd44-panel'):rot=Matrix.Rotation(math.pi/2,4,'X')
 if key=='rear-panel':rot=Matrix.Rotation(-math.pi/2,4,'X')
 if key.startswith('card-rack-end'):rot=Matrix.Rotation(math.pi/2,4,'Y')
 if key.startswith('carrier-rail'):rot=Matrix.Rotation(-math.pi/2,4,'X')
 mesh.transform(rot@evalu.matrix_world)
 bm=bmesh.new();bm.from_mesh(mesh);bmesh.ops.remove_doubles(bm,verts=bm.verts,dist=.00005);bmesh.ops.recalc_face_normals(bm,faces=bm.faces)
 coords=np.asarray([v.co[:] for v in bm.verts]);lo=coords.min(0);hi=coords.max(0);sizes=hi-lo
 report={'file':key+'.stl','dimensions_mm':np.round(sizes,3).tolist(),'nonmanifold_edges':sum(not e.is_manifold for e in bm.edges),'volume_mm3':round(abs(bm.calc_volume(signed=True)),2)}
 bm.to_mesh(mesh);bm.free();mesh.transform(Matrix.Translation((-float((lo[0]+hi[0])/2),-float((lo[1]+hi[1])/2),-float(lo[2]))))
 cp=bpy.data.objects.new('STL EXPORT',mesh);scene.collection.objects.link(cp);bpy.ops.object.select_all(action='DESELECT');cp.select_set(True);bpy.context.view_layer.objects.active=cp
 bpy.ops.wm.stl_export(filepath=str(stls/(key+'.stl')),export_selected_objects=True,ascii_format=False,use_scene_unit=False)
 bpy.data.objects.remove(cp,do_unlink=True);bpy.data.meshes.remove(mesh);return report
stl_results=[]
for obj in list(scene.objects):
 key=obj.get('print_part')
 if key:stl_results.append(stl(obj,key))
(out/'print-check.json').write_text(json.dumps(stl_results,indent=1)+'\n')
# Editable product studio.  All service geometry is retained in the master file.
def move_collection(obj,collection):
 for c in list(obj.users_collection):c.objects.unlink(obj)
 collection.objects.link(obj)
def look(obj,at):obj.rotation_euler=(Vector(at)-obj.location).to_track_quat('-Z','Y').to_euler()
bpy.ops.mesh.primitive_plane_add(size=22000,location=(0,0,-.18));floor=bpy.context.object;floor.name='Studio floor';move_collection(floor,studio);floor.data.materials.append(material('Studio | warm light grey',(.55,.575,.55),0,.57))
def cam(name,loc,at,scale):
 bpy.ops.object.camera_add(location=loc);o=bpy.context.object;o.name=name;move_collection(o,studio);look(o,at);o.data.type='ORTHO';o.data.ortho_scale=scale;o.data.clip_end=6000;return o
frontcam=cam('01 | Desktop hub',(272,-410,240),(0,-2,78),352)
backcam=cam('02 | Connector panel',(-226,460,208),(0,7,81),346)
insidecam=cam('03 | Electronics service',(178,-250,370),(0,0,75),354)
def area(name,loc,at,energy,size,color):
 d=bpy.data.lights.new(name,'AREA');o=bpy.data.objects.new(name,d);studio.objects.link(o);o.location=loc;look(o,at);d.energy=energy;d.shape='DISK';d.size=size;d.color=color
area('North window',(-250,-310,430),(0,0,70),3.9e6,360,(1.0,.95,.87))
area('Softbox',(300,-145,185),(0,0,62),1.90e6,250,(.81,.90,1.0))
area('Rim',(-110,245,310),(0,0,78),3.25e6,210,(.88,.94,1.0))
world=bpy.data.worlds.new('Soft grey cyclorama');scene.world=world;world.use_nodes=True;world.node_tree.nodes['Background'].inputs['Color'].default_value=(.63,.69,.73,1);world.node_tree.nodes['Background'].inputs['Strength'].default_value=.42
scene.render.engine='CYCLES';scene.cycles.samples=24;scene.cycles.use_denoising=True;scene.render.resolution_x=1320;scene.render.resolution_y=1020;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='JPEG';scene.render.image_settings.quality=91;scene.view_settings.view_transform='AgX';scene.camera=frontcam
scene.name='Hub service chassis';scene.render.film_transparent=False;bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(out/'Hub-chassis.blend'),compress=True)
if args.render:
 for name,camera in [('01-operator',frontcam),('02-interfaces',backcam),('03-open-service',insidecam)]:
  if name=='03-open-service':
   for o in scene.objects:
    if o.get('print_part') in ('upper-cover','control-panel') or o.name.startswith(('Cover |','Operator |','STOP |','ARM |','ARM bezel','Panel | M3')) or o.users_collection[0].name.startswith('07') and o.location.y<-80:o.hide_render=True
  scene.camera=camera;scene.render.filepath=str(out/(name+'.jpg'));bpy.ops.render.render(write_still=True)
