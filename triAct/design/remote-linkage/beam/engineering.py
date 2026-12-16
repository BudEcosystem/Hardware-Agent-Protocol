"""Check B-rep handoff, running fits, fitted cable curve and trial force/clearance budgets."""
from pathlib import Path
import json,hashlib,sys,math
import numpy as np
import cadquery as cq
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]));import beam_geometry as g
D=Path(sys.argv[1]);dest=P/'review/Engineering.json';extract=json.loads((D/'extract.json').read_text());info=json.loads((D/'curve.json').read_text())
def curve_bounds(cs):
    bends=[];lengthlo=0.;lengthhi=0.;total_turn=0.
    for c in np.array(cs).reshape(-1,4,3):
        batch=np.array([c])
        for _ in range(10):
            p0,p1,p2,p3=batch.transpose(1,0,2);a=(p0+p1)/2;b=(p1+p2)/2;d=(p2+p3)/2;ab=(a+b)/2;bd=(b+d)/2;m=(ab+bd)/2
            left=np.stack((p0,a,ab,m),axis=1);right=np.stack((m,bd,d,p3),axis=1);batch=np.stack((left,right),axis=1).reshape(-1,4,3)
        dv=3*np.diff(batch,axis=1);dd=2*np.diff(dv,axis=1);vlo=np.maximum(0,np.maximum(dv.min(1),-dv.max(1)))
        area=np.linalg.norm(np.cross(dv[:,:,None],dd[:,None,:]),axis=3).max((1,2))
        bends.append(float(np.min(np.linalg.norm(vlo,axis=1)**3/np.maximum(area,1.e-30))))
        lengthlo+=np.linalg.norm(batch[:,-1]-batch[:,0],axis=1).sum();lengthhi+=np.linalg.norm(np.diff(batch,axis=1),axis=2).sum()
        a=dv[:,0]/np.linalg.norm(dv[:,0],axis=1)[:,None];b=dv[:,-1]/np.linalg.norm(dv[:,-1],axis=1)[:,None];total_turn+=np.arccos(np.clip(np.sum(a*b,axis=1),-1,1)).sum()
    return dict(min_bend_radius_lower_bound_mm=bends,developed_length_enclosure_mm=[float(lengthlo),float(lengthhi)],sampled_cumulative_tangent_turn_rad=float(total_turn))
source=curve_bounds(info['before']);final=curve_bounds(info['after'])
assert np.array_equal(np.array(info['before']).reshape(-1,4,3)[:4],np.array(info['after']).reshape(-1,4,3)[:4])
assert np.allclose(np.array(info['after']).reshape(-1,4,3)[-1,-1],[59,-26,264])
parts=json.loads((P/'cad/parts.json').read_text());s=cq.importers.importStep(str(P/'cad/AX08 linkage.step')).val()
assert len(s.Solids())==len(parts) and s.isValid()
individual={}
for fp in (P/'cad').glob('B*.step'):
    r=cq.importers.importStep(str(fp)).val();assert r.isValid() and len(r.Solids())==1,fp
    individual[fp.name]=round(r.Volume(),2)
stroke=g.selector_travel_mm(18)
guide_lower=min(15.8-(g.lower_free_mm(-18)-17),g.lower_free_mm(18)-1.75-1.05)
guide_upper=11.8-(2.+stroke)
shaft={'bearing_IGUS_installed_diameter_limits':[6.020,6.068],'steel_journal_limits':[5.976,5.992],
    'diametral_running_clearance_range_mm':[.028,.092],'housing_H7_mm':[8.,8.015],
    'bushing_axial_datums_y_mm':[87.4,93.4],'shaft_shoulder_y_mm':93.54,'crank_retained_thrust_face_y_mm':87.27,
    'post_seating_axial_float_mm':.27,'assembly_accept_axial_float_mm':[.12,.34]}
load_jac=[g.CRANK_RADIUS_MM*math.cos(math.radians(g.CRANK_INDEX_DEG+a))/g.LOWER_Z for a in (-18,18)]
bend=min(final['min_bend_radius_lower_bound_mm']);core=.5;B=20000.;unsupported=max(g.lower_free_mm(-18)-17,2+stroke)
euler=math.pi**2*B*math.pi*core**4/64/unsupported**2
receipt=dict(native_sha256=extract['native_sha256'],step_sha256=hashlib.sha256((P/'cad/AX08 linkage.step').read_bytes()).hexdigest(),
   inspected_step_solids=len(s.Solids()),individual_step_volumes_mm3=individual,former_curve=source,fitted_curve=final,unchanged_initial_cubic_spans=4,
   action={'input_angle_deg':[-18,0,18],'cup_plus_positive_about':'stand +Y','selector_extension_plus_X_mm':[g.selector_travel_mm(a) for a in (-18,0,18)],
         'lower_free_projection_mm':[g.lower_free_mm(a) for a in (-18,0,18)],'nominal_roller_flat_end_margin_lower_y_mm':min(92.63-(82+g.lower_free_mm(-18)*g.LOWER_Y+1.05),82+g.lower_free_mm(18)*g.LOWER_Y-1.05-86.28),
         'minimum_square_guide_overlap_mm':{'lower':guide_lower,'upper':guide_upper},'shaft_stack':shaft},
   trial_loads={'torque_required_mNm_per_N_before_loss':load_jac,'ideal_selector_force_N_with_5p294_mNm':[5.294/j for j in load_jac],
        'maximum_bending_surface_strain_0p5_wire_in_seated_liner':.25/(bend-.10),'conservative_assumed_wire_modulus_GPa':B/1000.,
        'straight_unbraced_span_mm':unsupported,'Euler_pinned_wire_ideal_N':euler,'fixed_length_wire_mm':final['developed_length_enclosure_mm'][0]+g.lower_free_mm(-18)-17+3.4+2+3.45},
   trial_lash_mm={'lower_slot_vertical_to_axial_nominal':(.20)/g.LOWER_Z,'upper_slot_normal_to_horizontal_nominal':.19*math.sqrt(2),
      'host_knob_axial_clearance_nominal':.26,'liner_possible_directional_take_up_estimate':.20*final['sampled_cumulative_tangent_turn_rad'],
      'note':'Centerline geometric estimate. Compliance, reciprocal friction, grip slip and the instrument detents must be measured.'})
dest.write_text(json.dumps(receipt,indent=2)+'\n')
print('ENG',len(parts),final['developed_length_enclosure_mm'],guide_lower,guide_upper,euler)
