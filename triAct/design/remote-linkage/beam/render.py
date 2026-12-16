"""Render two mechanism details from the released native. Whole-station geometry stays in the source file."""
from pathlib import Path
import bpy,sys
from mathutils import Vector
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import patch
patch.pose(0.);source=bpy.context.scene
# Isolate only the AX08 attachment and the two moving original host pieces in this inspection studio.
scene=bpy.data.scenes.new('Beam linkage detail studio')
for o in list(bpy.data.collections[patch.COL].all_objects)+[bpy.data.objects[x] for x in ('Selector grip','Phototube beam selector','Photo port')]:
    scene.collection.objects.link(o)
bpy.context.window.scene=scene
scene.render.engine='CYCLES';scene.cycles.samples=32;scene.cycles.use_denoising=True
scene.render.resolution_x=1120;scene.render.resolution_y=850;scene.render.resolution_percentage=100;scene.render.threads_mode='FIXED';scene.render.threads=6
scene.render.image_settings.color_mode='RGB';scene.world=bpy.data.worlds.new('Neutral field');scene.world.use_nodes=True
bg=scene.world.node_tree.nodes['Background'];bg.inputs[0].default_value=(.82,.88,.9,1);bg.inputs[1].default_value=.55
def camera(name,at,vec,scale):
    t=Vector(at);cam=bpy.data.cameras.new(name);cam.type='ORTHO';cam.ortho_scale=scale
    o=bpy.data.objects.new(name,cam);scene.collection.objects.link(o);o.location=t+Vector(vec);o.rotation_euler=(t-o.location).to_track_quat('-Z','Y').to_euler();scene.camera=o
    lights=[]
    for k,(v,s,e) in enumerate([((-48,-70,78),58,51000),((58,18,47),45,31000),((-35,61,40),40,27000)]):
        l=bpy.data.lights.new(name+' light'+str(k),'AREA');l.size=s;l.energy=e;l.shape='DISK';lo=bpy.data.objects.new(l.name,l);scene.collection.objects.link(lo);lo.location=t+Vector(v);lo.rotation_euler=(t-lo.location).to_track_quat('-Z','Y').to_euler();lights.append(lo)
    scene.render.filepath=str(P/'review'/(name+'.png'));bpy.ops.render.render(write_still=True,scene=scene.name)
    for l in lights:bpy.data.objects.remove(l,do_unlink=True)
camera('Actuator and crank',(47,85,211),(60,-110,31),69)
camera('Photo port and selector',(24,-15,277),(67,-100,49),101)
