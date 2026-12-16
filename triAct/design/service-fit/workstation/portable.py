"""Evaluate and render a relocated native without project files. Invoked by portable.sh."""
from pathlib import Path
import hashlib,json,os
import bpy
scene=bpy.context.scene;dg=bpy.context.evaluated_depsgraph_get()
station=[o for o in scene.objects if o.get('cartridge')=='shared rotary drive']
names={root.name for root in station}
# Evaluated text and curve entries may expose their generated mesh as a second descriptor.
members={(i.parent.name,i.object.original.get('service_fit_part')) for i in dg.object_instances
         if i.parent and i.parent.name in names and i.object.original.get('service_fit_part')}
total=len(members)
print('Relocated scene, roots and physical parts',scene.name,len(station),total,flush=True)
assert len(station)==9 and total==9*258
assert len(bpy.data.libraries)==0
images=[o.name for o in bpy.data.images if o.source in ('FILE','SEQUENCE','MOVIE','TILED') and not o.packed_file]
fonts=[f.name for f in bpy.data.fonts if f.filepath not in ('','<builtin>') and not f.packed_file]
assert not images and not fonts
assert not list(bpy.data.cache_files) and not list(bpy.data.movieclips) and not list(bpy.data.sounds) and not list(bpy.data.volumes)
assert not (Path(os.environ['TRIACT_HIDDEN_PROJECT'])/'triAct').exists()
scene.render.resolution_percentage=12;scene.cycles.samples=2;scene.render.threads=4
dest=Path(bpy.data.filepath).with_name('isolated-frame.png')
scene.render.filepath=str(dest);bpy.ops.render.render(write_still=True)
source=Path(bpy.data.filepath)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
data=dict(native_sha256=sha(source),physical_cartridge_instances=total,nine_station_root_count=len(station),external_libraries=0,unpacked_images=images,external_fonts=fonts,
    source_repository_hidden_during_render=True,relocated_native_operator_frame=scene.frame_current,probe_render_sha256=sha(dest))
dest.with_name('Portable-open.json').write_text(json.dumps(data,indent=2)+'\n')
