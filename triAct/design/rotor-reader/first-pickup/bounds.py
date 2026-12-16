"""Conservative rigid-stock and fault bounds for the proposed cassette throat, in mm."""
from pathlib import Path
import json, math
P=Path(__file__).resolve().parent
def evaluate():
    width_min,width_max=24.90,25.10
    throat_min,throat_max=25.14,25.21
    length_min,length_max=74.90,75.10
    # Both rails run from x=-10.35 to +35.10. Allow 0.95 mm
    # of unfinished lead-in/exit in the separation of the effective contacts.
    contact_span=44.50
    tan_yaw=(throat_max-width_min)/contact_span
    yaw=math.atan(tan_yaw)
    lateral=(throat_max-width_min)/2+(31.85-10.35)*tan_yaw
    jaw_error=.050;blade_error=.025
    # Maximum lateral freedom and maximum half-width do not co-occur.
    # d(w) decreases with w; check both endpoints, then reserve an extra
    # 0.050 mm for the first-article loaded-pad/profile mismatch.
    def demand(w):
        side=(throat_max-w)/2 + (31.85-10.35)*(throat_max-w)/contact_span
        return .480 + (w-25.)/2 + side + jaw_error + blade_error
    profile_allowance=.050
    deflection=max(demand(w) for w in (width_min,width_max)) + profile_allowance
    # Selected and stationary contact occupy different lateral positions.
    # The closest stationary tine is at +5.4. Ignore the other, favorable tine.
    coord_err=.025;gate_err=.035;tip_bend=.050
    recapture_margin=.220-(9.95-5.40)*tan_yaw-coord_err-gate_err-tip_bend
    # Max X projection of all four corners at the largest feasible yaw.
    full_x=length_max*math.cos(yaw)+width_max*math.sin(yaw)
    remaining=(37.90+37.50)-full_x-coord_err-.035
    # Positive example of a soft-fault: actual toe intersects a slide held
    # 30 mm out of its centered shelf. It cannot simultaneously be fully
    # closed and leave the rectangular glass intact in this configuration.
    fault_overlap=.60*1.50*1.0
    return dict(unit='mm',input='Engineering acceptance bands to gauge on each shelf and stock batch.',
        original_nominal_stock_center_x_closed=[-.22,.40],
        original_open_near_side_hard_bound=None,
        stock_length=[length_min,length_max],stock_width=[width_min,width_max],stock_thickness_model=1.0,
        throat=[throat_min,throat_max],minimum_stock_side_clearance=throat_min-width_max,
        contact_span=contact_span,max_abs_yaw_degrees=math.degrees(yaw),
        max_abs_lateral_at_gripper=lateral,blade_deflection_upper=deflection,
        loaded_pad_profile_allowance=profile_allowance,available_deflection=.900,remaining_deflection=.900-deflection,
        stationary_to_closed_gate=0.220,stationary_to_gate_recapture_lower=recapture_margin,
        full_rotated_stock_x_max=full_x,mask_to_rear_clearance_lower=remaining,
        assumed_world_x_passage=[-117.50,-42.10],
        stalled_partly_withdrawn_glass_center=[-110,-144,156],
        closed_tooth_overlap_lower_mm3=fault_overlap,
        conditions=['No chipped/warped glass or raised label edge in the guides.',
           'Two rigid side contacts across 44.50 or more, actual keeper position within 0.025 and deflection at most 0.050.',
           'Closed gate face and rear stop within 0.035; measured near-parallel plan view and tested closed jaws.',
           'These bounds address stock within a supported cassette. An interrupted withdrawal is separately tested.'])
if __name__=='__main__':
    result=evaluate()
    assert result['remaining_deflection']>0 and result['stationary_to_gate_recapture_lower']>0 and result['mask_to_rear_clearance_lower']>0
    (P/'review/stock-bounds.json').write_text(json.dumps(result,indent=2)+'\n')
