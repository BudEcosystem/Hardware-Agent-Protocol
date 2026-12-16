"""Allocate the 25 physical twisted pairs to the released, numbered HD44 panel."""

import csv
from pathlib import Path


HERE = Path(__file__).resolve().parent
PANEL = HERE.parents[1] / "electronics/hub-interface/pin-map.csv"


def wire_schedule():
    with PANEL.open(newline="") as source:
        panel = {
            row["Net"]: int(row["J1 manufacturer pin"])
            for row in csv.DictReader(source)
        }
    axes = [f"AX{n:02}" for n in range(1, 9)]
    pairs = [(a + "_RS485_P", a + "_RS485_N") for a in axes]
    pairs.extend((a + "_VM_SW", a + "_RTN") for a in axes)
    # One steady housekeeping feed per pod; six cores remain unconnected.
    # Only pair 23 carries feeds for two different islands. They have separate contacts and insulation.
    pairs.extend((a + "_LOG12", "") for a in axes[:6])
    pairs.extend(
        [
            ("AX07_LOG12", "AX08_LOG12"),
            ("DATUM_SEND", "DATUM_RETURN"),
            ("CEILING_SEND", "CEILING_RETURN"),
        ]
    )
    majors = ["white", "red", "black", "yellow", "purple"]
    minors = ["blue", "orange", "green", "brown", "gray"]
    conductors = []
    for i, pair in enumerate(pairs):
        major, minor = majors[i // 5], minors[i % 5]
        for net, color in zip(pair, (f"{major}/{minor}", f"{minor}/{major}")):
            conductors.append(
                (i + 1, color, panel[net] if net else "", net or "isolated spare")
            )
    used = [pin for _, _, pin, _ in conductors if pin]
    if sorted(used) != list(range(1, 45)) or len(conductors) != 50:
        raise ValueError(
            "All 44 panel circuits and all 50 physical conductors must be accounted for."
        )
    return conductors


if __name__ == "__main__":
    with (HERE / "review/pin-to-pair.csv").open("w", newline="") as handle:
        rows = csv.writer(handle)
        rows.writerow(
            (
                "Cable pair",
                "Conductor body/stripe",
                "NorComp socket cup",
                "Stand destination",
            )
        )
        rows.writerows(wire_schedule())
