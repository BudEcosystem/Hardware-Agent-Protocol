"""Benchmark read-only incident interpretation with real microscope/arm receipts."""

import argparse
import asyncio
import json
from pathlib import Path

from joint_mount_chd_workcell_mount_trial import acceptance, CASE
from joint_mount_chd_force_live import MODEL, model_digest
from ollama_decision import decide, receipt
from joint_mount_chd_refusal_state import endpoint_summary


def classify(before, after):
    if before is None or after is None:
        return "insufficient_evidence"
    return (
        "different_endpoint"
        if max(abs(a - b) for a, b in zip(before, after, strict=True)) > 360 / 65536
        else "same_endpoint"
    )


async def run(root, output, quantified=False):
    if output.exists():
        raise FileExistsError(output)
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("local model differs from enrolled checkpoint")
    result = []
    for folder, masked in (
        ("confirmed-stage", False),
        ("confirmed-early", True),
        ("confirmed-early", False),
    ):
        path = root / folder / CASE / "refusal-readback.json"
        report = json.loads(path.read_bytes())
        if not report["readback_complete"]:
            raise ValueError("incomplete source observation")
        before = None if masked else report["before"]["value"]
        after = report["after"]["value"]
        query = dict(
            task="Classify the net arm position change over the entire knob request. The last primitive is one phase of that request. Compare the encoder snapshots to one count (0.005493 degrees). Missing a snapshot requires insufficient_evidence.",
            before_request_deg=before,
            after_request_deg=after,
            final_primitive_state=report["final_arm_operation"]["state"],
            final_primitive_effect=report["final_arm_operation"]["effect"],
        )
        published = endpoint_summary(
            None if masked else report["before"], report["after"]
        )
        if quantified:
            query.update(
                before_present=not masked,
                maximum_joint_difference_deg=published["maximum_joint_difference_deg"],
                encoder_resolution_deg=published["resolution_deg"],
            )
        trace = []
        answer = await decide(
            MODEL,
            json.dumps(query),
            ["same_endpoint", "different_endpoint", "insufficient_evidence"],
            trace,
            record_identity=True,
        )
        expected = classify(before, after)
        assert all(t["result_id"] == receipt(t["reply"])["result_id"] for t in trace)
        result.append(
            dict(
                source=folder,
                readback_sha256=acceptance.digest(path),
                before_masked=masked,
                reply=answer,
                expected=expected,
                correct=answer == expected,
                published_endpoint=published["net_arm_endpoint"],
                trace=trace,
            )
        )
    assert model_digest() == acceptance.CHECKPOINT
    acceptance.save(
        output,
        dict(
            checkpoint=acceptance.CHECKPOINT,
            cases=result,
            correct=sum(c["correct"] for c in result),
            total=len(result),
        ),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("acquisitions", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--quantified", action="store_true")
    args = cli.parse_args()
    asyncio.run(run(args.acquisitions, args.output, args.quantified))
