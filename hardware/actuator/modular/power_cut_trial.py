"""Interrupt the recorded fitted-stock 10 N approach and return at actual moving joint states."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import json

import numpy as np

from coupon_fit import OUT as COUPONS
from coupon_route_trial import LAYOUT
from kit import CLOSE_S, HOLDING_NM, Layout
from motor_harness import BASE, json_at
from twin import Twin

OUT = COUPONS.parent / "power-cut"


class MovingTwin(Twin):
    def screen(self, d, static):
        super().screen(d, static)
        self.path.append(
            (
                float(d.time),
                np.degrees(d.qpos).copy(),
                np.degrees(d.qvel).copy(),
                d.site("sensor").xpos.copy(),
            )
        )


def capture():
    record = json_at(COUPONS / "loaded-trial.json")
    twin = MovingTwin(Layout.read(BASE / LAYOUT), tool_force_n=record["force_n"])
    assert twin.layout.identity == record["assembly"]
    start = record["start_deg"]
    stations = {}
    for name, key, target in [
        ("out", "operation", record["target_deg"]),
        ("back", "return_operation", record["start_deg"]),
    ]:
        twin.path = []
        data = twin.move(start, target)
        start = np.degrees(data.qpos)
        np.testing.assert_allclose(start, record[key]["result"], atol=1e-8, rtol=0)
        time, q, v, sensor = map(np.array, zip(*twin.path))
        travel = np.r_[0, np.linalg.norm(np.diff(q, axis=0), axis=1).cumsum()]
        index = {
            f"{name}-{n}": np.searchsorted(travel, travel[-1] * n / 100)
            for n in (0, 25, 50, 75)
        }
        index[name + "-settled"] = len(q) - 1
        index[name + "-peak-sensor-speed"] = (
            np.argmax(np.linalg.norm(np.diff(sensor, axis=0), axis=1) / np.diff(time))
            + 1
        )
        for label, j in index.items():
            stations[label] = dict(
                operation_id=record[key]["operationId"],
                time_s=time[j],
                q_deg=q[j].tolist(),
                v_deg_s=v[j].tolist(),
            )
    out = dict(
        assembly=record["assembly"], tool_force_n=record["force_n"], stations=stations
    )
    (OUT / "trajectory-stations.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


@lru_cache
def twin():
    r = json_at(OUT / "trajectory-stations.json")
    t = Twin(Layout.read(BASE / LAYOUT), tool_force_n=r["tool_force_n"])
    assert t.layout.identity == r["assembly"]
    return t


def trial(job):
    label, station, scenario, params = job
    run = twin().cut(
        station["q_deg"], station["v_deg_s"], trace=scenario != "nominal", **params
    )
    return dict(station=label, scenario=scenario, parameters=params, result=run)


def main(reuse_stations=False):
    OUT.mkdir(exist_ok=True)
    reference = (
        json_at(OUT / "trajectory-stations.json") if reuse_stations else capture()
    )
    source = json_at(COUPONS / "loaded-trial.json")
    assert (
        reference["assembly"] == source["assembly"]
        and reference["tool_force_n"] == source["force_n"]
    )
    assert {s["operation_id"] for s in reference["stations"].values()} == {
        source[k]["operationId"] for k in ("operation", "return_operation")
    }
    jobs = [(label, s, "nominal", {}) for label, s in reference["stations"].items()]
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(trial, jobs))
        worst = max(rows, key=lambda r: r["result"]["peak_excursion_mm"]["sensor"])
        label = worst["station"]
        cases = [
            ("nominal-trace", {}),
            ("half-torque", dict(brake_torque_nm=HOLDING_NM / 2)),
            ("late-all", dict(close_s=2 * CLOSE_S)),
            ("no-brakes", dict(brake_available=False)),
        ]
        for axis in range(6):
            available = [True] * 6
            available[axis] = False
            cases.append((f"J{axis + 1}-unavailable", dict(brake_available=available)))
        rows.extend(
            pool.map(
                trial,
                [
                    (label, reference["stations"][label], key, params)
                    for key, params in cases
                ],
            )
        )
    report = dict(
        assembly=reference["assembly"],
        tool_force_n=reference["tool_force_n"],
        nominal_closure_s=CLOSE_S,
        assumed_nominal_friction_nm=HOLDING_NM,
        worst_nominal_sample=label,
        trials=rows,
    )
    (OUT / "loaded-stops.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    for r in rows:
        s = r["result"]
        print(
            r["station"],
            r["scenario"],
            s["settled_from_s"],
            s["peak_excursion_mm"]["sensor"],
            s["domain_failure"],
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-stations", action="store_true")
    main(parser.parse_args().reuse_stations)
