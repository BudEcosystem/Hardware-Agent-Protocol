"""Install the released common cartridge at the nine existing Gemko drive instances."""
from pathlib import Path
import hashlib,json
import bpy
P=Path(__file__).resolve().parent;D=P.parents[1]
CART=P.parent/'review/Low-play-cartridge.blend';BASE=D/'drive-load/review/Relieved-workstation.blend'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(CART)=='87f499aaa2df23a12371f4cd62931c9f43f0c1b91de31b6558b88e73d9b1e548'
assert sha(BASE)=='77a39b60aed48b8c0f230e0b6dcf688c46e1e5774b2fcea365d1a87339499b7d'
bpy.ops.wm.open_mainfile(filepath=str(CART))
def geometry(o):return o.type in {'MESH','CURVE','FONT'} and not o.hide_render and not o.name.startswith('Gauge |')
active=[o for o in bpy.context.scene.objects if geometry(o)]
board={o.name for o in bpy.data.collections['Integrated controller • board and leads'].all_objects}
def section(o):
    if o.name in board:return '01   Internal controller and wiring'
    if o.name.startswith('Spindle |'):return '02   Service spindle and bearings'
    if o.name.startswith(('Service |','Cartridge |','Motor mounting /','Terminal ','Selected winding /','Floor mounting /')):return '03   Motor, transmission and selector'
    return '04   Enclosure, controls and stay'
manifest={o.name:section(o) for o in active if o.get('assembly_group')!='Cup'}
assert len(active)==270 and len(manifest)==258 and len(board)==111
assert all(o.parent is None and not o.animation_data for o in active)
bpy.ops.wm.open_mainfile(filepath=str(BASE));scene=bpy.context.scene
stations={o.name:o for o in scene.objects if o.get('cartridge')=='shared rotary drive'}
assert len(stations)==9
core=bpy.data.collections.new('Low-play | common 258-part cartridge')
groups={}
for name in sorted(set(manifest.values())):
    groups[name]=bpy.data.collections.new('Service cartridge | '+name);core.children.link(groups[name])
names=sorted(manifest)
with bpy.data.libraries.load(str(CART),link=False) as (data,loaded):
    loaded.objects=names[:]
for name,o in zip(names,loaded.objects):
    assert o is not None,name
    o['service_fit_part']=name
    o.name='LP | '+name
    groups[manifest[name]].objects.link(o)
variants={}
for kind in ('fine','small','coarse'):
    c=bpy.data.collections.new('Low-play | '+kind+' receiver');c.children.link(core)
    if kind=='fine':
        c.children.link(bpy.data.collections['Pod | Cup'])
    else:
        c.objects.link(bpy.data.objects['Installed • '+kind+' cup'])
    variants[kind]=c
for o in stations.values():
    name=o.instance_collection.name
    kind={'Pod':'fine','Installed • coarse receiver':'coarse','Installed • small receiver':'small'}[name]
    o.instance_collection=variants[kind];o['service_fit_variant']=kind
# Redirect the last two guide points of the existing optical-path operating sheath.
# Keep its fixed ferrules and the original incoming bend through the fourth knot.
from mathutils import Vector
sheath=bpy.data.objects['beam selector • low-friction cable sheath']
knots=sheath.data.splines[0].bezier_points
left=knots[3].handle_left.copy();right=knots[3].handle_right.copy()
knots[3].handle_left_type=knots[3].handle_right_type='FREE'
knots[3].handle_left=left;knots[3].handle_right=right
knots[4].co=(48.7,-5.9,230.0);knots[5].co=(56.0,-19.0,248.6)
knots[6].handle_left_type=knots[6].handle_right_type='FREE'
knots[6].handle_left=(59,-21,258.85);knots[6].handle_right=(59,-21,269.15)
scene.collection['Product option']='Low-play rotary cartridges, nine original mount placements'
scene.collection['Workstation donor SHA256']=sha(BASE);scene.collection['Cartridge donor SHA256']=sha(CART)
scene.frame_set(350);scene.camera=bpy.data.objects['Cover | operator overview']
scene.render.engine='CYCLES';scene.cycles.samples=64;scene.cycles.use_denoising=True
scene.render.resolution_x=2080;scene.render.resolution_y=1248;scene.render.resolution_percentage=100
scene.render.threads_mode='FIXED';scene.render.threads=12;scene.render.image_settings.file_format='PNG'
scene.render.image_settings.color_mode='RGB';scene.render.filepath='//Low-play-workstation.png'
bpy.data.orphans_purge(do_linked_ids=False,do_recursive=True)
bpy.ops.file.pack_all()
for library in list(bpy.data.libraries):
    assert len(library.users_id)==0
    bpy.data.libraries.remove(library)
assert not any(item.library for group in (bpy.data.objects,bpy.data.collections,bpy.data.meshes,bpy.data.materials,bpy.data.curves,bpy.data.images,bpy.data.fonts) for item in group)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(P/'review/Low-play-workstation.blend'),compress=True)
