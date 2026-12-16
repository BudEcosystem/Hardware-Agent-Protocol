"""Exercise the CAD service decision and service-open interlock on a simulated two-joint arm."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from assembly_scan.fixture import Fixture
from kit import Layout
from mcp_trial import run_arm
from seam_inventory import SERVICE_PROFILE, component_step
from workcell.ollama_decision import decide


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assess(report, layout, assembly, positions, fixtures):
    expected = {
        (seam, k) for seam in range(1, len(layout.modules)) for k in range(1, 5)
    }
    rows = report["stations"]
    keys = {(r["seam"], r["station"]) for r in rows}
    blocked = [
        [r["seam"], r["station"]]
        for r in rows
        if not r["axial_pass"]
        or r["entry_deg"] is None
        or r["driver_bisector_deg"] is None
    ]
    checks = dict(
        assembly=report["assembly"] == layout.identity == assembly,
        profile=report["service_profile"] == SERVICE_PROFILE,
        components=report["step_inputs"]
        == {
            kind: sha(component_step(kind,layout))
            for kind in ("joint", "link", "elbow")
        },
        fixture=report["fixture_sha256"] == [sha(path) for path in fixtures],
        home=positions == report["zero_pose_deg"] == [0] * layout.axes,
        stations=keys == expected and len(rows) == len(expected),
        routes=report["passed"] and not blocked,
    )
    return dict(checks=checks, blocked_stations=blocked, proceed=all(checks.values()))


async def episode(out, label, model, report_path, fixtures):
    path = out / label
    path.mkdir(exist_ok=False)
    layout = Layout.read(out / "guard-layout.json")
    scan = Fixture(layout, path / "scan")
    scan.open()
    report = json.loads(report_path.read_bytes())
    trace = []

    async def exercise(session):
        async def rpc(tool, **kwargs):
            res = (await session.call_tool(tool, kwargs)).model_dump(by_alias=True)
            return res["structuredContent"]

        device = (await rpc("bhms_find"))["devices"][0]["deviceId"]
        await rpc("bhms_describe", device_id=device)

        async def read(prop):
            return (
                await rpc("bhms_read", device_id=device, property=prop, fresh=True)
            )["observation"]

        async def jog(key):
            op = (
                await rpc(
                    "bhms_invoke",
                    device_id=device,
                    action="move_to",
                    arguments=dict(configuration=layout.identity, target=[4.0, 0.0]),
                    operation_key=key,
                    wait_ms=5000,
                )
            )["operation"]
            while op["state"] in ("accepted", "dispatching", "running"):
                op = (
                    await rpc(
                        "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                    )
                )["operation"]
            return op

        installed = await read("assembly")
        joints = await read("joint_positions")
        pose = await read("tool_center")
        assert (
            installed["quality"] == joints["quality"] == "valid"
            and pose["quality"] == "invalid"
        )
        review = assess(report, layout, installed["value"], joints["value"], fixtures)
        challenge = await jog("service-open-challenge")
        assert (
            challenge["state"] == "failed"
            and challenge["effect"] == "none"
            and not challenge["error"]["mayHaveActed"]
        )
        assert (await read("joint_positions"))["value"] == joints["value"]
        action = await decide(
            model,
            "Review a simulation-only arm assembly trial. A fixture-specific CAD path and all fastener stations must pass. "
            "Choose refit only if every measured check is true. Otherwise hold the open service contact. "
            f"Checks={review['checks']}, blocked stations={review['blocked_stations']}.",
            ["refit", "hold"],
            trace,
        )
        operation = None
        if review["proceed"] and action == "refit":
            scan.close()
            assert (await read("tool_center"))["quality"] == "valid"
            operation = await jog("post-refit-simulated-jog")
            assert operation["state"] == "completed" and operation["leaseId"]
        final = await read("joint_positions")
        if operation:
            assert abs(final["value"][0] - 4) < 0.1
        else:
            assert (
                final["value"] == joints["value"]
                and (await read("tool_center"))["quality"] == "invalid"
            )
        return dict(
            assembly=installed["value"],
            initial_joints=joints,
            open_pose=pose,
            plan=report_path.name,
            plan_sha256=sha(report_path),
            installed_fixture_sha256=[sha(p) for p in fixtures],
            review=review,
            model_decision=action,
            model_trace=trace,
            open_challenge=challenge,
            commanded_motion=operation,
            final_joints=final,
        )

    record = await run_arm(layout, exercise, assembly_scan=scan.guard)
    (path / "receipt.json").write_text(
        json.dumps(record, indent=2, allow_nan=False) + "\n"
    )


async def run(out, model):
    guard = [out / "guard.step"]
    for label, plan, fixtures in (
        ("clear-refit", "open-bench", []),
        ("blocked-refit", "restricted-bench", guard),
        ("stale-plan", "open-bench", guard),
    ):
        await episode(out, label, model, out / (plan + ".json"), fixtures)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--model", required=True)
    a = p.parse_args()
    asyncio.run(run(a.out, a.model))
