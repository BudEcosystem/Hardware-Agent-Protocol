"""Stress the selected retained-power candidate and plot location-dependent camera excursion."""

from concurrent.futures import ProcessPoolExecutor
import json

from motor_harness import json_at
from power_cut_trial import OUT
from retained_stop_trial import run
from stop_reserve import reserve


def main():
    cap = json_at(OUT / "trajectory-stations.json")
    direct = json_at(OUT / "loaded-stops.json")
    study = json_at(OUT / "stop-reserve.json")
    # Carry at least 5 deg/s² of cable acceleration headroom in this fixture study.
    passing = [
        int(k)
        for k, v in study["summary"].items()
        if v["passed"] == v["samples"] and v["maxima"]["cable_accel_deg_s2"] <= 55
    ]
    rate = max(passing)
    nominal = study["stations"][str(rate)]
    worst = max(nominal, key=lambda s: nominal[s]["sensor_mm"])
    critical = direct["worst_nominal_sample"]
    settings = dict(accel_deg_s2=rate, power_available_s=0.85)
    maximum = study["summary"][str(rate)]["maxima"]["motor_on_s"]
    cases = [
        (worst, "supply-one-step-short", maximum - 0.002, {}),
        (worst, "supply-at-last-seat", maximum, {}),
        (critical, "early-supply-loss", 0.05, {}),
        (critical, "J4-late", 0.85, {"close_s": [0.1, 0.1, 0.1, 0.2, 0.1, 0.1]}),
        (critical, "all-late", 0.85, {"close_s": 0.2}),
        (
            critical,
            "J4-unavailable",
            0.85,
            {"brake_available": [True, True, True, False, True, True]},
        ),
    ]
    jobs = [
        (
            station,
            cap["stations"][station],
            name,
            {**settings, "power_available_s": power},
            {**parameters, "trace": True},
        )
        for station, name, power, parameters in cases
    ]
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(run, jobs))
    for row in rows:
        row["energy"] = reserve(row["result"])
    assert study["assembly"] == direct["assembly"] == cap["assembly"]
    (OUT / "candidate-faults.json").write_text(
        json.dumps(
            dict(
                assembly=cap["assembly"],
                candidate_accel_deg_s2=rate,
                min_headroom_deg_s2=5,
                trials=rows,
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    samples = list(cap["stations"])
    coasts = {
        r["station"]: r["result"]["peak_excursion_mm"]["sensor"]
        for r in direct["trials"]
        if r["scenario"] == "nominal"
    }
    fig, ax = plt.subplots(figsize=(9, 4.5), layout="constrained")
    ticks = []
    for i, (leg, title) in enumerate([("out", "Outward"), ("back", "Return")]):
        cols = [
            f"{leg}-{s}"
            for s in ("0", "25", "50", "75", "settled", "peak-sensor-speed")
        ]
        assert all(k in samples for k in cols)
        x = [j + i * 6.7 for j in range(6)]
        ax.bar(
            [j - 0.18 for j in x],
            [coasts[k] for k in cols],
            0.36,
            label="Immediate drive loss" if i == 0 else None,
            color="#a44a34",
        )
        ax.bar(
            [j + 0.18 for j in x],
            [nominal[k]["sensor_mm"] for k in cols],
            0.36,
            label=f"Retained drive at {rate}°/s²" if i == 0 else None,
            color="#286076",
        )
        ticks.extend(x)
        ax.text(x[2] + 0.5, 44, title, ha="center", weight="bold")
    ax.set_xticks(ticks, ["Start", "25%", "50%", "75%", "Park", "Peak\nspeed"] * 2)
    ax.set_ylim(0, 47)
    ax.set_ylabel("Peak camera displacement from stop request (mm)")
    ax.set_xlabel("Start sampled from the recorded 10 N motion")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.17), ncols=2, frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(OUT / "camera-stop-travel.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
