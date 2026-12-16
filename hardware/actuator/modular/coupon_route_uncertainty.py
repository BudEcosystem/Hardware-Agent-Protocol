"""Propagate measured-parameter bounds independently across all twelve simulated leads."""

from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import product
import json

import numpy as np

from coupon_fit import OUT
from coupon_route_trial import LAYOUT, EXTENDED
from motor_harness import BASE, DEST, Layout, json_at
from rack_stock_window import evaluate


def main():
    materials = Layout.read(BASE / LAYOUT).harness["sleeves"]["by_lead"]
    fits = json_at(OUT / "synthetic-fits.json")
    settings = []
    for cut in (-2, 0, 2):
        for a, b in [*product((0, 1), repeat=2), (None, None)]:
            ei, modulus = {}, {}
            for label, material in materials.items():
                f = fits[material["specimen"]]
                ei[label] = f["ei_nmm2"] if a is None else f["outer_ei_nmm2"][a]
                modulus[label] = (
                    f["modulus_mpa"] if b is None else f["outer_modulus_mpa"][b]
                )
            settings.append((cut, ei, modulus))
    force = json_at(OUT / "loaded-trial.json")["force_n"]
    stations = [
        (
            s["station"],
            EXTENDED if s["station"] == "camera-index" else LAYOUT,
            s["joints_deg"],
            force if s["station"] in ("home", "load") else None,
        )
        for s in json_at(OUT / "installed-transfer.json")["stations"]
    ]
    # Include the experimentally relevant crossing where a previous frame variant interfered.
    crossing = json_at(DEST / "rack-f/frame-initial.json")[
        "offset_hangers_centered_socket"
    ]["frame-load.json"]["lead_to_frame"]["joints_deg"]
    stations.append(("socket-crossing", LAYOUT, crossing, force))
    with ProcessPoolExecutor(6) as pool:
        rows = list(pool.map(partial(evaluate, settings=settings), stations))
    for row in rows:
        for i, s in enumerate(row["settings"]):
            s["setting"] = i
        w = row["gap_witness"]
        w["materials"] = [
            [ei[label], mod[label]]
            for label, (ei, mod) in zip(w["leads"], w["materials"])
        ]
    summary = dict(
        passes=all(s["passes"] for s in rows),
        min_bend_mm=min(r["min_radius_mm"] for s in rows for r in s["settings"]),
        min_independent_gap_mm=min(s["min_independent_gap_mm"] for s in rows),
        min_frame_mm=min(r["min_frame_mm"] for s in rows for r in s["settings"]),
        max_holding_nm=max(np.abs(s["joint_holding_limits_nm"]).max() for s in rows),
    )
    (OUT / "route-uncertainty.json").write_text(
        json.dumps(dict(summary=summary, settings=settings, stations=rows), indent=2)
        + "\n"
    )
    print(summary)


if __name__ == "__main__":
    main()
