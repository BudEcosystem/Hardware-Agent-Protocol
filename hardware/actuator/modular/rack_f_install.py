"""Build the registered rack F installation from the independently selectable cuts and frame definition."""

import json

from rack_frame import members, OUT


def build():
    config = json.loads((OUT.parent / "rack-e/installation.json").read_text())
    selection = json.loads((OUT.parent / "loaded-route/selection.json").read_text())
    config["revision"] = "motor-rack-F"
    config["sleeves"]["long_leads"] = []
    clocks = {}
    leads = set()
    for row in selection["selected"]:
        i = int(row["axis"]) - 1
        k = ("motor", "feedback").index(row["branch"])
        clock = int(row["clock_quarters"])
        assert clocks.setdefault(i, clock) == clock and (i, k) not in leads
        leads.add((i, k))
        config["clocks"][i] = clock
        config["anchors_mm"][i][k] = [float(row[d + "_mm"]) for d in "xyz"]
        config["lengths_mm"][i][k] = float(row["cut_mm"])
        if int(row["sleeve_mm"]) == 240:
            config["sleeves"]["long_leads"].append(f"J{i + 1}-" + row["branch"])
        else:
            assert int(row["sleeve_mm"]) == 120
    assert len(leads) == 12
    config["stationary_boxes_mm"] = [
        (p.label, p.low, p.high) for p in members(config["anchors_mm"])
    ]
    return config


if __name__ == "__main__":
    (OUT / "installation.json").write_text(json.dumps(build(), indent=2) + "\n")
