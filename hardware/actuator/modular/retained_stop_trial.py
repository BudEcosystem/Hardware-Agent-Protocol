"""Compare a finite retained-power stop with zero-drive coast on the same sampled motion states."""

from concurrent.futures import ProcessPoolExecutor
import json

from power_cut import simulate
from power_cut_trial import OUT, twin
from motor_harness import json_at


def run(job):
    name, s, case, settings, params = job
    r = simulate(
        twin(),
        s["q_deg"],
        s["v_deg_s"],
        horizon_s=1.2,
        retained_drive=settings,
        **params,
    )
    return dict(
        station=name, scenario=case, settings=settings, parameters=params, result=r
    )


def main():
    capture = json_at(OUT / "trajectory-stations.json")
    direct = json_at(OUT / "loaded-stops.json")
    assert direct["assembly"] == capture["assembly"]
    normal = dict(accel_deg_s2=48, power_available_s=0.85)
    jobs = [(n, s, "controlled", normal, {}) for n, s in capture["stations"].items()]
    critical = direct["worst_nominal_sample"]
    state = capture["stations"][critical]
    jobs.extend(
        [
            (
                critical,
                state,
                "early-supply-loss",
                {**normal, "power_available_s": 0.05},
                {"trace": True},
            ),
            (critical, state, "late-brakes", normal, {"close_s": 0.2, "trace": True}),
            (
                critical,
                state,
                "J4-unavailable",
                normal,
                {
                    "brake_available": [True, True, True, False, True, True],
                    "trace": True,
                },
            ),
            (critical, state, "controlled-trace", normal, {"trace": True}),
        ]
    )
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(run, jobs))
    (OUT / "controlled-stops.json").write_text(
        json.dumps(
            dict(assembly=capture["assembly"], trials=rows), indent=2, allow_nan=False
        )
        + "\n"
    )
    for row in rows:
        s = row["result"]
        c = s["retained_drive"]
        print(
            row["station"],
            row["scenario"],
            s["peak_excursion_mm"]["sensor"],
            s["peak_cable_accel_deg_s2"],
            c["release_reason"],
            c["motor_off_s"],
            s["first_route_violations_s"],
            s["domain_failure"],
        )


if __name__ == "__main__":
    main()
