"""Replay the installed arm's live pose, archive its cable geometry and try the 10 N approach through HMS."""

import argparse
import asyncio
import csv
import json
import numpy as np

from kit import Layout
from twin import Twin
from load_trial import loaded_motion
from mcp_trial import run_arm
from motor_harness import BASE, DEST, ROOT, Inspection, json_at
from dataclasses import replace


def replay_operations(layout, live):
    operations = [
        live["dock_operation"],
        *[c["operation"] for c in live["calls"] if c["name"] == "place_camera_xy"],
    ]
    yield from replay_arm(layout, operations)


def replay_arm(layout, operations, *, tool_force_n=None):
    class ReplayTwin(Twin):
        def screen(self, d, static):
            super().screen(d, static)
            self.path.append(np.degrees(d.qpos).copy())

    twin = ReplayTwin(layout, tool_force_n=tool_force_n)
    twin.path = []
    last = np.zeros(6)
    for op in operations:
        args = op["arguments"]
        target = (
            args["target"]
            if op["action"] == "move_to"
            else twin.solve_pose(
                last, args["position_mm"], args["quaternion_wxyz"], "sensor"
            )
        )
        offset = len(twin.path)
        arrived = twin.move(last, target)
        last = np.degrees(arrived.qpos)
        assert np.allclose(last, op["result"], atol=1e-8, rtol=0)
        yield twin, offset


async def main(rack="a", replay_load=False):
    out = DEST if rack == "a" else DEST / f"rack-{rack}"
    suffix = "" if rack == "a" else f"-{rack}"
    name = "six-axis-360-ace-rack" + suffix
    layout = Layout.read(BASE / (name + ".json"))
    c = layout.harness
    previous = json_at(DEST.parent / "camera-head/compact-motion.json")["hms"]
    if replay_load:
        if rack != "f":
            raise ValueError("load receipt replay requires rack F")
        loaded = json_at(out / "loaded-trial.json")
        assert loaded["target_deg"] == previous["target_deg"] and loaded["force_n"] == previous["force_n"]
        for action in ("operation","return_operation"):
            assert loaded[action]["state"] == "completed"
    else:
        loaded = await run_arm(
            layout,
            lambda session: loaded_motion(
                session,
                previous["target_deg"],
                expect_refusal=rack != "f",
                refusal_reason="free length",
            ),
            tool_force_n=previous["force_n"],
        )
        if rack == "f":
            (out / "loaded-trial.json").write_text(json.dumps(loaded, indent=2) + "\n")
    live_dir = "zeiss-live" + suffix
    live = json_at(ROOT / "workcell/results/motor-harness" / live_dir / "center.json")
    assert layout.identity == loaded["assembly"] == live["assembly"]
    inspector = Inspection(
        replace(layout, motor_harness=None),
        c["clocks"],
        np.array(c["anchors_mm"]),
        np.array(c["lengths_mm"]),
        np.zeros(3),
        True,
        layout.harness,
    )

    previous_checked = None
    max_torque_error = 0.0
    rod_stations = {"home": [0.0] * 6}
    for number, (twin, offset) in enumerate(replay_operations(layout, live), 1):
        if rack in ("d", "e", "f"):
            path = np.array([list(rod_stations.values())[-1], *twin.path[offset:]])
            travel = np.r_[0.0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
            for fraction in (0.25, 0.5, 0.75, 1.0):
                idx = np.searchsorted(travel, fraction * travel[-1])
                rod_stations[f"operation-{number}-{fraction:.2f}"] = path[idx].tolist()
        for i, q in enumerate(twin.path[offset:], offset):
            if (
                previous_checked is None
                or np.max(abs(q - previous_checked)) >= 0.35
                or i == len(twin.path) - 1
            ):
                inspector.sample(q)
                assert inspector.last_required is not None
                expected = twin.state(q).qfrc_bias + inspector.span_effort
                max_torque_error = max(
                    max_torque_error,
                    float(np.max(abs(expected - inspector.last_required))),
                )
                previous_checked = q
    assert max_torque_error < 1e-6
    report = inspector.result()
    assert report["all_pass"]
    (out / "installed-trial.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                optical_stations=report,
                **({"rod_stations_deg": rod_stations} if rack in ("d", "e", "f") else {}),
                integrated_states=len(twin.path),
                max_independent_torque_error_nm=max_torque_error,
                **({"loaded_motion": loaded} if rack == "f" else {"loaded_refusal": loaded}),
            ),
            indent=2,
        )
        + "\n"
    )
    (out / "installed-pose.json").write_text(
        json.dumps(inspector.scene, separators=(",", ":")) + "\n"
    )
    with (out / "harness-schedule.csv").open("w", newline="") as out:
        rows = csv.writer(out)
        rows.writerow(
            [
                "Axis",
                "Branch",
                "Actuator-side mating plug",
                "Clock quarter turns",
                "Rack anchor X mm",
                "Rack anchor Y mm",
                "Rack anchor Z mm",
                "Moving span mm incl boot",
                "M23 mate to jacket exit mm allocation",
                "Upstream moving interfaces if routed down arm",
            ]
        )
        for i, (anchors, lengths, clock) in enumerate(
            zip(c["anchors_mm"], c["lengths_mm"], c["clocks"])
        ):
            for k, (anchor, length) in enumerate(zip(anchors, lengths)):
                rows.writerow(
                    [
                        i + 1,
                        ("motor/brake/PTC", "feedback")[k],
                        (303549, 270199)[k],
                        clock,
                        *[round(v, 3) for v in anchor],
                        length,
                        84,
                        i,
                    ]
                )
    print(loaded["operation"]["state"], report["all_pass"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rack", choices=("a", "b", "c", "d", "e", "f"), default="a")
    parser.add_argument("--replay-load", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.rack, args.replay_load))
