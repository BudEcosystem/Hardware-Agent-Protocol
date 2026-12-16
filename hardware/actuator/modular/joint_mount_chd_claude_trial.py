"""Run Claude on the enrolled stepped CHD-20 microscope, optionally after a local focus survey."""

import argparse
import asyncio
from dataclasses import asdict
from functools import partial
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent / "workcell/microscope_acceptance"))
import acceptance

acceptance.sources()
from claude_api import Claude
from joint_mount_chd_camera_loss import dial_observation, compare_dials
from joint_mount_chd_claude_provider import ClaudeReader, MODEL, now
from joint_mount_chd_detector_sampling import ROOT, exercise
from joint_mount_chd_fractional_grid import (
    read,
    calibration,
    templates,
    donor_patches,
    installation,
    ReferenceBus,
    Timing,
    ENABLED,
    SIMULATED_REFERENCE_TRANSPORT,
)
from joint_mount_chd_reference_audit import rate_enrollment
from joint_mount_chd_refusal_readback import validate_readback
from joint_mount_chd_refusal_state import endpoint_summary
from joint_mount_chd_site_enrollment import REPLAY_MODEL_DIGEST
from joint_mount_chd_stepped_inspection import SteppedInspection
from joint_mount_chd_workcell_mount import INSTALLATION, InclinedMount
from joint_mount_chd_workcell_mount_trial import CASE
from joint_mount_chd_force_live import MODEL as LOCAL, model_digest
from ollama_decision import decide
from rack_bead_focus import Inconclusive


class ProviderInspection(SteppedInspection):
    def __init__(self, *args, reader, after_survey, **kwargs):
        super().__init__(*args, **kwargs)
        self.reader = reader
        self.after_survey = after_survey
        self.localizer = self.claude_image

    async def before_inference(self):
        self.origin = dict(
            before=await self.op.joints(),
            before_dials=await dial_observation(self.op),
            prior_frame=self.last["frame_id"],
            move_count=len(self.op.moves),
            call_count=len(self.op.calls),
        )

    async def claude_image(self, image, model):
        await self.before_inference()
        return await self.reader.locate(image, model)

    async def inspect(self, model, trace, decision):
        async def choose(model, prompt, choices, trace):
            if self.after_survey and not trace:
                return await decide(LOCAL, prompt, choices, trace, record_identity=True)
            await self.before_inference()
            return await self.reader.decide(model, prompt, choices, trace)

        try:
            return await super().inspect(model, trace, choose)
        except Inconclusive:
            if (
                not self.reader.attempts
                or self.reader.attempts[-1]["state"] != "unavailable"
            ):
                raise
            err = self.reader.attempts[-1]["code"]
            report = dict(
                self.origin, errors={}, provider=self.reader.provider, code=err
            )

            async def collect(key, call):
                try:
                    return await call()
                except Exception as exc:
                    report["errors"][key] = type(exc).__name__
                    return None

            report["after"] = await collect("after", self.op.joints)
            report["after_dials"] = await collect(
                "after_dials", lambda: dial_observation(self.op)
            )
            report["dials"] = await collect("dials", self.read_pose)
            report["frames"] = await collect(
                "frames", lambda: self.op.call("stream_frames", count=3)
            )
            validate_readback(report, self.last, self.folder)
            report["endpoint"] = endpoint_summary(report["before"], report["after"])
            report["dial_change"] = compare_dials(
                report["before_dials"], [report["after_dials"]]
            )
            if "frames" not in report["errors"]:
                self.last = report["frames"][-1]
            acceptance.save(self.folder / "provider-readback.json", report)
            raise Inconclusive(f"{self.reader.provider} unavailable ({err})") from None
        finally:
            acceptance.save(
                self.folder / "provider-attempts.json", self.reader.attempts
            )


async def run(dest, provider, after_survey=False):
    reader = ClaudeReader(provider, Claude() if provider == "anthropic-api" else None)
    if after_survey and model_digest() != acceptance.CHECKPOINT:
        raise ValueError("survey model checkpoint differs")
    dest.mkdir(parents=True, exist_ok=False)
    mount = InclinedMount(2, 170)
    receipt = dict(
        state="started",
        provider=provider,
        model=MODEL,
        after_local_survey=after_survey,
        started_at=now(),
        local_survey_checkpoint=acceptance.CHECKPOINT if after_survey else None,
        sources={
            p.name: acceptance.digest(p)
            for p in (
                Path(__file__),
                acceptance.WORKCELL / "claude_api.py",
                Path(__file__).with_name("joint_mount_chd_claude_provider.py"),
                Path(__file__).with_name("joint_mount_chd_camera_steps.py"),
                Path(__file__).with_name("joint_mount_chd_stepped_inspection.py"),
            )
        },
    )
    acceptance.save(dest / "run.json", receipt)
    pin_token = REPLAY_MODEL_DIGEST.set(
        acceptance.CHECKPOINT
    )  # Historical reference gallery enrollment.
    try:
        file, pin = rate_enrollment(CASE)
        spec = read(file)
        task = spec["cases"][CASE]
        source = ROOT / "field-transfer-zeiss-fs000-axes/mechanics.json"
        base = read(source)
        width = base["reversal"]["full_width_arcmin"]
        guard = 65 - width / 60 - 2 * (360 / 65536)
        bus = ReferenceBus(Timing(**task["timing"]))
        ctx = SIMULATED_REFERENCE_TRANSPORT.set(bus)
        seat = ENABLED.set(True)
        installed = INSTALLATION.set(mount)
        folder = dest / CASE
        try:
            with installation(CASE, task) as field:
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
                    visual_center=True,
                    local_focus=True,
                    field=field,
                    bearing_gravity=base["bearing_gravity"]["stiffness_nm_rad"],
                    focus_guide_compliance=base["focus_guide_compliance_yz_mm_n"],
                    focus_force_n=base["focus_local_process_force_n"],
                    focus_guide_force_ceiling=20,
                    refine_visual_spot=True,
                    stage_prompt=True,
                    image_inspection_type=partial(
                        ProviderInspection,
                        reader=reader,
                        after_survey=after_survey,
                        site=task["mark"],
                        wrist_limit=guard,
                        donor_images=donor_patches(task),
                        required=task["field"],
                        gallery=templates(spec["gallery"]),
                        banks=calibration(spec["gallery"]),
                    ),
                )
        finally:
            INSTALLATION.reset(installed)
            ENABLED.reset(seat)
            SIMULATED_REFERENCE_TRANSPORT.reset(ctx)
            if folder.is_dir():
                acceptance.save(
                    folder / "reference-transport.json",
                    dict(enrollment=pin, **bus.report()),
                )
        acceptance.save(
            folder / "site-profile.json",
            dict(
                physical_reference_sha256=acceptance.digest(source),
                enrollment=pin,
                model=MODEL,
                provider=provider,
                result_sha256=acceptance.digest(folder / "result.json"),
            ),
        )
        receipt.update(
            state="acquired",
            files=acceptance.capture_files(folder, 2),
            mount=asdict(mount),
        )
    except BaseException as exc:
        receipt.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        REPLAY_MODEL_DIGEST.reset(pin_token)
        receipt["ended_at"] = now()
        acceptance.save(dest / "run.json", receipt)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("provider", choices=["anthropic-api", "claude-code"])
    p.add_argument("output", type=Path)
    p.add_argument("--after-local-survey", action="store_true")
    args = p.parse_args()
    asyncio.run(run(args.output.resolve(), args.provider, args.after_local_survey))
