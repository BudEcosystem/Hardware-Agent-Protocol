"""Append a single parametric print to the complete released guided workstation."""
import hashlib,json,math
from pathlib import Path
import bpy
from mathutils import Vector

P=Path(__file__).resolve().parent
D=P.parent;src=D/"loader-cable-guide/review/Guided-field-workstation.blend"
h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert h(src)==json.loads((D/"loader-cable-guide/review/fit.json").read_text())["native_sha256"]
bpy.ops.wm.open_mainfile(filepath=str(src));s=bpy.context.scene;s.frame_set(350)
s.collection["Loader cover parent SHA256"]=h(src)
col=bpy.data.collections.new("Loader electronics • lift-off cover");s.collection.children.link(col)
bpy.ops.wm.stl_import(filepath=str(P/"print/loader-cover.stl"))
o=bpy.context.selected_objects[0];o.name="Cover | vented lift-off shell"
for c in list(o.users_collection):c.objects.unlink(o)
col.objects.link(o);o.rotation_euler=(math.pi,0,0);o.location=(-240,74,100)
m=bpy.data.materials.new("Cover • warm pearl PETG");m.use_nodes=True;m.diffuse_color=(.61,.64,.59,1)
bs=m.node_tree.nodes.get("Principled BSDF");bs.inputs["Base Color"].default_value=m.diffuse_color;bs.inputs["Roughness"].default_value=.39
o.data.materials.append(m)
# Field product camera remains available. This additional paired review uses two physical cameras.
def cam(name,eye,target,scale):
    d=bpy.data.cameras.new(name);d.type="ORTHO";d.ortho_scale=scale;d.clip_end=4500
    a=bpy.data.objects.new(name,d);col.objects.link(a);a.location=eye
    a.rotation_euler=(Vector(target)-a.location).to_track_quat("-Z","Y").to_euler()
    return a
control=bpy.data.objects.new("Cover | service travel",None);col.objects.link(control)
control.empty_display_size=8;control.location=(-240,74,36);control["Removal stage"]=0.0
control.id_properties_ui("Removal stage").update(min=0.,max=3.,soft_min=0.,soft_max=3.,
    description="0 seated, 1 lifted, 2 moved rearward, 3 lifted clear")
for ax,expression in ((1,"74+35*min(max(u-1,0),1)"),(2,"100+56*min(max(u,0),1)+129*min(max(u-2,0),1)")):
    driver=o.driver_add("location",ax).driver
    v=driver.variables.new();v.name="u";v.type="SINGLE_PROP";v.targets[0].id=control;v.targets[0].data_path='["Removal stage"]'
    driver.expression=expression
bpy.context.view_layer.update()
s.camera=cam("Cover | operator overview",(-540,-900,840),(-85,27,115),1105)
cam("Cover | service deck detail",(-668,-420,440),(-241,55,59),340)
o["Service path"]="Lift 56 mm, slide 35 mm rearward (+Y), then lift vertically clear."
o["Locator"]="Four pocketed feet, 2.65 mm deep. Front round/slot register the shell, rear bores have additional radial clearance."
o["Source printable STL SHA256"]=h(P/"print/loader-cover.stl")
bpy.ops.object.select_all(action="DESELECT");bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(P/"review/Covered-field-workstation.blend"),compress=True)
