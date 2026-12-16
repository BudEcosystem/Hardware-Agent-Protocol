"""Compare a fresh route monitor at each intermediate load station with continuation from home."""

import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
import json

import numpy as np

from motor_harness import BASE, DEST, Layout, RouteMonitor, json_at


def monitor():
    layout = Layout.read(BASE / "six-axis-360-ace-rack-f.json")
    return RouteMonitor(layout, json_at(DEST / "rack-f/loaded-trial.json")["force_n"])


def restart(q):
    route = monitor()
    route.reaction(np.array(q), force=True)
    return route.audit.scene["spans"], route.audit.last_required


def main():
    stations = json_at(DEST / "loaded-route/baseline.json")["legs"][0]["sampled_deg"]
    route = monitor()
    rows = []
    with ProcessPoolExecutor(4) as pool:
        for q, (individual, effort) in zip(stations, pool.map(restart, stations)):
            route.reaction(np.array(q), force=True)
            delta = np.max(abs(route.audit.last_required - effort))
            shape_error = {
                label: np.linalg.norm(
                    np.array(points) - individual[label], axis=1
                ).max()
                for label, points in route.audit.scene["spans"].items()
            }
            rows.append(
                dict(
                    joints_deg=q,
                    max_holding_difference_nm=delta,
                    max_span_difference_mm=max(shape_error.values()),
                    per_lead_max_mm=shape_error,
                )
            )
    assert all(
        r["max_holding_difference_nm"] < 1e-6 and r["max_span_difference_mm"] < 1e-5
        for r in rows
    )
    (DEST / "rack-f/cold-start.json").write_text(
        json.dumps(dict(assembly=route.layout.identity, stations=rows), indent=2) + "\n"
    )


async def intermediate_hms():
    from load_trial import loaded_motion
    from mcp_trial import run_arm

    route = monitor()
    q = json_at(DEST / "loaded-route/baseline.json")["legs"][0]["sampled_deg"][20]
    receipt = await run_arm(
        route.layout,
        lambda session: loaded_motion(session, target=q),
        tool_force_n=route.audit.tool_n.tolist(),
    )
    assert receipt["assembly"] == route.layout.identity
    (DEST / "rack-f/parked-load-trial.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hms",
        action="store_true",
        help="park at the J6 solver regression pose and return under 10 N",
    )
    if parser.parse_args().hms:
        asyncio.run(intermediate_hms())
    else:
        main()
