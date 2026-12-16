"""Calculate force, stopping, tolerance and power bounds for a weighed dry cassette."""
import json
from pathlib import Path
from math import sqrt
HERE=Path(__file__).resolve().parent
g=9.80665
m=.350                           # commissioning maximum in kg, including moving hardware
v=.008                           # commissioning maximum indexing speed, m/s
load=m*g
preload=19-17.9
stroke=2.45
spring_rate=.31                  # N/mm per LCM035B 09 music-wire spring
# Loose-bound temperature/voltage/R tolerances, not a Johnson Electric hot-force guarantee.
cold_I=12.6/(20.70*.95*(1+.00393*(10-20)))
hot_multiplier=(10.8/(12*1.05*(1+.00393*(70-20))))**2
F3=12.8*.27801385                 # ounce-force at 3.175 mm; applied physical gap is 2.45
F1=21.2*.27801385                 # ounce-force at 1.524 mm
FH=46.1*.27801385
# 2 limits from geometry: armature/dog friction under supported load; both springs +10%.
max_drag=.22
force_bins=[]
# At larger gaps the spring is still near its applied length. A monotonic force assumption
# bounds each of the two intervals by the next higher catalog stroke point.
for maxgap, mingap, typical in ((stroke,1.524,F3),(1.524,0.,F1)):
    end=stroke-mingap
    f_spring=2*spring_rate*1.1*(preload+end)
    force_bins.append(dict(gap_interval_mm=[mingap,maxgap],cold_catalog_lower_N=typical,
        max_spring_and_drag_N=f_spring+max_drag,
        hot_low_voltage_projection_N=typical*hot_multiplier))
# The catalogue provides a typical force curve only. Perform hot qualification against
# measured spring curves; the independent bounds can fail with corner combinations.
fall=37.5+.65                      # distance in mm before lower catcher
stop_stroke=2.20
k=3*26.78*.9                       # three music-wire springs at -10% design allowance
cp=.35                             # minimum retained preload after shimming, mm
E=.5*m*v*v+load*fall/1000
# Work balance includes gravity during additional compression. Units N, mm, mJ.
b=(k*cp-load)
x=(-b+sqrt(b*b+2*k*E*1000))/k
peak=(3*26.78*1.1)*(.65+stop_stroke)
# Emergency tooth acceptance is conditional on actual brake decay and the guide friction.
movmass=.032                       # incl 20.1g armature, dog, crosspin, both vanes
Freturn=2*spring_rate*.90*(preload-.08)-.18
a_dog=Freturn/movmass
tooth_time=sqrt(2*.00080/a_dog)     # 0.80 mm useful insertion from crest
window=1.64-.65-.12
vlimit=window/tooth_time/1000
stress={}
for label,width,t,arm in [('dog',6.4,.60,1.95),('rack',6.5,.80,2.50)]:
    stress[label]=1.8*(6*50*arm/(width*t*t)) # 50N witnessed peak normal catch; Kt assumed
reports={
 'qualification_inputs':{'weigh_moving_mass_kg_max':m,'actual_speed_mm_s_max':v*1000,'installed_combined_moving_armature_dog_kg_max':movmass},
 'coil':{'rated_V':12,'rated_A':.58,'cold_worst_A_at_12_6V_10C':cold_I,'guarded_EXT_total_A':cold_I+.48+.36,
         'motor_input_test_cap_A':.48,'other_EXT_motion_load_cap_A':.36,'upstream_motion_limit_nominal_A':1.99,
         'cold_typical_force_N_at_3_175mm':F3,'hot_projection_multiplier':hot_multiplier,
         'spring_engaged_N':2*spring_rate*preload,'spring_retracted_N':2*spring_rate*(preload+stroke),
         'supported_drag_limit_N':max_drag,'bounded_force_bins':force_bins,'hold_force_at_zero_nominal_N':FH,
         'bench_accept_hot_axis_supported_pull_margin_N_min':.18},
 'dog_window':{'nominal_engagement_mm':1.55,'fully_retracted_gap_mm':.90,'rack_root_clearance_mm':.85,
               'machined_pitch_mm':2.5,'maximum_optical_early_on_mm':.375+.15+.10,
               'min_applied_overlap_mm':1.55-.375-.15-.10-.15,
               'min_released_clearance_mm':.90-.375-.15-.10-.10,
               'supported_unload_mm':.12,'accept_seated_level_mm':.05,'clear_vertical_width_before_full_tongue_mm':window},
 'gravity_catch':{'static_force_N':load,'equivalent_lossless_screw_torque_Nm':load*.002/(2*3.14159265),
                  'sampled_peak_tooth_force_limit_N':50,'proof_stress_required_MPa':700,
                  'screening_bending_stress_MPa_at_50N':stress,'return_net_N_min':Freturn,
                  'assumed_insertion_from_crest_mm':.8,'spring_only_insertion_time_ms':tooth_time*1000,
                  'conditional_window_velocity_mm_s':vlimit*1000,
                  'free_fall_35ms_mm_at_8mm_s':(v*.035+g*.035*.035/2)*1000,
                  'full_stroke_energy_J_at_first_catcher_contact':E,
                  'minimum_aggregate_end_spring_rate_N_mm':k,'stop_compression_mm':x,
                  'bottom_stop_clearance_mm':.65,'metal_endstop_compression_limit_mm':stop_stroke,
                  'residual_thread_end_mm_after_hard_stop_and_0_20_tolerance':3.50-.65-stop_stroke-.20,
                  'peak_upper_force_bound_at_hard_stop_N':peak,'min_energy_to_hard_stop_J':k*(cp*stop_stroke+stop_stroke**2/2)/1000,
                  'emergency_keeper_snap_travel_mm_from_last_slot':107.-105.48,
                  'keeper_nominal_overlap_mm':.75,
                  'keeper_load_case_each_N':peak/2,
                  'keeper_formed_lip_approx_MPa_K1_6':1.6*6*(peak/2)*1.85/(6.0*.80**2),
                  'commissioning': 'A whole-stroke loss is an emergency, not a valid transfer. The end catcher handles stored energy; dummy-load shock/deflection, hold/rebound, fork levels and glass retention require tests.'}}
assert all(v['hot_low_voltage_projection_N']>v['max_spring_and_drag_N']+.18 for v in force_bins)
assert reports['gravity_catch']['keeper_formed_lip_approx_MPa_K1_6']<900
assert cold_I+.48+.36<1.6 and x<stop_stroke and min(reports['dog_window'][k] for k in ('min_applied_overlap_mm','min_released_clearance_mm'))>0
assert reports['gravity_catch']['residual_thread_end_mm_after_hard_stop_and_0_20_tolerance']>0
(HERE/'review'/'load.json').write_text(json.dumps(reports,indent=2)+'\n')
print('full fall recovery',x,'mm; projected pull bins',force_bins,'keeper stress',reports['gravity_catch']['keeper_formed_lip_approx_MPa_K1_6'])
