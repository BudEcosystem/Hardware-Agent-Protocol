"""Position the real hub beside the R4 stand and loader service tray in a separate, unplugged layout view."""
import argparse,json,sys,hashlib
from pathlib import Path
import bpy,numpy as np
from mathutils import Vector
p=argparse.ArgumentParser(description=__doc__);p.add_argument('loader',type=Path);p.add_argument('out',type=Path);p.add_argument('--render',action='store_true');p.add_argument('--focus',type=Path,default=Path(__file__).resolve().parent.parent/'focus-park/review/Focus-park.blend');p.add_argument('--cassette',type=Path,default=Path(__file__).resolve().parent.parent/'magazine-travel/review/Registered-cassette.blend');p.add_argument('--reader',type=Path,default=Path(__file__).resolve().parents[2]/'electronics/focus-reader/review/Focus-reader.blend');a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
scene=bpy.context.scene
hubparent=bpy.data.objects.new('Service hub origin',None);scene.collection.objects.link(hubparent)
for c in list(scene.collection.children):
 if not c.name.startswith('08'):
  for o in c.all_objects:
   if o.parent is None:o.parent=hubparent
offset=np.array([298.,-32.,0.]);hubparent.location=offset
def load_collection(file,name):
 with bpy.data.libraries.load(str(file.resolve()),link=False) as (source,dest):
  if name not in source.collections:raise ValueError((file,name))
  dest.collections=[name]
 collection=dest.collections[0];scene.collection.children.link(collection);return collection
host=load_collection(a.focus,'Installed system')
loader=load_collection(a.cassette,'Slide transfer station')
tray=load_collection(a.loader,'Loader tray • bench assembly')
reader=load_collection(a.reader,'Focus reader • fixed bench tray')
readerparent=bpy.data.objects.new('Independent focus reader origin',None);scene.collection.objects.link(readerparent)
for obj in reader.all_objects:
 if obj.parent is None:obj.parent=readerparent
readerparent.location=(209.,118.,0.)
imported=(host,loader,tray,reader)
sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (a.focus,a.cassette,a.loader,a.reader)}
# Remove disconnected old leads and the original hub only in the new scene copy.
for o in list(host.all_objects):
 n=o.name
 if n.startswith(('Desktop motion hub','DC lead','DC power lead','Camera host lead','Camera lead • host connector','Power supply •','Folded AC contact')) or n.startswith('Axis loom •') and not n.startswith(('Axis loom • fixed','Axis loom • cradle','Axis loom • clamp','Axis loom • stand marking','Axis loom • fan-in trunk relief')):
  bpy.data.objects.remove(o,do_unlink=True)
for o in list(loader.all_objects):
 if o.name.startswith(('Hub extension •','Slide station • hub umbilical')):bpy.data.objects.remove(o,do_unlink=True)
# Local R4 instances retain all of their moving host and individual pod geometry.
cam=bpy.data.objects['01 | Desktop hub'];cam.location=(390,-1030,565);cam.rotation_euler=(Vector((25.,0.,181.))-cam.location).to_track_quat('-Z','Y').to_euler();cam.data.ortho_scale=975.;scene.camera=cam
for o in bpy.data.collections['08  Studio'].objects:
 if o.type=='LIGHT':o.location*=3.;o.data.energy*=7.;o.data.size*=2.3
scene.render.resolution_x=1540;scene.render.resolution_y=1000;scene.cycles.samples=20
scene.name='Installed workstation';scene.frame_start=1;scene.frame_end=312;scene.frame_set(1)
scene['input_sha256']=json.dumps(sources)
scene['unplugged_layout']=True
bpy.context.preferences.filepaths.save_version=0
path=(a.out/'Installed-workstation.blend').resolve()
bpy.ops.wm.save_as_mainfile(filepath=str(path),compress=True)
# Reopen before audit. Native dependencies, saved transforms, and study camera must survive.
bpy.ops.wm.open_mainfile(filepath=str(path));scene=bpy.context.scene
assert scene.name=='Installed workstation' and scene.camera is not None and json.loads(scene['input_sha256'])==sources
names=['Installed system','Slide transfer station','Loader tray • bench assembly','Focus reader • fixed bench tray']
imported=tuple(bpy.data.collections[name] for name in names)
assert all(c in list(scene.collection.children) for c in imported)
assert len([o for o in imported[0].all_objects if o.name.startswith('Desktop motion hub')])==0
assert bpy.data.collections.get('Focus reference attachment') in list(imported[0].children)
assert any(o.name.startswith('Register |') for o in imported[1].all_objects)
offset=np.asarray(bpy.data.objects['Service hub origin'].location)
allcase=set()
for c in list(scene.collection.children):
 if c in imported or c.name.startswith('08'):continue
 allcase.update(c.all_objects)
def bb(o,mat):return np.array([mat@Vector(k) for k in o.bound_box])
shell=np.array([[-108.,-114.5,0.],[108.,95.07,164.15]])+offset
reader_parts=set(imported[3].all_objects)
reader_center=np.asarray(bpy.data.objects['Independent focus reader origin'].location)
reader_box=np.array([[-34.,-41.,0.],[34.,41.,22.95]])+reader_center
def gap(a,b):return float(np.linalg.norm(np.maximum(np.maximum(a[0]-b[1],b[0]-a[1]),0)))
reader_rows=[]
rows=[];union=[]
for f in (1,48,100,164,248,312):
 scene.frame_set(f);dg=bpy.context.evaluated_depsgraph_get();minimum=9999;nearest='';rmin=gap(reader_box,shell);rneigh='Desktop hub'
 for it in dg.object_instances:
  o=it.object
  if o.type not in ('MESH','CURVE') or o.original in allcase or o.name.startswith('Studio'):continue
  arr=bb(o,it.matrix_world);lo=arr.min(0);hi=arr.max(0)
  bound=gap([lo,hi],shell)
  if bound<minimum:minimum=bound;nearest=o.name
  if o.original not in reader_parts:
   rb=gap([lo,hi],reader_box)
   if rb<rmin:rmin,rneigh=rb,o.name
  union.append([lo,hi])
 rows.append([f,round(float(minimum),3),nearest]);reader_rows.append([f,round(rmin,3),rneigh]);assert rmin>0
scene.frame_set(1);allbounds=np.asarray(union+[shell]);bounds=[allbounds[:,0].min(0).tolist(),allbounds[:,1].max(0).tolist()]
http={'workstation_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'source_geometry_sha256':sources,'source_loader_sha256':hashlib.sha256(a.loader.read_bytes()).hexdigest(),'reader_center_mm':reader_center.tolist(),'reader_clearance_bounds_mm_by_frame':reader_rows,'hub_origin_mm':offset.tolist(),'hub_bounds_mm':shell.tolist(),'minimum_conservative_box_clearance_mm_by_frame':rows,'unplugged_equipment_bounds_mm':bounds,'view':'Mechanical placement with disconnected bench-to-hub and camera-to-host cables. The independent loader service tray is included. External lead lengths and bends need an installed measurement.'}
(a.out/'placement.json').write_text(json.dumps(http,indent=1)+'\n')
if a.render:
 scene.render.filepath=str((a.out/'04-workstation.jpg').resolve());bpy.ops.render.render(write_still=True)
print('PLACEMENT',http)
