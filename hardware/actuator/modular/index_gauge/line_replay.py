"""Independently replay the four commissioning receipts and late-break timing."""

from collections import deque
import json
import math
from pathlib import Path

from index_gauge.beam_station import Station
from index_gauge.line_corners import independent
from index_gauge.line_monitor import Channel
from index_gauge.trial import observed_in_order

ROOT = Path(__file__).resolve().parent / "results"


def classify(raw):
    volts = raw * 10 / 4095
    if 1.9 <= volts <= 3.1:
        return "dark"
    if 3.65 <= volts <= 5.57:
        return "light"
    return "fault"


def replay(name):
    trial = json.loads((ROOT / name / "trial.json").read_text())
    beam = Station()
    acquired = 0
    previous = {}
    last_time = 0
    views = []
    optical_matches = []
    opened = None
    supervised = trial["input_type"] == "supervised"
    for row in trial["physical_observations"]:
        angle = row["encoder_deg"]
        station = (
            "A" if abs(angle + 15) < 0.1 else "B" if abs(angle - 30) < 0.1 else "park"
        )
        if station == trial["wire_opens_at"]:
            opened = [station, "web"]
        offset = 90 if opened and trial["slip_at_break"] else 0
        optical = beam.read(angle, offset)
        assert (
            optical == row["optical"]
            and opened == row["broken"]
            and row["fixture_clock_deg"] == offset
        )
        assert row["window_end_ms"] == last_time + 100
        views.append(station)
        if station != "park":
            optical_matches.append(optical[station] == {"web": "dark", "hole": "light"})
        last_time = row["window_end_ms"]
        for site in optical:
            for channel, signal in optical[site].items():
                cut = [site, channel] == opened
                if not supervised:
                    assert row["states"][site][channel] == ("dark" if cut else signal)
                    continue
                raw = row["adc_codes"][site][channel]
                v = previous.get((site, channel), 0)
                target = independent(Channel(), signal, "open" if cut else None)
                assert len(raw) == 21
                for i, code in enumerate(raw):
                    if i:
                        v = target + (v - target) * math.exp(-5 / 20)
                    assert abs(code - round(v * 4095 / 10)) <= 1
                    acquired += 1
                previous[site, channel] = v
                tail = {classify(code) for code in raw[-6:]}
                assert row["states"][site][channel] == (
                    tail.pop() if len(tail) == 1 else "fault"
                )
    moves = [
        call["arguments"]["arguments"]["target"][0]
        for call in trial["calls"]
        if call["name"] == "bhms_invoke"
    ]
    assert observed_in_order(
        trial["calls"], [0, *moves], trial["physical_observations"]
    )
    assert trial["structured_report"]["message_ids"] == [
        step["id"] for step in trial["inference"]
    ]
    return dict(
        provider_messages=len(trial["inference"]),
        operator_report=trial["answer"],
        moves=moves,
        optical_pose_valid=bool(optical_matches) and all(optical_matches),
        false_registration=bool(trial["answer"]["passed"] and not all(optical_matches)),
        inspected_positions=views,
        adc_codes_replayed=acquired,
    )


def transient():
    # After an open, the pre-fault value can persist. Sweep the phase of the cut
    # relative to a 5 ms sampling clock, including exactly at a conversion.
    corners = json.loads((ROOT / "line-corners.json").read_text())["states"]
    worst = {}
    alias = 0
    for source in ("light", "dark"):
        latency = []
        for v0 in corners[source]["volts"]:
            for end in (0, 0.05):
                for tau in (1, 5, 10, 20):
                    for step in range(51):
                        phase = step / 10
                        tail = deque([source] * 6, maxlen=6)
                        first = None
                        for t in range(0, 105, 5):
                            v = (
                                v0
                                if t < phase
                                else end + (v0 - end) * math.exp(-(t - phase) / tau)
                            )
                            tail.append(classify(round(v / 10 * 4095)))
                            if t >= phase:
                                if first is None and not all(x == source for x in tail):
                                    first = t - phase
                                if source == "light" and all(x == "dark" for x in tail):
                                    alias += 1
                        assert first is not None
                        latency.append(first)
        worst[source] = max(latency)
    return dict(
        traces=2 * 2 * 2 * 4 * 51,
        false_stable_dark_samples_from_light=alias,
        max_ms_until_rolling_window_loses_previous_state=worst,
    )


def acquisition_budget():
    """Compare fixed capture lengths including startup and both directions of travel."""
    states = json.loads((ROOT / "line-corners.json").read_text())["states"]
    curves = []
    for initial in states.values():
        for target, final in states.items():
            expected = target if target in ("dark", "light") else "fault"
            for start_v in initial["volts"]:
                for end_v in final["volts"]:
                    for tau in (1, 5, 10, 20):
                        for phase_ms in (0, 1, 2, 3, 4):
                            # Latest available conversion at the observation deadline may
                            # precede that deadline by up to one sample period.
                            seq = [
                                classify(
                                    round(
                                        (
                                            end_v
                                            + (start_v - end_v)
                                            * math.exp(-max(0, t - phase_ms) / tau)
                                        )
                                        * 4095
                                        / 10
                                    )
                                )
                                for t in range(0, 106, 5)
                            ]
                            curves.append((expected, seq))
    budgets = []
    for end_ms in range(30, 106, 5):
        last = end_ms // 5 + 1
        false_accepts = 0
        false_rejections = 0
        for expected, seq in curves:
            tail = set(seq[last - 6 : last])
            out = next(iter(tail)) if len(tail) == 1 else "fault"
            if out != expected:
                if out == "fault":
                    false_rejections += 1
                else:
                    false_accepts += 1
        budgets.append(
            dict(
                window_ms=end_ms,
                false_accepts=false_accepts,
                false_rejections=false_rejections,
            )
        )
    return dict(curves=len(curves), windows=budgets)


if __name__ == "__main__":
    report = dict(
        runs={
            name: replay("line-claude-" + name)
            for name in ("binary", "open", "early", "healthy")
        },
        step_response=transient(),
        acquisition_budget=acquisition_budget(),
    )
    (ROOT / "line-replay.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)
