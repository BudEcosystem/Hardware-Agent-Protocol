"""Independent static power-cut arithmetic. All material/assembly numbers are acceptance requirements."""
from pathlib import Path
from math import sin,cos,asin,radians,hypot,degrees,pi
import json
P=Path(__file__).resolve().parent
def keeper_at_withdrawal(u_mm):
    """Stage/cassette retreat from the commissioned fully seated metal key."""
    if u_mm<0:raise ValueError('negative withdrawal')
    engagement=max(0.,min(1.50,u_mm-1.45))
    return {'u_mm':u_mm,'bolt_engagement_mm':engagement,
            'bolt_retraction_mm':max(0.,2.95-u_mm),
            'metal_bolt_proof_geometric_threshold':engagement>=.60-1e-12,
            'key_readback_candidate':u_mm<=2.50,
            'full_bolt_reprojection':u_mm>=2.95,
            'neutral_midstroke_take_up_nominal_mm':.15,
            'allocated_take_up_upper_mm':.20}
def evaluate():
    bounds=json.loads((P.parents[1]/'first-pickup/review/stock-bounds.json').read_text())
    yerr=bounds['max_abs_lateral_at_gripper']; mass=.0751*.0251*.00102*2550
    g=9.80665;a=.20
    # Individual minimum edge stiffness must be measured after fabrication.
    kedge_min=.33;kedge_max=.36
    kheel_max=.15;heel_stop=.53
    # Width errors reduce the sum of both opposing preload contributions;
    # a common lateral translation unloads one side but loads the opposite.
    nsum=kedge_min*(2*.48-.10-2*.025-2*.022)
    friction=.40*nsum
    force=hypot(mass*g,kheel_max*heel_stop+mass*a)
    A=asin(.4); radius=7.95;far=17.95
    alpha=A/2-radians(.6)
    # Force arm = length of triangle altitude from center to tension line.
    # 2.05 mm X offset covers the load-cell spring re-registration.
    arm=radius*far*sin(alpha)/((radius+far)**2+2.05**2)**.5
    closing=6.5*arm
    opening=2*kedge_max*.90*5.03+1.0
    window=bounds['blade_deflection_upper']+.022
    # Rear capture clamps glass onto two separate ground lower stops. The
    # slide centroid is on the positive-X side, outside the supports.
    span=7.0;overhang=29.7;normal_min=.135;vertical=(mass*g+mass*a)*overhang/span/2
    friction_axial=friction/(kheel_max*heel_stop+mass*a)
    lower_margin=.14-(.020+.025+.006*8.8+.015)
    upper_edge=1.14-.305-.050-.035-.04
    # During passive gravity tilt, individual butt supports are retained; a
    # max 0.006 mm differential over 7.0 mm controls remote tip sag.
    r={'scope':'First-article engineering analysis with dry clean slides and both springs intact. No test on an instrument.',
       'units':'millimetres, newtons and N mm unless otherwise indicated',
       'slide':{'length_mm':[74.90,75.10],'width_mm':[24.90,25.10],'thickness_mm':[.98,1.02],
                'max_mass_kg':mass,'verified_min_mu_required':.40,'max_in_plane_acceleration_including_cut_m_s2':a,
                'min_sum_edge_normal_N':nsum,'min_axial_friction_N':friction,
                'max_heel_force_N':kheel_max*heel_stop,'gravity_plus_heel_and_inertia_N':force,
                'friction_only_factor':friction/force,'friction_axial_factor_with_vertical_lands':friction_axial,
                'max_pad_work_mm':window,'allowed_pad_work_mm':.9,'edge_underlap_min_mm':upper_edge},
       'vertical':{'nominal_held_slide_lift_mm':.14,'lower_ground_lands_required_coplanarity_mm':.006,
                   'dock_or_shelf_elevation_mismatch_max_mm':.025,'toe_absolute_height_error_mm':.020,
                   'maximum_loaded_toe_elastic_deflection_mm':.015,'minimum_tip_above_validated_support_plane_mm':lower_margin,
                   'rear_spring_min_per_jaw_N':normal_min,'rear_spring_max_per_jaw_N':.48,
                   'rear_downforce_needed_per_side_N':vertical,'conditional_pitch_restoring_factor':normal_min/vertical,
                   'confirm_bare_heel_contact_or_qualify_label_stack':True,
                   'max_unsupported_tip_height_tolerance_by_reach_mm':.006*8.8,
                   'required_shelf_entry_test':'Gauge all six shelf lips and stage rails with glass extrema and yaw.'},
       'positive_selector':{'jaw_stroke_each_mm':2.,'total_selector_deg':degrees(A),
                    'minimum_spring_work_force_N':6.50,'maximum_spring_work_force_N':8.0,
                    'nominal_spring_gauge_N':7.2,'minimum_working_lever_arm_mm':arm,
                    'minimum_seating_torque_Nmm':closing,'maximum_disturbance_Nmm':opening,
                    'seating_torque_margin_factor':closing/opening,'parasitic_torque_included_Nmm':1.,
                    'vented_servo_cut_test':'Motor mechanically disconnected, station key fully inserted, original cassette shutter or stage clip open, dry loaded glass.',
                    'key_socket_mm':[3.13,2.92,1.74,1.30],
                    'travel_bolt_projected_depth_mm':1.50,'full_seat_bolt_withdrawal_mm':2.95,
                    'closed_loaded_jaw_gauge_per_side_mm':.022,
                    'keeper_transfer_samples':[keeper_at_withdrawal(v) for v in (0.,.15,.2,1.45,2.05,2.50,2.95,4.)]},
       'cuts':{'away_open_empty':'positive bolt + biased OPEN stop, verify both downstream outputs',
               'away_gripped':'positive bolt + biased GRIP stop + confirmed glass, min longitudinal friction and applied vertical clamp',
               'seated_gate_or_clip_open_before_departure':'full key substitutes for travel bolt; physically biased GRIP stop, loaded shoes, both independent downstream terminals and glass',
               'seated_open_with_supported_glass':'spring to OPEN stop; separately retained shelf/closed stage clip must custody glass',
               'partial_change':'station key captured. Bistable spring may settle either way; do not infer final custody or resume from the last request.',
               'transition_and_false_departure':'mixed end indication or lost spring witness inhibits. Other passive cassette shutter interlock belongs to the matched common gate.'}}
    assert closing/opening>1.45 and friction/force>1.07 and window<.90 and upper_edge>.55
    assert lower_margin>0.02 and normal_min>vertical
    return r
if __name__=='__main__':
 (P/'review/cut-budget.json').write_text(json.dumps(evaluate(),indent=2)+'\n')
