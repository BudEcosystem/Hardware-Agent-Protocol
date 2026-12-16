"""Enumerate electrical limits and cross-check nominal DC results by nodal analysis."""

from itertools import product
import json
from pathlib import Path

import numpy as np
from index_gauge.line_monitor import ADC_FS, ADC_MAX, Channel, decode

HERE = Path(__file__).resolve().parent


def independent(c, optical, fault):
    # Field node, cabinet line and analogue input measured against field 0 V.
    g = np.zeros((3, 3))
    current = np.zeros(3)

    def between(a, b, resistance):
        y = 1 / resistance
        g[a, a] += y
        g[b, b] += y
        g[a, b] -= y
        g[b, a] -= y

    def source(node, voltage, resistance):
        g[node, node] += 1 / resistance
        current[node] += voltage / resistance

    source(0, c.supply, c.bias)
    if optical == "light":
        source(0, c.supply - c.output_drop, c.series)
    else:
        current[0] += c.off_amps
    if fault != "open":
        between(0, 1, max(c.cable_ohms, 1e-5))
    if fault in ("short_0V", "short_24V"):
        source(0, c.supply if fault == "short_24V" else 0, 1e-5)
    source(1, 0, c.shunt)
    between(1, 2, c.top)
    source(2, 0, c.bottom)
    source(2, 0, c.input_ohms)
    return np.linalg.solve(g, current)[2]


def sweep():
    states = [
        ("dark", None),
        ("light", None),
        ("light", "open"),
        ("light", "short_24V"),
        ("dark", "short_0V"),
    ]
    ranges = {}
    failures = 0
    for optical, fault in states:
        smallest, largest = ADC_MAX, 0
        errors = []
        for resistors in product((0.98, 1.02), repeat=5):
            values = [
                nominal * ratio
                for nominal, ratio in zip((4700, 1500, 3300, 9980, 3935), resistors)
            ]
            for supply, cable, impedance, drop, leakage, meter in product(
                (21.6, 26.4),
                (0, 50),
                (130000, float("inf")),
                (0, 1),
                (0, 0.0001),
                (-0.05, 0.05),
            ):
                ch = Channel(supply, *values, impedance, cable, drop, leakage, meter)
                code = ch.sample(optical, fault)
                smallest, largest = min(smallest, code), max(largest, code)
                failures += decode(code) != ("fault" if fault else optical)
                if meter > 0:
                    errors.append(
                        abs(
                            independent(ch, optical, fault) - ch.voltage(optical, fault)
                        )
                    )
        ranges[fault or optical] = dict(
            min_code=smallest,
            max_code=largest,
            volts=[round(i * ADC_FS / ADC_MAX, 4) for i in (smallest, largest)],
            max_nodal_difference_v=max(errors),
        )
    return dict(corners_per_state=2048, states=ranges, classification_failures=failures)


if __name__ == "__main__":
    report = sweep()
    (HERE / "results/line-corners.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)
