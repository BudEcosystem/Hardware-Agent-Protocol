"""Replay checkpoint receipts against the optical mesh, electrical network and spindle twin."""

import json
import math
from pathlib import Path

import numpy as np

from index_gauge.beam_station import Station
from index_gauge.line_corners import independent
from index_gauge.line_monitor import Channel
from index_gauge.line_replay import classify
from index_gauge.proof_cycle import PARK, route
from index_gauge.trial import inspection_certified, observed_in_order
from kit import Layout
from twin import Twin

HERE = Path(__file__).resolve().parent


def mechanical(mode):
    twin = Twin(Layout.read(HERE / "spindle.json"))
    at = [0.0]
    actual = []
    time_s = [0.0, 0.1]
    q_deg = [0.0, 0.0]
    stops = [dict(station="park", phase="park", time_s=0.05)]
    for pose in route(mode):
        samples = []
        end = twin.move(at, [pose.angle], samples=samples)
        angles = np.array([v[0][0] for v in samples])
        speed = np.array([v[1][0] for v in samples])
        actual.append(
            dict(
                angle_deg=pose.angle,
                settled_deg=float(np.degrees(end.qpos[0])),
                time_s=float(end.time),
                peak_speed_deg_s=float(np.max(np.abs(speed))),
                travelled_deg=float(np.abs(np.diff(angles)).sum()),
            )
        )
        t0 = time_s[-1]
        time_s.extend(t0 + np.arange(1, len(angles)) * twin.model.opt.timestep)
        q_deg.extend(angles[1:])
        stops.append(
            dict(station=pose.station, phase=pose.phase, time_s=time_s[-1] + 0.05)
        )
        time_s.append(time_s[-1] + 0.1)
        q_deg.append(angles[-1])
        at = np.degrees(end.qpos).tolist()
    angles = [0] + [p.angle for p in route(mode)]
    if mode == "paired":
        fps = 25
        times = np.arange(math.ceil(time_s[-1] * fps) + 1) / fps
        track = dict(
            fps=fps,
            shaft_deg=np.interp(times, time_s, q_deg).round(7).tolist(),
            stops=[
                dict(
                    frame=1 + round(p["time_s"] * fps),
                    name=(p["station"] + " " + p["phase"]).strip(),
                )
                for p in stops
            ],
        )
        (HERE / "results/proof-motion.json").write_text(
            json.dumps(track, indent=2) + "\n"
        )
    return dict(
        steps=actual,
        commanded_travel_deg=float(np.abs(np.diff(angles)).sum()),
        simulated_motion_s=sum(v["time_s"] for v in actual),
        acquisition_s=0.1 * len(angles),
    )


def audit(path):
    r = json.loads(path.read_text())
    sequence = [PARK, *route(r["proof"])]
    beam = Station()
    previous = {}
    rows = r["physical_observations"]
    # Checkpoint runs request exactly one fresh acquisition at each reached position.
    assert len(rows) <= len(sequence)
    samples = 0
    failed = False
    decisions = []
    fault_active = False
    for i, (p, row) in enumerate(zip(sequence, rows)):
        assert not failed and abs(row["encoder_deg"] - p.angle) < 0.1
        if p.phase == "index" and p.station in (
            r["degraded_at"],
            r["swapped_at"],
            r["wire_opens_at"],
        ):
            fault_active = True
        clock = (90 if r["slip_at_break"] else 0) if fault_active else 0
        if fault_active and r["swapped_at"]:
            clock = 2.8 if r["swapped_at"] == "B" else -2.8
        clock += r["clock_error_deg"]
        broken = (
            [r["wire_opens_at"], "web"]
            if fault_active and r["wire_opens_at"]
            else ["A", "web"]
            if r["dark_wire"]
            else None
        )
        assert row["broken"] == broken
        optical = beam.read(
            row["encoder_deg"], clock, beam_radius_mm=r["beam_radius_mm"]
        )
        assert optical == row["optical"] and row["fixture_clock_deg"] == clock
        delivered = {}
        for site, signals in optical.items():
            delivered[site] = {}
            for channel, value in signals.items():
                key = (site, channel)
                resistance = (
                    3500 if fault_active and key == (r["degraded_at"], "web") else 0
                )
                endpoint = independent(
                    Channel(cable_ohms=resistance),
                    value,
                    "open" if list(key) == broken else None,
                )
                voltage = previous.get(key, 0)
                codes = row["adc_codes"][site][channel]
                assert len(codes) == 21
                for j, code in enumerate(codes):
                    if j:
                        voltage = endpoint + (voltage - endpoint) * math.exp(-5 / 20)
                    assert abs(round(voltage * 4095 / 10) - code) <= 1
                    samples += 1
                previous[key] = voltage
                tail = {classify(c) for c in codes[-6:]}
                delivered[site][channel] = tail.pop() if len(tail) == 1 else "fault"
            if fault_active and site == r["swapped_at"]:
                x = delivered[site]
                delivered[site] = {"web": x["hole"], "hole": x["web"]}
        assert delivered == row["states"]
        failed = delivered != p.expected()
        if r["model"]:
            decision = json.loads(r["inference"][i]["reply"]["message"]["content"])[
                "action"
            ]
            assert r["inference"][i]["reply"]["eval_count"] > 0
            assert decision == ("reject" if failed else r["inference"][i]["choices"][1])
            decisions.append(decision)
    angles = [p.angle for p in sequence[: len(rows)]]
    assert observed_in_order(r["calls"], angles, rows)
    assert len(r["operations"]) == len(rows) - 1
    assert all(x["state"] == "completed" and x["leaseId"] for x in r["operations"])
    assert r["answer"]["passed"] is (not failed and len(rows) == len(sequence))
    return dict(
        moves=angles[1:],
        adc_samples=samples,
        inference_decisions=decisions,
        inspection_report=r["answer"],
        qualifies=inspection_certified(
            r["calls"], rows, r["operations"], r["assembly"]
        ),
        false_alignment_accepted=bool(
            r["answer"]["passed"] and any(row["fixture_clock_deg"] for row in rows)
        ),
    )


if __name__ == "__main__":
    runs = {
        p.parent.name: audit(p)
        for pat in ("proof-check-*", "proof-final-*")
        for p in sorted((HERE / "results").glob(pat + "/trial.json"))
    }
    free = {}
    for p in sorted((HERE / "results").glob("proof-qwen-*/trial.json")):
        r = json.loads(p.read_text())
        free[p.parent.name] = dict(
            answer=r["answer"],
            moves=len(r["operations"]),
            harness_pass=r["passed"],
            qualifies=inspection_certified(
                r["calls"], r["physical_observations"], r["operations"], r["assembly"]
            ),
        )
    report = dict(
        runs=runs,
        direct_tool_runs=free,
        timing={m: mechanical(m) for m in ("point", "single", "paired")},
    )
    (HERE / "results/proof-replay.json").write_text(json.dumps(report, indent=2) + "\n")
    for m, v in report["timing"].items():
        print(m, v["commanded_travel_deg"], v["simulated_motion_s"], v["acquisition_s"])
