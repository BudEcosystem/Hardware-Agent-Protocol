"""Render the actual combined readout and decode it through the independent stage reader."""
from pathlib import Path
import sys,json,hashlib
P=Path(__file__).resolve().parent
ANGLES=[(-9,-7),(-9,7),(9,-7),(9,7),(0,0)]
def native():
    import bpy
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(350)
    s.camera=bpy.data.objects['XY datum | Readout'];s.render.engine='BLENDER_WORKBENCH'
    s.display.shading.light='FLAT';s.display.shading.color_type='MATERIAL';s.display.shading.show_shadows=False;s.display.shading.show_cavity=False
    s.display.shading.background_type='WORLD';s.render.resolution_x=1600;s.render.resolution_y=1200;s.render.resolution_percentage=100;s.view_settings.view_transform='Standard'
    s.render.image_settings.file_format='PNG';anchor=bpy.data.objects['XY datum | Two-axis carriage reading position'];dest=P/'review'/'camera';dest.mkdir(exist_ok=True)
    name=Path(bpy.data.filepath);(dest/'source.sha256').write_text(hashlib.sha256(name.read_bytes()).hexdigest()+'\n')
    for x,y in ANGLES:
        anchor.location=(x,y,0);s.render.filepath=str(dest/f'{x}_{y}.png');bpy.ops.render.render(write_still=True)
def decode_all():
    sys.path.insert(0,str(P.parents[2]))
    from triAct.stage_datum.fixture import profile,camera_pose,project
    from triAct.stage_datum.vision import decode,corners
    from PIL import Image,ImageOps,ImageDraw
    import numpy as np
    dest=P/'review'/'camera';pr=profile();pr['distortion']=[0.]*5
    pr['fixed_pixel_centers']={n:project(corners(p,pr['side_mm']),pr,camera_pose()).mean(0).tolist() for n,p in pr['fixed_mm'].items()}
    measurements=[];sheet=Image.new('RGB',(780,630),'white');pen=ImageDraw.Draw(sheet)
    for i,(x,y) in enumerate(ANGLES):
        f=dest/f'{x}_{y}.png';raw=f.read_bytes();m=decode(raw,pr);xy=[m['x_mm'],m['y_mm']];err=float(np.linalg.norm(np.asarray(xy)-[x,y]));assert err<.015
        measurements.append(dict(expected_mm=[x,y],decoded_mm=xy,error_mm=err,image=f.name,sha256=hashlib.sha256(raw).hexdigest()))
        if i<4:
            im=Image.open(f).convert('RGB').resize((380,285),Image.Resampling.LANCZOS);xx=(i%2)*390;yy=(i//2)*315;sheet.paste(im,(xx,yy));pen.text((xx+6,yy+289),f'X {x:+d} mm  /  Y {y:+d} mm',fill='black')
    (dest/'readings.json').write_text(json.dumps({'native_sha256':(dest/'source.sha256').read_text().strip(),'camera':'Ideal reopened Stage-pair-workstation Blender camera, full resulting true scene, flat diffuse geometry light. Image-space errors describe simulated rendering and decoding only.','readings':measurements},indent=2)+'\n')
    sheet.save(dest/'Range.jpg',quality=93)
if __name__=='__main__':
    if '--decode' in sys.argv:decode_all()
    else:native()
