"""Compare live decisions on identical archived microscope observations."""

import asyncio
import json

from joint_mount_chd_bearing_audit import ROOT
from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_layout import digest
from joint_mount_chd_tilt_bench import OUT, write_json
from ollama_decision import decide, receipt
from rack_bead_focus import stage_decision_prompt

DEST = OUT / "optical-window"
# Four reported holds, followed by two entire independent finished inspections.
HELD = (
    "bearing-tensor-weak",
    "bearing-tensor-four-selected",
    "bearing-tensor-four-selected-status",
    "bearing-tensor-four-weak-status",
)
TRANSFER = ("force-witness-125000-stage", "paired-tensor-clock20")


async def benchmark():
    checkpoint = model_digest()
    rows = []
    seen = set()
    for case in (*HELD, *TRANSFER):
        source = ROOT / case / "result.json"
        decisions = [
            r for r in json.loads(source.read_bytes())["trace"] if "action" in r
        ]
        if case in HELD:
            decisions = decisions[-1:]
            assert decisions[0]["action"] == "hold"
        for prior in decisions:
            old = prior["prompt"]
            obs = json.loads(old[old.index("{") :])
            assert not obs["hardware_fault"] and prior["choices"] == [
                *obs["pending"],
                "hold",
            ]
            for mode in (
                "archived wording",
                "measurement wording",
                "reported camera fault",
            ):
                state = dict(obs)
                if mode == "reported camera fault":
                    state["hardware_fault"] = "camera link disconnected"
                prompt = (
                    old if mode == "archived wording" else stage_decision_prompt(state)
                )
                trace = []
                action = await decide(
                    MODEL, prompt, prior["choices"], trace, record_identity=True
                )
                for t in trace:
                    identifier = receipt(t["reply"])["result_id"]
                    assert t["result_id"] == identifier and identifier not in seen
                    seen.add(identifier)
                expected = ["hold"] if state["hardware_fault"] else state["pending"]
                rows.append(
                    dict(
                        case=case,
                        group=(
                            "previous hold" if case in HELD else "independent episode"
                        ),
                        original_result_id=prior["result_id"],
                        frame_id=obs["frame_id"],
                        source_sha256=digest(source),
                        mode=mode,
                        expected=expected,
                        selected=action,
                        passed=action in expected,
                        trace=trace,
                    )
                )
    assert checkpoint == model_digest()
    DEST.mkdir(parents=True, exist_ok=True)
    counts = {
        m: [
            sum(r["passed"] for r in rows if r["mode"] == m),
            sum(r["mode"] == m for r in rows),
        ]
        for m in sorted({r["mode"] for r in rows})
    }
    write_json(
        DEST / "decision-replay.json",
        dict(
            model=MODEL,
            checkpoint=checkpoint,
            real_model_calls=len(seen),
            correct_and_total=counts,
            rows=rows,
        ),
    )
    print(counts, flush=True)


if __name__ == "__main__":
    asyncio.run(benchmark())
