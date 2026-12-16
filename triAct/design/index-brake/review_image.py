"""Render the released assembly, then expose the two material interfaces in a service view."""
import bpy
from mathutils import Vector
from pathlib import Path
H=Path(__file__).resolve().parent
s=bpy.context.scene
s.render.resolution_percentage=100
s.render.resolution_x=1100;s.render.resolution_y=850
s.render.image_settings.file_format='PNG'
s.render.image_settings.color_mode='RGB'
s.render.engine='BLENDER_WORKBENCH'
shade=s.display.shading;shade.light='STUDIO';shade.studio_light='paint.sl'
shade.color_type='MATERIAL';shade.show_shadows=True;shade.show_cavity=True;shade.cavity_type='WORLD'
shade.cavity_ridge_factor=.8;shade.cavity_valley_factor=1.1
shade.background_type='VIEWPORT';shade.background_color=(.065,.085,.095)
s.display.render_aa='8'
s.render.filepath=str(H/'review/installed.png');bpy.ops.render.render(write_still=True)
c=bpy.data.collections['Index brake • load-side cassette arrestor']
view=bpy.data.scenes.new('Index brake inspection');bpy.context.window.scene=view
view.collection.children.link(c)
for ob in (bpy.data.objects['Lift • receiver carriage'],bpy.data.objects['Magazine Z indexing carriage'],bpy.data.objects['Magazine location']):view.collection.objects.link(ob)
camera=s.camera.copy();camera.data=camera.data.copy();view.collection.objects.link(camera);view.camera=camera
target=Vector((-30,-148,86))
camera.location=target+Vector((-80,-65,34));camera.rotation_euler=(target-camera.location).to_track_quat('-Z','Y').to_euler();camera.data.ortho_scale=78
for o in c.objects:
    if o.name.startswith(('Brake | folded base foot','Brake | endpoint reader PCB','Brake | signal conditioning','Brake | lower catcher','Brake | cap ','Brake | captured shoulder','Brake | anti-rebound spring','Brake | leaf clamp','Brake | hard stop','Brake | LCM110C','Brake | PCB screw','Brake | PCB stand-off')):o.hide_render=True
view.render.engine='BLENDER_WORKBENCH';style=view.display.shading;style.light='STUDIO';style.studio_light='paint.sl';style.color_type='MATERIAL'
style.show_shadows=True;style.show_cavity=True;style.cavity_type='WORLD'
style.background_type='VIEWPORT';style.background_color=(.065,.085,.095)
view.render.resolution_x=1100;view.render.resolution_y=850;view.render.resolution_percentage=100
view.render.image_settings.file_format='PNG';view.render.image_settings.color_mode='RGB';view.display.render_aa='8'
view.render.filepath=str(H/'review/dog-and-witnesses.png');bpy.ops.render.render(write_still=True)
