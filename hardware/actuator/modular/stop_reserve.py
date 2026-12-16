"""Screen stop ramps and estimate separate motor-bus and brake-rail energy at measured stations."""

from concurrent.futures import ProcessPoolExecutor
import json

from motor_harness import json_at
from power_cut_trial import OUT
from retained_stop_trial import run

# FHA-17C-L, ratio 100, engineering guide table 12.1, cold line-to-line resistance.
# Balanced three-phase winding losses use 1.5 R_LL I_line,rms².
K_T = 42.0
R_LL = 15.7
ASSUMPTIONS = dict(
    shaft_delivery_efficiency=0.80,
    copper_to_bus_efficiency=0.90,
    cabinet_load_cases_w=[25, 50, 100],
    regeneration_credit=0.0,
    output_torque_per_line_rms_a=K_T,
    line_to_line_ohm_20c=R_LL,
    released_brake_current_a=0.15,
    brake_rail_v=24,
)


def reserve(result):
    drive = result["retained_drive"]
    copper = 1.5 * R_LL * sum(drive["squared_torque_integral_nm2s"]) / K_T**2
    motoring = sum(drive["positive_shaft_work_j"])
    motor_bus = (
        motoring / ASSUMPTIONS["shaft_delivery_efficiency"]
        + copper / ASSUMPTIONS["copper_to_bus_efficiency"]
    )
    return dict(
        motor_on_s=drive["motor_off_s"],
        coil_on_s=drive["brake_command_s"],
        positive_shaft_j=motoring,
        absorbed_shaft_j=-sum(drive["negative_shaft_work_j"]),
        cold_copper_j=copper,
        bus_j_by_cabinet_w={
            str(w): motor_bus + w * drive["motor_off_s"]
            for w in ASSUMPTIONS["cabinet_load_cases_w"]
        },
        separate_24v_coil_j=len(drive["peak_drive_torque_nm"])
        * 24
        * 0.15
        * drive["brake_command_s"],
    )


def main():
    captured = json_at(OUT / "trajectory-stations.json")
    existing = json_at(OUT / "controlled-stops.json")
    assert existing["assembly"] == captured["assembly"]
    jobs = [
        (name, station, "controlled", dict(accel_deg_s2=a, power_available_s=0.85), {})
        for a in (36, 54, 58)
        for name, station in captured["stations"].items()
    ]
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(run, jobs))
    rows += [r for r in existing["trials"] if r["scenario"] == "controlled"]
    by_rate = {}
    for row in rows:
        r = row["result"]
        rate = row["settings"]["accel_deg_s2"]
        by_rate.setdefault(rate, {})[row["station"]] = dict(
            sensor_mm=r["peak_excursion_mm"]["sensor"],
            cable_accel_deg_s2=r["peak_cable_accel_deg_s2"],
            max_torque_nm=max(r["retained_drive"]["peak_drive_torque_nm"]),
            passed=bool(
                r["settled_from_s"] is not None
                and r["within_normal_cable_acceleration"]
                and r["within_normal_cable_speed"]
                and r["within_cable_twist"]
                and not r["first_route_violations_s"]
                and r["completed_horizon"]
                and r["retained_drive"]["torque_saturation_s"] == 0
                and r["retained_drive"]["release_reason"] == "brakes-confirmed"
            ),
            **reserve(r),
        )
    for stations in by_rate.values():
        assert stations.keys() == captured["stations"].keys()
    summary = {}
    for rate, stations in sorted(by_rate.items()):
        sample = list(stations.values())
        summary[rate] = dict(
            samples=len(sample),
            passed=sum(s["passed"] for s in sample),
            maxima={
                k: max(s[k] for s in sample)
                for k in (
                    "sensor_mm",
                    "cable_accel_deg_s2",
                    "max_torque_nm",
                    "motor_on_s",
                    "separate_24v_coil_j",
                )
            },
            peak_bus_j_by_cabinet_w={
                str(w): max(s["bus_j_by_cabinet_w"][str(w)] for s in sample)
                for w in ASSUMPTIONS["cabinet_load_cases_w"]
            },
        )
    record = dict(
        assembly=captured["assembly"],
        assumptions=ASSUMPTIONS,
        summary=summary,
        stations=by_rate,
    )
    (OUT / "stop-reserve.json").write_text(
        json.dumps(record, indent=2, allow_nan=False) + "\n"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
