"""Independent OpenCascade index-cam motion, including absent and off-index states."""
import math,json
from pathlib import Path
import cadquery as cq
from check_solids import pieces,volume
P=Path(__file__).resolve().parent
rack=pieces['10 six-lobe proof rail on removable cassette'][1]
runner=pieces['10 cam key carriage and hardened shoe'][1]
frame=pieces['10 guided cassette key housing'][1]
key=pieces['08 sprung cassette transfer key'][1]
bolt=pieces['02 captive spring bolt'][1]
disk=pieces['01 ported selector and eccentric axle'][1]
cams=[];peak=0
for i in range(151):
 z=-15+i*.25
 nearest=min(abs(z-t) for t in (-15,-7.5,0,7.5,15.,22.5))
 dx=min(4,max(0,(nearest-.075)*4/1.43))
 c=volume(runner.translate((dx,0,0)),rack.translate((0,0,z)))
 d=volume(runner.translate((dx,0,0)),frame)
 peak=max(peak,c,d)
 if i%5==0 or c+d>.0001:cams.append([round(z,4),round(dx,4),round(c,6),round(d,6)])
negative=volume(runner.translate((1.,0,0)),rack)
# Cassette entirely removed -> key withdrawn; the main locking bolt remains
# projected. Command a half-stroke with the gripper at full X_SLOT.
d0=disk.rotate((0,-32,178),(1,-32,178),math.degrees(math.asin(1/5)))
blocked=volume(d0,bolt)
r={'index_positions':151,'shelf_pitch_mm':7.5,'worst_intended_cam_solid_interference_mm3':peak,
   'curve_rows_z_dx_cam_body':cams,'force_cam_one_mm_past_true_datum_mm3':negative,
   'half_jaw_command_with_absent_cassette_bolt_solid_mm3':blocked,
   'computed_largest_abs_index_error_allowing_full_mushroom_relative_mm':.075+.20*1.43/4,
   'gross_index_check':'Correct shelf-support presence is enforced by the removable cassette. Key alone does not discriminate six identical shelf numbers or replace its independent index-height and brake evidence.'}
(P/'review/cassette-key.json').write_text(json.dumps(r,indent=2)+'\n')
assert peak<.004 and negative>.03 and blocked>.4,r
