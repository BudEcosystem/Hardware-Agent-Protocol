"""Replay both outcomes using the identical frame sequence and genuine recorded finish reply."""

import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from joint_mount_chd_force_live import MODEL
from joint_mount_chd_inference_interval import ROOT
from joint_mount_chd_layout import digest
from joint_mount_chd_visual import ImageInspection
from ollama_decision import receipt
from rack_bead_focus import Inconclusive

SOURCE = ROOT / "vision-readback-control"
OUT = ROOT.parents[2] / "bearing-loads/force-direction/inference-interval"


async def replay(delta):
    episode = json.loads((SOURCE / "result.json").read_text())
    calls, replies = iter(episode["calls"]), iter(episode["trace"])
    finish = None
    used = []
    moves = []

    class ReplayOperator:
        fault = None

        async def call(self, name, **kwargs):
            row = next(calls)
            assert row["name"] == name and row["args"] == kwargs
            answer = deepcopy(row["result"])
            if finish:
                assert name == "read_dials" and "after" not in finish
                finish["before"] = dict(answer)
                answer["stage_x"] += delta
                finish["after"] = dict(answer)
            return answer

        async def move(self, phase, q):
            assert (
                phase == "park"
                and not moves
                and list(q) == episode["arm_moves"][0]["target"]
            )
            moves.append(phase)

    def next_reply():
        row = next(replies)
        assert row["result_id"] == receipt(row["reply"])["result_id"] and row[
            "resolved_models"
        ] == [MODEL]
        used.append(row["result_id"])
        return row

    async def localize(preview, model):
        row = next_reply()
        assert (
            model == MODEL
            and hashlib.sha256(preview).hexdigest() == row["preview_sha256"]
        )
        # Reuse only the coarse reading from the provider. The normal inspection
        # recomputes its native-pixel fit and subsequent correction commands.
        return dict(
            visual_measurement=row["coarse_measurement"], result_id=row["result_id"]
        )

    async def decision(model, prompt, choices, trace):
        nonlocal finish
        row = next_reply()
        original = row["prompt"]
        assert model == MODEL and choices == row["choices"]
        assert json.loads(prompt[prompt.index("{") :]) == json.loads(
            original[original.index("{") :]
        )
        action = json.loads(row["reply"]["message"]["content"])["action"]
        assert action == row["action"] and action in choices
        if action == "finish":
            finish = dict(result_id=row["result_id"], action=action)
        return action

    with TemporaryDirectory() as temp:
        folder = Path(temp)
        (folder / "frames").symlink_to(SOURCE / "frames", target_is_directory=True)
        camera = ImageInspection(
            ReplayOperator(),
            folder=folder,
            localizer=localize,
            native_refinement=True,
            local_focus=True,
        )
        try:
            outcome, reason = await camera.inspect(MODEL, [], decision)
        except Inconclusive as exc:
            outcome, reason = "unresolved", str(exc)
    assert next(calls, None) is None and next(replies, None) is None
    assert moves == ["park"] and len(used) == len(episode["trace"])
    assert (
        finish
        and finish["before"] == episode["final_dials"]
        and camera.last["frame_id"] == episode["answer"]["frame_id"]
    )
    return dict(
        delta_stage_x_deg=delta,
        outcome=outcome,
        reason=reason,
        final_frame_id=camera.last["frame_id"],
        replayed_model_replies=len(used),
        replayed_tool_calls=len(episode["calls"]),
        finish=finish,
    )


async def run():
    normal, drift = [await replay(d) for d in (0, 12)]
    assert normal["outcome"] == "done"
    assert (
        drift["outcome"] == "unresolved"
        and drift["reason"] == "stage_x dial changed during action selection"
    )
    assert normal["final_frame_id"] == drift["final_frame_id"]
    assert normal["finish"]["result_id"] == drift["finish"]["result_id"]
    report = dict(
        source_sha256=digest(SOURCE / "result.json"),
        new_inferences=0,
        cases=[normal, drift],
    )
    (OUT / "same-finish-replay.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(run())
