"""Free-tip displacement if a motor-side angle loop cannot correct power-cable windup."""

import numpy as np


def free_tip(layout, moves, history, branch_rate, root_neutral_deg):
    stiffness = layout.mount_properties["simulated_motor"]["gear_nm_rad"]
    bundle = branch_rate * np.array([3.0, 2.0, 1.0, 0.0])
    neutral = np.array([root_neutral_deg, 0.0, 0.0, 0.0])

    def settled(q):
        # Static equilibrium of ideal linear gear and cable springs, joint by joint.
        return (stiffness * q + bundle * neutral) / (stiffness + bundle)

    zero = np.zeros(4)
    original = layout.frames(zero)[1]
    registered = original @ np.linalg.inv(layout.frames(settled(zero))[1])
    rows = []
    for move, segment in zip(moves, history, strict=True):
        if move["state"] != "completed":
            continue
        q = np.array(segment["last_screened_output_deg"])
        pose = layout.frames(q)[1]
        actual = registered @ layout.frames(settled(q))[1]
        for depth in (25, 50):
            offset = np.array([0.0, 0.0, depth, 1.0])
            shift = ((actual - pose) @ offset)[:3]
            rows.append(
                dict(
                    operation=move["operation_id"],
                    phase=move["phase"],
                    pose_deg=q.tolist(),
                    contact_mm=depth,
                    delta_mm=shift.tolist(),
                    radial_mm=float(np.linalg.norm(pose[:3, :2].T @ shift)),
                    total_mm=float(np.linalg.norm(shift)),
                )
            )
    return dict(
        gear_nm_rad=stiffness,
        worst_radial=max(rows, key=lambda x: x["radial_mm"]),
        worst_total=max(rows, key=lambda x: x["total_mm"]),
        endpoints=len(rows) // 2,
    )


def guide_comparison(layout, stations, mechanics, traces, rate):
    """Resolve guide contact on the same insertions with or without residual cable windup."""
    from joint_mount_chd_bearing_gravity import BearingRegistration
    from joint_mount_chd_foundation_dynamics import GuideLoads
    from joint_mount_chd_reversal_sweep import insertion_state, screen_insertion

    loads = GuideLoads(layout, stations, [])
    bearing = np.array(mechanics["bearing_gravity"]["stiffness_nm_rad"])
    loads.registration = BearingRegistration(layout, loads.mount, bearing)
    gear = layout.mount_properties["simulated_motor"]["gear_nm_rad"]
    bundle = rate * np.array([3, 2, 1, 0])
    # Only J1 has a nonzero neutral. Its fixed offset at zero is exactly
    # removed by the registered home yaw, so q after registration is scaled.
    results = []
    for operation, (station, segments) in traces.items():
        q = np.radians(np.concatenate(segments))
        comparisons = {}
        for mode, measured in (
            ("output_feedback", q),
            ("motor_only", q * gear / (gear + bundle)),
        ):
            state = insertion_state(layout, loads, station, measured, bearing)
            focus = station == "focus"
            result = screen_insertion(
                station,
                measured,
                *state,
                guide_compliance=mechanics["focus_guide_compliance_yz_mm_n"]
                if focus
                else None,
                local_force_n=mechanics["focus_local_process_force_n"]
                if focus
                else None,
            )
            if focus and "peak_guide_radial_n" in result:
                result["inside_20n_focus_characterization"] = (
                    result["peak_guide_radial_n"] <= 20
                )
            if "unresolved" in result and not focus:
                # The scalar law switches a single contact plane. Keep that result
                # and solve a separate liner model permitting two simultaneous sites.
                result["two_contact_isotropic_liner"] = screen_insertion(
                    station, measured, *state, guide_compliance=(0.01, 0.0, 0.01)
                )
            comparisons[mode] = result
        results.append(dict(operation=operation, station=station, **comparisons))
    return results
