"""Run a local Ollama model through the MCP bridge and gateway to an isolated six-axis twin."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import Request, urlopen

from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.runtime.authority import Policy
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from device import server_for
from kit import Layout, ROOT
import cartesian_trial

TOOLS = {"bhms_find", "bhms_describe", "bhms_read", "bhms_invoke", "bhms_operation"}
MODEL = "qwen3:4b-instruct-2507-q4_K_M"
GOAL = [6, -7, 10, 8, -9, 15]
PROMPT = (
    "Discover the simulated TriAct six-axis arm and describe it. Position its six joints at "
    f"{GOAL} degrees in order. Use the actual assembly identifier from the device and its described action. "
    "Wait for completion and read back joint_positions to verify all six joints within 0.1 degree. "
    "Report the observed angles or report the failure. Use only the supplied BHMS tools."
)
OPERATOR_GUIDANCE = (
    " List devices without filters. Read the assembly property and copy its literal value into "
    "the action's configuration argument. Use wait_ms=5000 when invoking. If an input is refused "
    "before dispatch, correct it using the tool result and continue the task."
)


def generate(model, messages, tools):
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "stream": False,
        "options": {"temperature": 0, "seed": 42, "num_ctx": 16384, "num_predict": 768},
    }
    req = Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=180) as response:
        return json.load(response)


async def ask(session, model, report):
    offered = [t for t in (await session.list_tools()).tools if t.name in TOOLS]
    tools = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.model_dump(by_alias=True)["inputSchema"],
            },
        }
        for t in offered
    ]
    messages = [{"role": "user", "content": report["prompt"]}]
    for turn in range(20):
        reply = await asyncio.to_thread(generate, model, messages, tools)
        msg = reply["message"]
        messages.append(msg)
        calls = msg.get("tool_calls", [])
        row = {
            "model_reply": {k: msg[k] for k in ("role", "content", "tool_calls") if k in msg},
            "tokens_in": reply.get("prompt_eval_count"),
            "tokens_out": reply.get("eval_count"),
            "results": [],
        }
        report["turns"].append(row)
        print(turn + 1, [call["function"]["name"] for call in calls], flush=True, file=sys.stderr)
        if not calls:
            feedback = (
                cartesian_trial.missing_evidence(
                    report["turns"],
                    report.get("check_proposals", False),
                    report["task"] if report.get("guide_values") else None,
                )
                if report.get("evidence_feedback")
                else None
            )
            if feedback:
                row["host_feedback"] = feedback
                messages.append({"role": "user", "content": feedback})
                continue
            return
        for call in calls:
            fn = call["function"]
            feedback = (
                cartesian_trial.command_feedback(report, fn["arguments"])
                if report.get("check_proposals") and fn["name"] == "bhms_invoke"
                else None
            )
            if feedback:
                result = {"host_refusal": feedback, "dispatched": False}
            elif fn["name"] not in TOOLS:
                result = {"error": "unknown tool"}
            else:
                response = await session.call_tool(fn["name"], fn["arguments"])
                result = response.model_dump(by_alias=True).get("structuredContent") or [
                    entry.model_dump(mode="json") for entry in response.content
                ]
            row["results"].append(result)
            messages.append({"role": "tool", "tool_name": fn["name"], "content": json.dumps(result)})
    report["turn_limit_reached"] = True


def verified_move(report):
    """Require an actual leased move and matching readback delivered to the model."""
    check = report["device_check"]
    ops = check["operations"]
    if len(ops) != 1 or check["max_error_deg"] > 0.1 or check["evidence"] != "simulated":
        return False
    if ops[0]["state"] != "completed" or ops[0]["action"] != "move_to" or not ops[0].get("leaseId"):
        return False
    for turn in report["turns"]:
        for call, result in zip(turn["model_reply"].get("tool_calls", []), turn["results"], strict=True):
            fn = call["function"]
            if fn["name"] != "bhms_read" or fn["arguments"].get("property") != "joint_positions":
                continue
            obs = result.get("observation", {}) if isinstance(result, dict) else {}
            if obs.get("evidence") == "simulated" and obs.get("value") == check["joint_positions"]:
                return True
    return False


async def main(
    model,
    out,
    guided,
    explicit_readback,
    task="joints",
    evidence_feedback=False,
    check_proposals=False,
    guide_values=False,
):
    layout = Layout.read(ROOT / "layouts/six-axis.json")
    report = {
        "model": model,
        "prompt": PROMPT
        + (OPERATOR_GUIDANCE if guided else "")
        + (
            " After the completed invoke, your next tool call must be bhms_read for the joint_positions "
            "property. The numbers in an action result alone do not count as that observation. "
            "Only give your final answer after receiving this property observation."
            if explicit_readback
            else ""
        ),
        "assembly_digest": layout.identity,
        "turns": [],
    }
    report["task"] = task
    report["evidence_feedback"] = evidence_feedback or check_proposals or guide_values
    report["check_proposals"] = check_proposals or guide_values
    report["guide_values"] = guide_values
    if task != "joints":
        report["prompt"] = cartesian_trial.prompt(task)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        arm_url, gw_url = f"unix:{tmp}/arm.sock", f"unix:{tmp}/gw.sock"
        upstream_policy = Policy(
            {
                "lab-gateway": {
                    "uids": [os.getuid()],
                    "gateway": True,
                    "scopes": ["read", "lease", "operations:read", "invoke:*/*"],
                }
            }
        )
        server = server_for(layout, root / "arm", policy=upstream_policy)
        await server.listen(arm_url)
        cfg = GatewayConfig(
            id="lab",
            state_dir=root / "gw",
            upstreams=(UpstreamConfig(name="rig", url=arm_url),),
            trust_same_uid=False,
            principals={
                "operator": {
                    "uids": [os.getuid()],
                    "scopes": ["read", "lease", "operations:read", "invoke:*/*"],
                }
            },
        )
        try:
            if task != "joints":
                async with await Client.connect(arm_url) as client:
                    report["fixture"] = await cartesian_trial.prepare(client, layout, GOAL)
            async with Gateway(cfg) as gateway:
                await gateway.listen(gw_url)
                bridge = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "bhms", "mcp", gw_url],
                    env={k: os.environ[k] for k in ("PATH", "PYTHONPATH", "VIRTUAL_ENV") if k in os.environ},
                )
                async with stdio_client(bridge) as streams, ClientSession(*streams) as session:
                    await session.initialize()
                    await ask(session, model, report)
                async with await Client.connect(arm_url) as client:
                    device = (await anext(client.iter_devices())).device_id
                    ops = (await client.operations_list(device_id=device)).operations
                    journal = [op.model_dump(mode="json", by_alias=True, exclude_none=True) for op in ops]
                    if task == "joints":
                        obs = (
                            await client.properties_read(device, "joint_positions", fresh=True)
                        ).observation
                        report["device_check"] = {
                            "evidence": obs.evidence,
                            "joint_positions": obs.value,
                            "max_error_deg": max(abs(a - b) for a, b in zip(obs.value, GOAL, strict=True)),
                            "operations": journal,
                        }
                        report["verified_move_and_model_readback"] = verified_move(report)
                    else:
                        model_ops = [
                            op
                            for op in journal
                            if op["operationId"] != report["fixture"]["setup_operation_id"]
                        ]
                        report["device_check"] = cartesian_trial.score(
                            report, await cartesian_trial.pose(client, device), model_ops
                        )
        finally:
            await server.close()
            out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report["device_check"].items() if k != "operations"}))
    return (
        report["verified_move_and_model_readback"] if task == "joints" else report["device_check"]["passed"]
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--task", choices=("joints", "cartesian", "unreachable"), default="joints")
    p.add_argument(
        "--guided", action="store_true", help="include the operator's discovery and configuration hints"
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--explicit-readback", action="store_true", help="explicitly require a post-motion property tool call"
    )
    p.add_argument(
        "--review",
        choices=("none", "feedback", "checked", "assisted"),
        default="none",
        help="Cartesian trial host assistance, from no intervention to numerical feedback",
    )
    args = p.parse_args()
    if args.review != "none" and args.task == "joints":
        p.error("--review applies to Cartesian trials")
    if args.task != "joints" and (args.explicit_readback or args.guided):
        p.error("--guided and --explicit-readback select variants of the joint task")
    passed = asyncio.run(
        main(
            args.model,
            args.out,
            args.guided,
            args.explicit_readback,
            args.task,
            args.review != "none",
            args.review in ("checked", "assisted"),
            args.review == "assisted",
        )
    )
    raise SystemExit(0 if passed else 1)
