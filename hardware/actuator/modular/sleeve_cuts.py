"""Probe as-cut free length at each lead's limiting observed bend and support-load conditions."""

from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from harness_elastic import elastic_span
from harness_sleeve import installed_sleeve
from motor_harness import BASE, DEST, STARTS, Layout, carrier_frames, json_at, points


def probe(inputs):
    label, condition, station, q, ei, modulus = inputs
    layout = Layout.read(BASE / "six-axis-360-ace-rack-d.json")
    config = layout.harness
    axis, branch = label.split("-")
    i, k = int(axis[1:]) - 1, ("motor", "feedback").index(branch)
    frame = carrier_frames(layout, q, config["clocks"])[i]
    start = points(frame, STARTS)[k]
    end = np.array(config["anchors_mm"][i][k])
    length = config["lengths_mm"][i][k]
    sleeve = installed_sleeve(config, label)
    cuts = []
    for offset in (-5, -2, -1, 0, 1, 2, 5):
        _, r = elastic_span(
            start, frame[:3, 1], end, length + offset, k, 6, ei, modulus, sleeve
        )
        cuts.append(
            dict(
                offset_mm=offset,
                min_radius_mm=r["min_radius_mm"],
                max_support_n=r["max_support_n"],
                passing=r["min_radius_mm"] >= 100 and r["max_support_n"] <= 10,
            )
        )
    return dict(
        lead=label,
        condition=condition,
        station=station,
        cable_ei_nmm2=ei,
        boot_modulus_mpa=modulus,
        nominal_free_length_mm=length,
        cuts=cuts,
    )


def main():
    out = DEST / "rack-d"
    source = json_at(out / "sleeve-validation.json")
    extremes = {}
    for station in source["stations"]:
        for case in station["cases"]:
            for lead in case["leads"]:
                for condition, score in (
                    ("bend", lead["min_radius_mm"]),
                    ("support", -lead["max_support_n"]),
                ):
                    key = (lead["lead"], condition)
                    if key not in extremes or score < extremes[key][0]:
                        extremes[key] = (
                            score,
                            (
                                *key,
                                station["station"],
                                station["joints_deg"],
                                case["cable_ei_nmm2"],
                                case["boot_modulus_mpa"],
                            ),
                        )
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(probe, [v[1] for v in extremes.values()]))
    bad = [
        (r["lead"], r["condition"], c["offset_mm"])
        for r in results
        for c in r["cuts"]
        if not c["passing"]
    ]
    report = dict(assembly=source["assembly"], cases=results, failed=bad)
    (out / "cut-sensitivity.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Failed cut cases", bad)


if __name__ == "__main__":
    main()
