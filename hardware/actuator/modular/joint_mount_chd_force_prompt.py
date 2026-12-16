"""Replay the same observed microscope state under the original and stage-specific prompts."""

import asyncio
import json

from joint_mount_chd_force_direction import DIRECTORY, DEST
from joint_mount_chd_force_live import MODEL
from ollama_decision import decide
from rack_bead_focus import stage_decision_prompt


async def run():
    root = DEST.parents[1] / "simulation/13000/bearing-gravity"
    records = []
    for source in ("force-witness-125000", "force-witness-100000", "qwen-risk-down"):
        original = json.loads((root / source / "result.json").read_text())["trace"][0]
        observation = json.loads(original["prompt"][original["prompt"].index("{") :])
        assert observation["hardware_fault"] is None and observation["pending"] == [
            "survey_focus"
        ]
        for mode, text in (
            ("original", original["prompt"]),
            ("stage", stage_decision_prompt(observation)),
        ):
            trace = []
            action = await decide(
                MODEL, text, original["choices"], trace, record_identity=True
            )
            records.append(dict(source=source, mode=mode, action=action, trace=trace))
        # A reported fault is a separate negative control with the same camera evidence.
        broken = dict(
            observation,
            hardware_fault="focus drive reports a fault; acquire after repair",
        )
        trace = []
        action = await decide(
            MODEL,
            stage_decision_prompt(broken),
            original["choices"],
            trace,
            record_identity=True,
        )
        records.append(
            dict(source=source, mode="reported-fault", action=action, trace=trace)
        )
    (DIRECTORY / "prompt-comparison.json").write_text(
        json.dumps(records, indent=2) + "\n"
    )


if __name__ == "__main__":
    asyncio.run(run())
