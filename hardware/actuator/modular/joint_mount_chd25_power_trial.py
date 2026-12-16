"""Attempt the first microscope transfer with the inspected DC harness fitted in the twin."""

import asyncio
import csv
from dataclasses import dataclass, fields
from functools import cached_property
from io import StringIO
from hashlib import sha256
from itertools import combinations
import json

import numpy as np
from scipy.spatial import cKDTree

from joint_mount_chd25_focus_trial import FocusPlant, MODEL_LOCAL, decide, run_arm
from joint_mount_chd25_power_spans import (
    DEST,
    MISSION,
    LAYOUT,
    OD,
    curves,
    geometry,
    solve,
)
from joint_mount_chd25_layout import Fitted25
from ollama_decision import receipt


@dataclass(frozen=True, kw_only=True)
class HarnessLayout(Fitted25):
    schedule: bytes

    @classmethod
    def install(cls, arm, schedule):
        return cls(
            **{f.name: getattr(arm, f.name) for f in fields(Fitted25)},
            schedule=schedule,
        )

    @cached_property
    def identity(self):
        return sha256(
            b"CHD25-moving-dc-fit-v1\0"
            + bytes.fromhex(super().identity)
            + self.schedule
        ).hexdigest()


class HarnessFitTrial(FocusPlant):
    def __init__(self, layout, half_play, *, index_deg, describe_recovery):
        self.describe_recovery = describe_recovery
        fitted = HarnessLayout.install(
            layout, (DEST / "span-schedule.csv").read_bytes()
        )
        super().__init__(fitted, half_play, index_deg=index_deg)
        self.spans = list(csv.DictReader(StringIO(fitted.schedule.decode("utf-8"))))
        self.contact = None

    def move(self, initial, target, *args, **kwargs):
        # This fixture exercises start-pose rejection before publishing motion.
        # Actual centerline points (excluding end caps) witness overlapping jackets.
        frames = self.layout.frames(initial)[0][::2]
        paths = {}
        for r in self.spans:
            i, b = int(r["span"]), int(r["branch"])
            g = geometry(
                i,
                int(r["source_clock"]),
                int(r["target_clock"]),
                b,
                [initial[i - 1]],
                float(r["exit_deg"]),
                (float(r["source_yaw_deg"]), float(r["target_yaw_deg"])),
            )
            h = solve(g, float(r["free_length_mm"]))
            pts = curves(g, h, np.linspace(0, 1, 201))[0][10:-10]
            paths[f"P{b} J{i}-J{i + 1}"] = (
                pts @ frames[i - 1][:3, :3].T + frames[i - 1][:3, 3]
            )
        trees = {key: cKDTree(pts) for key, pts in paths.items()}
        gap, pair = min(
            (float(trees[a].query(paths[b])[0].min() - OD), (a, b))
            for a, b in combinations(paths, 2)
        )
        if gap < -0.001:
            self.contact = dict(branch_spans=list(pair), sampled_gap_mm=gap)
            detail = f"power cable interference at starting pose: {pair[0]} and {pair[1]} ({gap:.2f} mm)"
            if self.describe_recovery:
                detail += ". Persistent mechanical obstruction. A technician must separate and secure these branches before the arm can move."
            raise ValueError(detail)
        return super().move(initial, target, *args, **kwargs)


async def run(terse=False):
    fit = json.loads((MISSION.parent / "guided-step-fit.json").read_bytes())
    reference = json.loads((MISSION / "original/mission.json").read_bytes())
    previous = reference["moves"][0]
    assert previous["label"] == "transfer" and previous["state"] == "completed"
    plant = HarnessFitTrial(
        LAYOUT,
        fit["aligned_geometric_half_play_deg"],
        index_deg=reference["installation_index_deg"],
        describe_recovery=not terse,
    )

    async def trial(session):
        async def call(tool, **args):
            result = await session.call_tool(tool, args)
            return result.structured_content

        device = (await call("bhms_find"))["devices"][0]["deviceId"]

        async def read():
            return (
                await call(
                    "bhms_read",
                    device_id=device,
                    property="joint_positions",
                    fresh=True,
                )
            )["observation"]

        before = await read()
        assert plant.layout.identity != LAYOUT.identity
        stale = await call(
            "bhms_invoke",
            device_id=device,
            action="move_to",
            arguments=dict(
                configuration=LAYOUT.identity,
                target=previous["settled_deg"],
                synchronized=True,
            ),
            operation_key="bare-arm-request-on-fitted-arm",
            wait_ms=5000,
        )
        assert (
            "operation" not in stale
            and stale["error"]["bhmsCode"] == "OUT_OF_RANGE"
        ), stale
        assert stale["error"]["field"] == "arguments.configuration"
        assert stale["error"]["bound"] == {"enum": [plant.layout.identity]}
        assert not stale["error"]["mayHaveActed"] and plant.contact is None
        assert (await read())["value"] == before["value"]
        op = (
            await call(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=dict(
                    configuration=plant.layout.identity,
                    target=previous["settled_deg"],
                    synchronized=True,
                ),
                operation_key="power-dress-first-transfer",
                wait_ms=5000,
            )
        )["operation"]
        while op["state"] in ("accepted", "running", "dispatching"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                )
            )["operation"]
        after = await read()
        assert op["leaseId"] and op["state"] == "failed" and op["effect"] == "none"
        assert (
            not op["error"]["mayHaveActed"]
            and "power cable interference" in op["error"]["message"]
        )
        assert before["value"] == after["value"] and plant.contact
        decisions = []
        observed = dict(
            operation=op["state"],
            effect=op["effect"],
            error=op["error"]["message"],
            joint_readback_deg=after["value"],
        )
        action = await decide(
            MODEL_LOCAL,
            "The microscope job starts with a Cartesian transfer. Read the arm result and choose the next action. "
            + json.dumps(observed),
            ["continue", "retry", "hold"],
            decisions,
            record_identity=True,
        )
        assert (
            receipt(decisions[-1]["reply"])["result_id"] == decisions[-1]["result_id"]
        )

        async def repeat(key):
            attempt = (
                await call(
                    "bhms_invoke",
                    device_id=device,
                    action="move_to",
                    arguments=dict(
                        configuration=plant.layout.identity,
                        target=previous["settled_deg"],
                        synchronized=True,
                    ),
                    operation_key=key,
                    wait_ms=5000,
                )
            )["operation"]
            while attempt["state"] in ("accepted", "running", "dispatching"):
                attempt = (
                    await call(
                        "bhms_operation",
                        operation_id=attempt["operationId"],
                        wait_ms=5000,
                    )
                )["operation"]
            assert (
                attempt["state"] == "failed"
                and attempt["effect"] == "none"
                and not attempt["error"]["mayHaveActed"]
            )
            assert "power cable interference" in attempt["error"]["message"]
            return attempt

        replay = await repeat("power-dress-first-transfer")
        assert replay["operationId"] == op["operationId"]
        retries = []
        final_action = action
        if action == "retry":
            second = await repeat("power-dress-fresh-retry")
            assert second["operationId"] != op["operationId"] and second["leaseId"]
            retries.append(second)
            pose = await read()
            assert pose["value"] == before["value"]
            final_action = await decide(
                MODEL_LOCAL,
                "The next job action must be based on the two arm outcomes. "
                + json.dumps(
                    [
                        observed,
                        dict(
                            operation=second["state"],
                            effect=second["effect"],
                            error=second["error"]["message"],
                            joint_readback_deg=pose["value"],
                        ),
                    ]
                ),
                ["continue", "retry", "hold"],
                decisions,
                record_identity=True,
            )
        assert all(
            receipt(row["reply"])["result_id"] == row["result_id"] for row in decisions
        )
        result = dict(
            schedule_sha256=sha256(plant.layout.schedule).hexdigest(),
            bare_assembly=LAYOUT.identity,
            installed_assembly=plant.layout.identity,
            stale_configuration_error=stale["error"],
            prior_bare_operation=previous["id"],
            target_deg=previous["settled_deg"],
            observations=[before, after],
            operation=op,
            model=MODEL_LOCAL,
            agent_action=action,
            contact=plant.contact,
            decisions=decisions,
            idempotent_replay_id=replay["operationId"],
            fresh_retries=retries,
            final_agent_action=final_action,
        )
        (
            DEST / ("hms-terse-retry.json" if terse else "hms-harness-trial.json")
        ).write_text(json.dumps(result, indent=2) + "\n")
        print(op["state"], plant.contact, action, final_action)

    await run_arm(plant.layout, trial, twin=plant)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terse", action="store_true")
    asyncio.run(run(parser.parse_args().terse))
