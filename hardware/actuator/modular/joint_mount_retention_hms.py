"""Inspect the recorded bead and test an uncommissioned coupon arm on the same HMS gateway."""

import argparse
import asyncio
import json
import tempfile
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from assembly_scan.range_microscope import held
from assembly_scan.scan_motion.carriage_camera_audit import microscope as replay
from assembly_scan.scan_motion.carriage_camera_release import ScannerCommissioning
from assembly_scan.scan_motion.carriage_hms import claude_decision
from joint_mount_brake_faults import BUILD, OUT, read, save
from joint_mount_commission import microscope, mounted, witness
from joint_mount_coupon_load import COUPON, CouponLayout
from rack_bead_focus import agent
from ollama_decision import decide as local_choice


async def choose(model, prompt, choices, trace):
    selected = await claude_decision(model, prompt, choices, trace)
    trace[-1].update(prompt=prompt, choices=choices)
    return selected


async def cli_choice(model, prompt, choices, trace, *, structured=False):
    schema_args = []
    instruction = "Return exactly one of the supplied action strings."
    if structured:
        schema = dict(
            type="object",
            properties={"action": dict(type="string", enum=list(choices))},
            required=["action"],
            additionalProperties=False,
        )
        schema_args = ["--json-schema", json.dumps(schema)]
        instruction = "Select one of the supplied actions and return it using the structured output schema."
    with tempfile.TemporaryDirectory() as work:
        proc = await asyncio.create_subprocess_exec(
            "claude",
            "-p",
            "--model",
            model,
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--settings",
            '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format",
            "json",
            *schema_args,
            "--system-prompt",
            instruction,
            cwd=work,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        message = prompt + "\nAllowed actions: " + json.dumps(choices)
        try:
            stdout, _ = await asyncio.wait_for(
                proc.communicate(message.encode()), timeout=120
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        reply = json.loads(stdout)
        if structured:
            record = reply.get("structured_output")
            action = record.get("action", "") if isinstance(record, dict) else ""
        else:
            action = reply.get("result", "").strip()
        if proc.returncode or reply.get("is_error") or action not in choices:
            raise RuntimeError(
                "Claude Code returned no admissible action: " + action[:220]
            )
        trace.append(
            dict(
                provider="claude-code",
                **({"response_schema": schema} if structured else {}),
                model=model,
                resolved_models=list(reply["modelUsage"]),
                result_id=reply["uuid"],
                usage=reply["usage"],
                action=action,
                prompt=prompt,
                choices=choices,
            )
        )
        return action


async def run(held_only, model, provider, specimen="bead", output=None):
    decision = {"anthropic": choose, "claude-code": cli_choice, "ollama": local_choice}[
        provider
    ]
    baseline = BUILD / "depth-check/commissioning"
    mesh = BUILD / "scanner-route/scene.npz"
    pin = (baseline / "enrollment-pin.txt").read_text().strip()
    batch = baseline / "acquisition"
    if held_only:
        out = output or OUT / "uncommissioned-coupon"
        out.mkdir(exist_ok=False)
        contact = out / "rail-contact.json"
        witness(contact, batch)
        layout = CouponLayout.read(COUPON / "layout.json")
        guard = ScannerCommissioning(
            layout,
            mesh,
            batch,
            pin,
            rail_contact=contact,
            mounted=mounted(mesh, baseline),
        )
        args = SimpleNamespace(output=out, slide="holdout", local_model=model)
        return await held(
            args,
            layout,
            guard,
            reason_prefix="scanner and pickup arm identities differ",
            decision=decision,
        )
    out = output or OUT / "microscope"
    from rack_autofocus import agent as ring_agent

    out.mkdir(exist_ok=False)
    passed = await microscope(
        specimen,
        mesh,
        pin,
        model,
        baseline,
        results=out,
        inspection_agent=partial(
            agent if specimen == "bead" else ring_agent, decision=decision
        ),
    )
    if passed:
        report = replay(
            out / specimen,
            pin,
            read(batch / "fixture.json")["stations"],
            recorded=specimen == "bead",
        )
        save(out / "acceptance.json", report)
    return passed


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--held", action="store_true")
    p.add_argument(
        "--provider",
        choices=["anthropic", "claude-code", "ollama"],
        default="claude-code",
    )
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument(
        "--specimen",
        choices=("bead", "ring-validation", "ring-holdout"),
        default="bead",
    )
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    raise SystemExit(
        0
        if asyncio.run(
            run(args.held, args.model, args.provider, args.specimen, args.output)
        )
        else 1
    )
