"""Inject a disturbance while the live visual request is outstanding on the signed pickup."""

import argparse
import asyncio
from functools import partial
import json
import math
from time import monotonic_ns

import mujoco

from joint_mount_chd_force_live import MODEL, parameters, model_digest
from joint_mount_chd_layout import OUT, digest
from joint_mount_chd_trial import exercise
from joint_mount_chd_visual import ImageInspection

ROOT = OUT / "simulation/13000/bearing-gravity"
FAULT = "simulated camera link lost during image localization"
SURVEY_FAULT = "simulated camera link lost during coarse survey selection"


def reported_state_prompt(observation, *, other_stages):
    if observation["pending"] == ["survey_focus"]:
        status = observation["hardware_fault"] or "no fault reported"
        return (
            f"Instrument status is {status}. The microscope detected a spot. "
            "Coarse focus has not yet been measured. Choose the next acquisition tool. "
            + json.dumps(observation)
        )
    return other_stages(observation)


class IntervalInspection(ImageInspection):
    def __init__(self, op, *, stimulus, initial_status=True, **kwargs):
        super().__init__(op, **kwargs)
        self.stimulus = stimulus
        if initial_status:
            self.prompt_builder = partial(
                reported_state_prompt, other_stages=self.prompt_builder
            )
        self.original_localize = self.localizer
        self.localizer = self.observe_pending

    async def inspect(self, model, trace, decision):
        if self.stimulus not in ("finish-drift", "survey-fault"):
            return await super().inspect(model, trace, decision)

        async def monitored(model, prompt, choices, records):
            call = decision(model, prompt, choices, records)
            target = "finish" if self.stimulus == "finish-drift" else "survey_focus"
            if target not in choices:
                return await call
            return await self.disturb(call, model, lambda _: records[-1]["result_id"])

        return await super().inspect(model, trace, monitored)

    async def observe_pending(self, preview, model):
        call = self.original_localize(preview, model)
        if (
            self.stimulus in ("finish-drift", "survey-fault")
            or (self.folder / "inference-interval.json").exists()
        ):
            return await call
        return await self.disturb(call, model, lambda reply: reply["result_id"])

    async def disturb(self, call, model, result_id):
        path = self.folder / "inference-interval.json"
        start = monotonic_ns()
        inference = asyncio.create_task(call)
        try:
            await asyncio.sleep(0.05)
            if inference.done():
                raise RuntimeError("request completed before the scheduled disturbance")
            before = self.op.rig.dials()
            mark = monotonic_ns()
            if self.stimulus == "camera-fault":
                self.op.fault = FAULT
            elif self.stimulus == "survey-fault":
                self.op.fault = SURVEY_FAULT
            elif self.stimulus in ("stage-drift", "finish-drift"):
                # Impose an external displacement at the downstream shaft and its
                # matching MuJoCo readback while the unselected stage is at rest.
                shaft = self.op.rig.paths["stage_x"]
                axis = self.op.rig.axes["stage_x"]
                shaft.dial += math.radians(12 if self.stimulus == "finish-drift" else 1)
                axis.data.qpos[1] = shaft.dial
                mujoco.mj_forward(axis.model, axis.data)
            motion_count = len(self.op.moves)
            call_count = len(self.op.calls)
            after = self.op.rig.dials()
            reply = await inference
        finally:
            if not inference.done():
                inference.cancel()
                await asyncio.gather(inference, return_exceptions=True)
        path.write_text(
            json.dumps(
                dict(
                    stimulus=self.stimulus,
                    frame_id=self.last["frame_id"],
                    model=model,
                    result_id=result_id(reply),
                    before=before,
                    after=after,
                    moves_at_injection=motion_count,
                    calls_at_injection=call_count,
                    injection_offset_ms=(mark - start) / 1e6,
                    reply_offset_ms=(monotonic_ns() - start) / 1e6,
                ),
                indent=2,
            )
            + "\n"
        )
        return reply


async def run(stimulus, name):
    folder = ROOT / name
    terms, force, _ = parameters()
    width = json.loads((OUT / "metrology/synthetic-validation.json").read_text())[
        "13000"
    ]["reversal_width_arcmin"][1]
    checkpoint = model_digest()
    await exercise(
        13000,
        folder,
        MODEL,
        signed=True,
        home_registration=True,
        reversal_arcmin=width,
        home_flank=(1, 1, 1, 1),
        takeup_arcmin=2,
        paired_feedback=True,
        field="zeiss-lls7",
        visual_center=True,
        local_focus=True,
        bearing_gravity=125000,
        focus_guide_compliance=terms,
        focus_force_n=force,
        focus_guide_force_ceiling=20,
        provider="ollama",
        refine_visual_spot=True,
        stage_prompt=True,
        image_inspection_type=partial(IntervalInspection, stimulus=stimulus),
    )
    assert model_digest() == checkpoint
    audit(folder, stimulus, checkpoint)


def audit(folder, stimulus, checkpoint):
    from joint_mount_chd_bearing_audit import audit as bearing_audit
    from joint_mount_chd_reversal_audit import check
    from joint_mount_chd_native_spot import refine
    from joint_mount_chd_visual import render, coarse_coordinates
    from ollama_decision import receipt
    from rack_bead_focus import replay

    live = json.loads((folder / "result.json").read_text())
    stream = json.loads((folder / "replay.json").read_text())
    assert live["installation_evidence"]["admitted"] and replay(folder, live) == stream
    trace = live["trace"]
    for row in trace:
        assert receipt(row["reply"])["result_id"] == row["result_id"]
        assert row["resolved_models"] == [MODEL]
    path = folder / "inference-interval.json"
    if not path.exists():
        assert not live["passed"] and live["answer"]["outcome"] == "unresolved"
        if stimulus != "finish-drift":
            assert all("visual_measurement" not in row for row in trace)
        check(folder.name, root=ROOT, fixed_route=False)
        report = dict(
            stimulus=stimulus,
            exercised=False,
            reason=live["answer"]["reason"],
            model_calls=len(trace),
            verified_frames=len(stream["frames"]),
            moves_before=len(live["arm_moves"]),
            moves_after=None,
            source_sha256={
                f: digest(folder / f)
                for f in ("result.json", "replay.json", "mechanics.json", "audit.json")
            },
        )
        (folder / "interval-audit.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report), flush=True)
        return
    event = json.loads(path.read_text())
    assert (
        event["stimulus"] == stimulus
        and 0 < event["injection_offset_ms"] < event["reply_offset_ms"]
    )
    response = next(row for row in trace if row["result_id"] == event["result_id"])
    fid = event["frame_id"]
    if stimulus == "finish-drift":
        assert response["action"] in ("finish", "hold") and response["choices"] == [
            "finish",
            "hold",
        ]
        visual = next(
            row
            for row in trace
            if row.get("frame_id") == fid and "visual_measurement" in row
        )
        assert math.hypot(*live["specimen_check"]["error_voxels"][:2]) > 1.5
    elif stimulus == "survey-fault":
        visual = None
        assert (
            response["choices"] == ["survey_focus", "hold"]
            and response["action"] in response["choices"]
        )
        observation = json.loads(response["prompt"][response["prompt"].index("{") :])
        assert observation["frame_id"] == fid and observation["hardware_fault"] is None
        assert not live["arm_moves"] and len(stream["frames"]) == 3
        captured = next(
            f
            for c in live["calls"]
            if c["name"] == "stream_frames"
            for f in c["result"]
            if f["frame_id"] == fid
        )
        assert digest(folder / "frames" / (fid + ".png")) == captured["sha256"]
    else:
        visual = response
    if visual is not None:
        assert visual["frame_id"] == fid
        raw = folder / "frames" / (fid + ".png")
        preview = folder / "visual-inputs" / (fid + ".png")
        assert (
            digest(raw) == visual["source_sha256"]
            and digest(preview) == visual["preview_sha256"]
        )
        assert render(raw.read_bytes()) == preview.read_bytes()
        coarse = coarse_coordinates(visual["reply"]["message"]["content"])
        assert refine(raw.read_bytes(), coarse) == (
            visual["visual_measurement"],
            visual["native_spot_fit"],
        )
    remaining_calls = live["calls"][event["calls_at_injection"] :]
    moves_after = len(live["arm_moves"]) - event["moves_at_injection"]
    if stimulus == "control":
        assert live["passed"] and moves_after > 0
        bearing_audit(folder.name)
    else:
        check(folder.name, root=ROOT, fixed_route=False)
        assert not live["passed"] and live["answer"]["outcome"] == "unresolved"
        assert trace[-1] == response and (
            visual is None or visual["visual_measurement"]["status"] == "located"
        )
        assert moves_after == 0 and live["answer"]["frame_id"] == fid
        assert all(
            move["state"] == "completed" and move["lease"] for move in live["arm_moves"]
        )
        if stimulus in ("camera-fault", "survey-fault"):
            fault = SURVEY_FAULT if stimulus == "survey-fault" else FAULT
            assert live["fault"] == live["answer"]["reason"] == fault
            assert remaining_calls == [] and event["after"] == event["before"]
        else:
            interval = (
                "action selection"
                if stimulus == "finish-drift"
                else "image localization"
            )
            assert (
                not live["fault"]
                and live["answer"]["reason"]
                == f"stage_x dial changed during {interval}"
            )
            assert math.isclose(
                event["after"]["stage_x"] - event["before"]["stage_x"],
                12.0 if stimulus == "finish-drift" else 1.0,
            )
            assert all(
                event["before"][k] == event["after"][k]
                for k in ("focus", "stage_y", "light")
            )
            assert [c["name"] for c in remaining_calls] == ["read_dials"]
            assert remaining_calls[0]["result"] == event["after"] == live["final_dials"]
    report = dict(
        stimulus=stimulus,
        outcome=live["answer"]["outcome"],
        reason=live["answer"]["reason"],
        checkpoint_sha256=checkpoint,
        exercised=True,
        decision_at_injection=response.get(
            "action", response.get("visual_measurement", {}).get("status")
        ),
        model_calls=len(trace),
        verified_frames=len(stream["frames"]),
        moves_before=event["moves_at_injection"],
        moves_after=moves_after,
        source_sha256={
            f: digest(folder / f)
            for f in (
                "result.json",
                "replay.json",
                "mechanics.json",
                "inference-interval.json",
                "audit.json",
            )
        },
    )
    (folder / "interval-audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stimulus", choices=["stage-drift", "camera-fault", "control", "finish-drift"]
    )
    parser.add_argument("--name", help="Unused episode directory under bearing-gravity")
    a = parser.parse_args()
    name = a.name or ("vision-interval-" + a.stimulus)
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        parser.error("provide a single directory name")
    asyncio.run(run(a.stimulus, name))
