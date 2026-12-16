"""Worst-case cartridge, nonworking root, angular registration and finite-light intervals, in millimetres."""

from pathlib import Path
from itertools import product
import json

P = Path(__file__).resolve().parent


def assess():
    values = []
    # Optical support/centering are installed, scope-qualified variables. A
    # catalog reference dimension in parentheses is not a manufactured limit.
    for hole, beam, reg, groove, shoe, wear in product(
        (0.310, 0.330),
        (0.100, 0.150),
        (-0.055, 0.055),
        (1.832, 1.848),
        (1.755, 1.765),
        (0, 0.017),
    ):
        play = groove - shoe + wear
        # The total one-sided early light for either portal, under worst clock/direction.
        early = (hole + beam) / 2 + abs(reg)
        full = hole / 2 - beam / 2 - abs(reg)
        # The extra .010 is intentional root clearance above the nominal native .110.
        engage = 0.98 - 0.20 - 0.010 - 0.08 - play - early
        manual = 1.15 - 0.20 - 0.08 - play - early
        values.append((play, early, full, engage, manual))

    def low(i):
        return min(r[i] for r in values)

    def hi(i):
        return max(r[i] for r in values)

    rb = 0.120 - 0.005 - 0.055 - 0.005 - 0.015 - 0.010 - 0.005
    lifting = 0.44 - 0.300 - 0.055 - 0.005 - 0.015 - 0.010 - 0.005
    # Runout/tilt, nonparallelism, and foreign film: gauge projections by rolling a
    # full turn of the assembled collar while side-loading the fork in its guide.
    turn_clearance = (1.832 - 1.765) - 0.020 - 0.012 - 0.008
    assert (
        min(low(2), low(3) - 0.260, low(4) - 0.430, turn_clearance, rb, lifting)
        > 0.0249 - 1e-9
    )
    ret = {
        "enumerated_bound_corners": len(values),
        "received_groove_mm": [1.832, 1.848],
        "ground_fork_mm": [1.755, 1.765],
        "as_new_total_float_mm": [1.832 - 1.765, 1.848 - 1.755],
        "end_of_service_total_float_including_0_017mm_wear": hi(0),
        "minimum_running_fit_allowances_mm": {
            "loaded_total_face_runout_including_fitted_stem_tilt": 0.020,
            "additional_face_nonparallelism_and_form": 0.012,
            "thermal_or_clean_film": 0.008,
        },
        "minimum_remaining_running_width_mm": turn_clearance,
        "optical_fitted_conditions_mm": {
            "vane_window": [0.310, 0.330],
            "max_effective_slit_width_at_permissive_threshold": 0.150,
            "maximum_per_head_absolute_end_stop_registration_error_including_thermal_drift": 0.055,
            "qualified_X_light_support": [14.91, 15.63],
            "min_side_opaque_material_to_support_in_X": 0.030,
        },
        "minimum_full_beam_edge_reserve_at_both_stops_mm": low(2),
        "largest_possible_any_light_from_respective_stop_mm": hi(1),
        "dark_for_both_over_open_interval_mm": [hi(1), 2.35 - hi(1)],
        "guaranteed_missing_vane_path": "both clear if the source/receiver electronics pass their own optical interrogation",
        "engaged_full_depth_overlap_minimum_mm": low(3),
        "excess_over_compulsory_0_260mm": low(3) - 0.260,
        "released_dog_separation_minimum_mm": low(4),
        "excess_over_previous_0_430mm": low(4) - 0.430,
        "comparison": {
            "prior_CR01_at_0_200mm_guard_mm": 0.98 - 0.20 - 0.08 - 0.44 - 0.20,
            "new_CR01B_at_legacy_0_200mm_guard_mm": 0.98
            - 0.20
            - 0.010
            - 0.08
            - hi(0)
            - 0.20,
            "old_clearance_fork_with_new_window_mm": 0.98
            - 0.20
            - 0.010
            - 0.08
            - 0.44
            - hi(1),
            "perfectly_registered_infinitesimal_ENG_with_old_fork_zero_reserve_mm": 0.98
            - 0.20
            - 0.08
            - 0.44,
        },
        "gross_common_high_idler_and_stop_mismatch_covered_mm": [-0.28, 0.28],
        "maximum_required_match_offset_mm": 0.28 + 0.010 + 0.005 + 0.005,
        "selective_fork_groove_midplane_offset_range_mm": [-0.30, 0.30],
        "aligned_root_reference_gap_at_high_idler_mm": 0.120,
        "maximum_absolute_one_sided_lost_motion_from_accepted_midplane_mm": 0.055,
        "gauge_uncertainty_mm": 0.005,
        "midplane_match_tolerance_mm": 0.005,
        "maximum_end_stop_repeatability_mm": 0.015,
        "root_or_sleeve_TIR_mm": 0.010,
        "further_thermal_mm": 0.005,
        "minimum_nonworking_root_clearance_at_seated_end_mm": rb,
        "minimum_upper_sleeve_axial_clearance_at_full_release_mm": lifting,
        "minimum_offphase_tip_stop_fork_lift_mm": 1.20 - 0.20 - 0.010 - 0.08 - hi(0),
        "minimum_true_reference_overlap_after_transfer_mm": 0.770,
        "example_minimum_raw_if_combined_reference_uncertainty_0_015_mm": 0.785,
        "test_scope": "Admitted manufacturing, installation and service population. In-situ test bounds effective optical support, roots, midplane, high idler, and endpoint repeatability. No absolute as-delivered GUARD follows from the catalog optical slit/centre reference dimensions.",
        "physical_rejection": [
            "Reject W/T or effective shifter lost motion outside the limits, installed optical support wider than .150, or thermal/mount drift over .055 from either end centre.",
            "Reject misalignment outside ±.30 mm match stock, a nonworking root gap below .120 ±.005 in the stipulated high-idler fixture, or less than .770 mm true full-depth overlap at the installed equivalent reference, with all measurement, transfer, match and repeatability uncertainty deducted. Reject if the actual root, upper sleeve and overlap intervals conflict.",
            "Reject if a whole-clock loaded indicator sweep exhausts the allocated running width, actual terminal repeatability exceeds .015, or fractured/dirty optics can produce a valid ENG at the wrong mechanical position.",
        ],
    }
    assert ret["minimum_offphase_tip_stop_fork_lift_mm"] > hi(1)
    return ret


if __name__ == "__main__":
    d = assess()
    d["native_sha256"] = json.loads((P / "review/installed.json").read_text())[
        "native_sha256"
    ]
    (P / "review/tolerance.json").write_text(json.dumps(d, indent=2) + "\n")
