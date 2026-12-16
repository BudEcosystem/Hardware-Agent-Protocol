"""Native one-piece steel tool drawing model and installed view; never save the source assembly."""
import hashlib
from pathlib import Path
import sys

import bpy
from mathutils import Vector

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import key

out=HERE/'review'
model=HERE.parents[1]/'loader-umbilical/review/Cabled-workstation.blend'
assert hashlib.sha256(model.read_bytes()).hexdigest()=='1ed228006e52bbe01c01ff221be835d28c6ba7ed01783f48953d5a75eaaa7e68'
bpy.ops.wm.open_mainfile(filepath=str(model))
scene=bpy.context.scene
vertices,faces=key.solid()
mesh=bpy.data.meshes.new('Ground blade, round shank, R3 bend')
mesh.from_pydata(vertices.tolist(),[],faces.tolist())
mesh.update()
tool=bpy.data.objects.new('Offset key | one-piece steel',mesh)
scene.collection.objects.link(tool)
mat=bpy.data.materials.new('Offset key | blue tempered steel finish')
mat.diffuse_color=(.10,.24,.44,1)
mat.use_nodes=True
shader=mat.node_tree.nodes.get('Principled BSDF')
shader.inputs['Base Color'].default_value=(.10,.24,.44,1)
shader.inputs['Metallic'].default_value=.84
shader.inputs['Roughness'].default_value=.30
mesh.materials.append(mat)
tool['manufacturing']='3 mm steel bar. Ground opposed parallel tip. Machine and proof-test in steel.'
tool['units']='millimetres'
tool['origin']='center of screw crown plane; blade tip 0.8 mm below origin'
bpy.ops.object.select_all(action='DESELECT')
tool.select_set(True)
bpy.context.view_layer.objects.active=tool
# Native mesh references only, isolated from the full-size assembly. The files use mm coordinates.
bpy.ops.wm.stl_export(filepath=str(out/'offset-key.stl'),export_selected_objects=True,ascii_format=False)
tool.location=(276.48,55.3808,123.)
tool.rotation_euler.y=3.141592653589793
cam=scene.camera.copy()
cam.data=scene.camera.data.copy()
scene.collection.objects.link(cam)
target=Vector((300,63,125))
cam.location=target+Vector((30,183,91))
cam.rotation_euler=(target-cam.location).to_track_quat('-Z','Y').to_euler()
cam.data.type='ORTHO'
cam.data.ortho_scale=139
scene.camera=cam
scene.render.engine='CYCLES'
scene.cycles.samples=12
scene.cycles.use_denoising=True
scene.render.resolution_x=1100
scene.render.resolution_y=660
scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG'
scene.render.filepath=str(out/'installed.png')
bpy.ops.render.render(write_still=True)

# A normal self-contained Blender project with its own editing view, not a linked object library.
bpy.ops.wm.read_factory_settings(use_empty=True)
isolated=bpy.context.scene
isolated.name='Offset key • millimetres'
isolated.unit_settings.system='METRIC'
isolated.unit_settings.scale_length=.001
mesh=bpy.data.meshes.new('Single closed steel solid')
mesh.from_pydata(vertices.tolist(),[],faces.tolist())
mesh.update()
tool=bpy.data.objects.new('Offset key | Ø3 steel, 2.80 × 0.64 blade',mesh)
tool.color=(.1,.24,.44,1)
isolated.collection.objects.link(tool)
tool.select_set(True)
bpy.context.view_layer.objects.active=tool
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type=='VIEW_3D':
            area.spaces.active.region_3d.view_distance=38
            area.spaces.active.region_3d.view_location=(8,6,0)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(out/'Offset-key.blend'),compress=True)
