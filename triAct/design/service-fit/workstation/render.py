"""Render the assembled product, keeping the installed nine cartridge instances and all physical shells."""
from pathlib import Path
import hashlib,json
import bpy
scene=bpy.context.scene;source=Path(bpy.data.filepath);out=source.with_name('Low-play-workstation.png')
assert scene.frame_current==350 and scene.camera.name=='Cover | operator overview'
assert scene.render.engine=='CYCLES' and scene.cycles.samples==64
assert len([o for o in scene.objects if o.get('service_fit_variant')])==9
scene.render.filepath=str(out)
bpy.ops.render.render(write_still=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
source.with_name('Operator-render.json').write_text(json.dumps(dict(native_sha256=sha(source),image_sha256=sha(out),camera=scene.camera.name,seated_frame=scene.frame_current,
    resolution=[scene.render.resolution_x,scene.render.resolution_y],cycles_samples=scene.cycles.samples,geometry_overrides=[]),indent=2)+'\n')
