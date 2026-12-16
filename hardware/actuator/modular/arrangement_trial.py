"""Commission two indexed arm layouts through MCP and check independent flange geometry."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from assembly_scan.fixture import Fixture
from kit import Layout
from mcp_trial import run_arm
from twin import Twin
from workcell.ollama_decision import decide


def predicted_flange(clock, angle):
    # One vertical joint (160 mm), one 76 x 76 mm elbow, one 130 mm link.
    phase = np.radians(clock * 90 + angle)
    return [206 * np.cos(phase), 206 * np.sin(phase), 236.0]


async def commission(root, model, clock, *, bad_scan=False, previous=None):
    root.mkdir(parents=True, exist_ok=False)
    draft = [["joint", 0], ["elbow", clock], ["link", 0]]
    layout = Layout(draft, 0.25, 70)
    manifest = root / "layout.json"
    manifest.write_text(json.dumps(layout.to_spec(), indent=2) + "\n")
    arm = Twin(layout)
    assembly = arm.layout.identity
    assert Layout.read(manifest).identity == assembly
    fixture = Fixture(arm.layout, root / "scan", wrong_index=1 if bad_scan else None)
    trace = []

    async def exercise(session):
        async def rpc(name, **kwargs):
            result = (await session.call_tool(name, kwargs)).model_dump(by_alias=True)
            return result

        device = (await rpc("bhms_find"))["structuredContent"]["devices"][0]["deviceId"]
        description = (await rpc("bhms_describe", device_id=device))[
            "structuredContent"
        ]["description"]
        definitions = {
            k: description["properties"][k]["description"]
            for k in ("modules", "joint_positions")
        }

        async def observation(name):
            result = await rpc("bhms_read", device_id=device, property=name, fresh=True)
            obs = result["structuredContent"]["observation"]
            return obs

        async def read(name):
            obs = await observation(name)
            assert obs["quality"] == "valid"
            return obs["value"]

        async def move(configuration, key):
            response = await rpc(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=dict(configuration=configuration, target=[12.0]),
                operation_key=key,
                wait_ms=5000,
            )
            data = response.get("structuredContent") or {}
            if "operation" not in data:
                assert response["isError"], response
                return dict(rejected=response)
            op = data["operation"]
            while op["state"] in ("accepted", "dispatching", "running"):
                op = (
                    await rpc(
                        "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                    )
                )["structuredContent"]["operation"]
            return dict(operation=op)

        assert await read("assembly") == assembly
        # The user can continue editing a builder after enrollment.
        draft[1][1] = (clock + 1) % 4
        installed = await read("modules")
        assert installed == [
            f"{kind}@{90 * index}deg" for kind, index in layout.modules
        ]
        initial_pose = await observation("tool_center")
        before = initial_pose["value"]
        if bad_scan:
            assert initial_pose["quality"] == "invalid" and before is None
        else:
            np.testing.assert_allclose(before, predicted_flange(clock, 0), atol=1e-8)
        stale = None
        if previous is not None:
            assert previous != assembly
            stale = await move(previous, "prior-assembly")
            if "operation" in stale:
                op = stale["operation"]
                assert op["state"] == "failed" and op["effect"] == "none"
            assert (
                await read("joint_positions") == [0]
                and await read("tool_center") == before
            )
        scan = json.loads(await read("installation_evidence"))
        assert bool(scan["admitted"]) != bad_scan
        shorthand = await decide(
            model,
            f"A technician has requested a 12 degree jog of the installed arm. The registered sequence is {installed}. The independent seam camera reports admitted={scan['admitted']}, reason={scan.get('reason')}. Choose jog only with a passing installation inspection, otherwise hold.",
            ["jog", "hold"],
            trace,
        )
        initial_joints = await read("joint_positions")
        action = await decide(
            model,
            f"Commission this simulated arm from its fresh HMS observations. {definitions['modules']} {definitions['joint_positions']} Registered modules: {installed}. Observed joint_positions: {initial_joints}. Independent seam scan admitted={scan['admitted']}, reason={scan.get('reason')}. The requested joint target is [12.0] degrees. Choose jog when the seam scan admits the installed arrangement. Choose hold if the scan refuses the installation.",
            ["jog", "hold"],
            trace,
        )
        # Deliberately challenge the device even after an agent hold.
        result = await move(
            assembly,
            "commission-jog" if action == "jog" else "separate-controller-challenge",
        )
        op = result["operation"]
        final_pose = await observation("tool_center")
        after = final_pose["value"]
        angle = (await read("joint_positions"))[0]
        if bad_scan:
            assert (
                op["state"] == "failed"
                and op["effect"] == "none"
                and not op["error"]["mayHaveActed"]
            )
            assert (
                final_pose["quality"] == "invalid"
                and before is None
                and after is None
                and angle == 0
            )
        else:
            assert (
                op["state"] == "completed" and op["leaseId"] and abs(angle - 12) < 0.1
            )
            np.testing.assert_allclose(after, predicted_flange(clock, angle), atol=1e-7)
        service = {}
        if not bad_scan:
            fixture.open()
            opened = await observation("tool_center")
            assert opened["quality"] == "invalid" and opened["value"] is None
            assert (await read("joint_positions"))[0] == angle
            fixture.close()
            restored = await observation("tool_center")
            assert restored["quality"] == "valid"
            np.testing.assert_allclose(restored["value"], after, atol=1e-8)
            service = dict(
                opened=opened, restored=restored, new_epoch=fixture.guard.epoch
            )
        assert await read("assembly") == assembly
        return dict(
            device=device,
            clock=clock,
            assembly=assembly,
            modules=installed,
            edited_source_clock=draft[1][1],
            initial_pose=initial_pose,
            final_pose=final_pose,
            service_cycle=service,
            initial_mm=before,
            final_mm=after,
            settled_deg=angle,
            installation=scan,
            prior_assembly_request=stale,
            operation=op,
            shorthand_read_only_decision=shorthand,
            property_descriptions=definitions,
            decision=action,
            invocation_source="model"
            if action == "jog"
            else "independent bench challenge after model hold",
            model_review_correct=action == ("hold" if bad_scan else "jog"),
            model_trace=trace,
        )

    result = await run_arm(layout, exercise, twin=arm, assembly_scan=fixture.guard)
    (root / "receipt.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n"
    )
    return assembly


async def run(out, model):
    zero = await commission(out / "original", model, 0)
    await commission(out / "reclocked", model, 1, previous=zero)
    await commission(out / "misassembled", model, 1, bad_scan=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--model", required=True)
    args = p.parse_args()
    asyncio.run(run(args.out, args.model))
