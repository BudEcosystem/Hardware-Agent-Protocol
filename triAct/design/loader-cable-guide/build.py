"""Build a full editable sibling from the frozen field assembly. Run in Blender."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import route

REVIEW = HERE / "review"
DONOR = HERE.parent / "field-workstation/review/Field-workstation.blend"
GUIDE = "Rear guide | lift-out radius shoe"
GUIDE_GROUP = "Loader EXT • removable rear guide"
JACKET = "EXT LAPP 0031322 · jacket"
SOURCE_SHA = "d1d1d6a7c4b884ff6b4990b6d4b009863ebc4a8c17fb83b44580d6fb0181131b"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(DONOR) == SOURCE_SHA
bpy.ops.wm.open_mainfile(filepath=str(DONOR))
s = bpy.context.scene
s.frame_set(350)
bpy.context.preferences.filepaths.save_version = 0
theta = route.angle()
base = bpy.data.objects[JACKET]
assert base.data.bevel_depth == np.float32(route.OD/2)
data = base.data.copy()
data.name = "LAPP 0031322 | guided field centerline"
data.splines.clear()
spline = data.splines.new("POLY")
xyz = route.path(theta,step=.65)
spline.points.add(len(xyz)-1)
spline.points.foreach_set("co",np.column_stack((xyz,np.ones(len(xyz)))).ravel())
base.data = data
col = bpy.data.collections.new(GUIDE_GROUP)
s.collection.children.link(col)

def make_shoe():
    # Sweep a drafted, open section. The wide flange is on the rear side.
    # Recess both cheeks centrally, so fingers can lift the jacket without threading a plug.
    verts=[]; faces=[]; sections=65
    for a in np.linspace(-route.HALF_GUIDE_DEG,route.HALF_GUIDE_DEG,sections):
        aa=abs(a)
        wall = 5.0 + 3.7*route.smooth((aa-3.8)/4.5) - 2.2*route.smooth((aa-10.2)/2.8)
        section = [(-16.4,0),(7.7,0),(8.3,.6),(8.3,wall-.75),(7.6,wall),
                   (5.95,wall),(5.30,wall-.60),(4.75,2.35),(4.30,1.55),
                   (-4.30,1.55),(-4.75,2.35),(-5.30,wall-.60),(-5.95,wall),
                   (-7.75,wall),(-8.6,wall-.8),(-8.6,3.4),(-9.7,2.25),
                   (-15.7,2.25),(-17.,1.25),(-17.,.65)]
        for dr,z in section:
            ang=math.radians(a)
            verts.append(((route.R_BOW+dr)*math.sin(ang),
                          route.R_BOW-(route.R_BOW+dr)*math.cos(ang), z))
    n=len(section)
    for i in range(sections-1):
        for j in range(n): faces.append((i*n+j,i*n+(j+1)%n,(i+1)*n+(j+1)%n,(i+1)*n+j))
    faces.extend([tuple(range(n)),tuple(range((sections-1)*n,sections*n))])
    mesh=bpy.data.meshes.new("Open R127 guide section, mm")
    mesh.from_pydata(verts,[],faces);mesh.update()
    bm=bmesh.new();bm.from_mesh(mesh);bmesh.ops.recalc_face_normals(bm,faces=bm.faces);bm.to_mesh(mesh);bm.free()
    obj=bpy.data.objects.new(GUIDE,mesh);col.objects.link(obj)
    mat=bpy.data.materials.new("Guide • satin deep teal");mat.diffuse_color=(.047,.40,.34,1)
    mat.use_nodes=True;shader=mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value=mat.diffuse_color;shader.inputs["Roughness"].default_value=.41
    obj.data.materials.append(mat)
    return obj

shoe=make_shoe()
bpy.ops.object.select_all(action="DESELECT")
shoe.select_set(True);bpy.context.view_layer.objects.active=shoe
bpy.ops.wm.stl_export(filepath=str(HERE/"print"/"rear-radius-shoe.stl"), export_selected_objects=True)
shoe.location = (route.CENTRE,route.bottom_y(theta),.05)
shoe["Nominal underlay mm"]=.05
shoe["Install"]="Low-tack face to bench, high-tack face to flat printed base. Open top faces up."
s.collection["Rear guide parent SHA256"]=SOURCE_SHA
s.collection["Rear guide station xy"]=[route.CENTRE,route.bottom_y(theta)]

def camera(name, location, target, scale):
    cam=bpy.data.cameras.new(name);cam.type="ORTHO";cam.ortho_scale=scale
    o=bpy.data.objects.new(name,cam);col.objects.link(o);o.location=location
    o.rotation_euler=(Vector(target)-o.location).to_track_quat("-Z","Y").to_euler()
    cam.clip_end=4000
    return o

camera("Guide | overhead comparison",(-225,-530,1310),(-85,40,60),1135)
camera("Guide | rear saddle detail",(-125,386,215),(-30,139,13),155)
# Keep the original product overview and its optics cameras available on open.
s.camera=bpy.data.objects["Field | complete cabled workstation"]
bpy.ops.object.select_all(action="DESELECT")
bpy.ops.wm.save_as_mainfile(filepath=str(REVIEW/"Guided-field-workstation.blend"),compress=True)
print("GUIDED",len(xyz),shoe.location[:],theta)
