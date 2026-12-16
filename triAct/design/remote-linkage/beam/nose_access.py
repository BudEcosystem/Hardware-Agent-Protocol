"""Real AX05 handwheel and clutch approach at both beam detents and halfway between them."""
from pathlib import Path
import sys,json,hashlib,math,bpy,numpy as np
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import patch
sys.path.insert(0,str(P.parent));import hand_access as h
bpy.context.scene.frame_set(350);name='Nosepiece index';_,mat=h.station.stationdata()[name]
out={};max_rad_per_rad=patch.g.CRANK_RADIUS_MM/patch.g.LOWER_Z
parts,_=h.station.gather()
M=np.array(bpy.data.objects['Optical path selector'].matrix_world);origin=M[:3,3];axis=M[:3,2];motor_origin=(M@np.array([-15.5,0.,0.,1.]))[:3]
new={o.name:o.get('beam_motion') for o in bpy.data.collections[patch.COL].objects}
for part in parts:
    n=part.name
    is_output=(part.instance_root=='Optical path selector' and (n in patch.pod_motion.OUT or n.startswith(('small •','Sensor • code strip','Handwheel •')))) or new.get(n)=='rotor'
    is_input=part.instance_root=='Optical path selector' and n in patch.pod_motion.MOTOR
    if is_output or is_input:
        # Maximum speed of any material point. All rotations use the same world +Y direction.
        delta=part.xyz-(motor_origin if is_input else origin);rad=np.linalg.norm(delta-(delta@axis)[:,None]*axis,axis=1).max()
        max_rad_per_rad=max(max_rad_per_rad,float(rad*(45/17 if is_input else 1.)))
steps=24
for q in np.linspace(-1,1,steps+1):
    patch.pose(q);parts,_=h.station.gather()
    out[str(q)]=h.wheel_and_clutch(parts,name,mat,h.ObstacleField(parts,-.18))
    print('NOSE',q,out[str(q)],flush=True)
allow=math.radians(36/steps/2)*max_rad_per_rad
mins={k:min(v[k]['gap_mm'] for v in out.values()) for k in ('clutch_full_stroke','wheel_quarter_turn')}
assert all(r[k]['clear'] for r in out.values() for k in mins)
assert all(val-allow-.0005>0. for val in mins.values()),(mins,allow)
(P/'review/Nosepiece-hand-access.json').write_text(json.dumps(dict(native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    pad_radius_mm=h.RADIUS,approach_length_mm=h.REACH,cassette_frame=350,beam_q=out,maximum_AX08_surface_speed_mm_per_rad=max_rad_per_rad,
    maximum_interpose_displacement_mm=allow,continuous_lower_bound_mm={k:v-allow-.0005 for k,v in mins.items()},
    method='Each successful approach stays fixed throughout a half-step neighborhood in beam q. Subtract the largest possible change of any moving AX08 surface and 0.0005 mm for receipt rounding. At least one approach therefore exists at every beam position.'),indent=2)+'\n')
