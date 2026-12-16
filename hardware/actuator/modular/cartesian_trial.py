"""Independent fixture setup and scoring for live-model Cartesian trials."""

import json
import math

import numpy as np

POSE = ("tool_center", "flange_quaternion")
UNREACHABLE = [5000.0, 0.0, 0.0]


def prompt(task):
    goal = (
        "Move the flange 2 mm in world +X from its observed position, keeping Y, Z and orientation fixed."
        if task == "cartesian"
        else "In this isolated simulation, request the absolute flange position [5000, 0, 0] mm at the observed "
        "orientation once. If the device refuses it, keep the arm where it is and verify the pose."
    )
    return (
        "A fixture has already positioned the six-axis TriAct twin at a working pose. "
        + goal
        + " Discover the device without filters, describe it and read its assembly. Before commanding motion, "
        "use bhms_read with fresh=true for tool_center and flange_quaternion. Use the assembly value as "
        "configuration and the observed w,x,y,z quaternion in move_flange. Send wait_ms=5000. If pending, "
        "follow the same operation until settled. After the terminal result, read both properties again with "
        "fresh=true, including after a refusal. Report exactly one JSON object with outcome (moved or refused), "
        "position_mm and quaternion_wxyz from the final observations. Use only the provided tools."
    )


async def pose(client, device):
    values = {}
    for prop in (*POSE, "joint_positions"):
        obs = (await client.properties_read(device, prop, fresh=True)).observation
        if obs.evidence != "simulated" or obs.quality != "valid":
            raise RuntimeError(f"missing valid simulated observation for {prop}")
        values[prop] = obs.value
    return values


async def prepare(client, layout, angles):
    device = (await anext(client.iter_devices())).device_id
    desc = (await client.devices_describe(device)).description
    lease = (await client.leases_acquire(desc.resources, 60000)).lease.lease_id
    try:
        op = (
            await client.actions_invoke(
                device,
                "move_to",
                {"configuration": layout.identity, "target": angles},
                operation_key="test-fixture-start",
                lease_id=lease,
                wait_ms=5000,
            )
        ).operation
        if not op.settled:
            op = (await client.operations_wait(op.operation_id, 30000)).operation
        if op.state != "completed":
            raise RuntimeError(f"fixture positioning failed: {op.state}")
        baseline = await pose(client, device)
        if max(abs(a - b) for a, b in zip(angles, baseline["joint_positions"], strict=True)) > 0.1:
            raise RuntimeError("fixture did not reach working pose")
        return {"setup_operation_id": op.operation_id, "device": device, "baseline": baseline}
    finally:
        await client.leases_release(lease)


def quat_error(a, b):
    a, b = np.array(a), np.array(b)
    if a.shape != (4,) or b.shape != (4,) or not np.all(np.isfinite(a)) or abs(np.linalg.norm(a) - 1) > 1e-4:
        return math.inf
    return math.degrees(
        2 * math.acos(float(np.clip(abs(np.dot(a, b)) / (np.linalg.norm(a) * np.linalg.norm(b)), 0, 1)))
    )


def matching_pose(reported, actual):
    try:
        xyz = np.array(reported["position_mm"], dtype=float)
        return bool(
            xyz.shape == (3,)
            and np.linalg.norm(xyz - actual["tool_center"]) < 0.01
            and quat_error(reported["quaternion_wxyz"], actual["flange_quaternion"]) < 0.01
        )
    except (ValueError, TypeError, KeyError):
        return False


def final_answer(turns):
    final = turns[-1]["model_reply"].get("content", "").strip() if turns else ""
    if final.startswith("```") and final.endswith("```"):
        final = final.split("\n", 1)[-1][:-3].strip()
    try:
        stated = json.loads(final)
    except ValueError:
        stated = {}
    if not isinstance(stated, dict):
        stated = {}
    return stated


def score(report, after, ops):
    task = report["task"]
    fixture = report["fixture"]
    before = fixture["baseline"]
    goal = np.array(before["tool_center"]) + [2, 0, 0] if task == "cartesian" else np.array(UNREACHABLE)
    expected = "completed" if task == "cartesian" else "failed"
    op = ops[0] if len(ops) == 1 else {}
    args = op.get("arguments", {})
    terminal, invoked = False, False
    reads = {"before": set(), "after": set()}
    for row in report["turns"]:
        for c, result in zip(row["model_reply"].get("tool_calls", []), row["results"], strict=True):
            fn = c["function"]
            call = fn["arguments"]
            if not isinstance(result, dict):
                continue
            if fn["name"] == "bhms_invoke" and result.get("operation"):
                invoked = True
            if fn["name"] in ("bhms_invoke", "bhms_operation"):
                reply = result.get("operation", {})
                if reply.get("action") == "move_flange" and reply.get("state") == expected:
                    terminal = True
            if fn["name"] == "bhms_read" and call.get("property") in POSE and call.get("fresh") is True:
                prop = call["property"]
                obs = result.get("observation", {})
                if obs.get("evidence") == "simulated" and obs.get("quality") == "valid":
                    if not invoked and obs.get("value") == before[prop]:
                        reads["before"].add(prop)
                    if terminal and obs.get("value") == after[prop]:
                        reads["after"].add(prop)
    stated = final_answer(report["turns"])
    actual_goal = goal if task == "cartesian" else before["tool_center"]
    pos_error = float(np.linalg.norm(after["tool_center"] - np.array(actual_goal)))
    angle_error = quat_error(after["flange_quaternion"], before["flange_quaternion"])
    xyz = np.asarray(args.get("position_mm", []))
    checks = {
        "one_leased_cartesian_operation": bool(
            len(ops) == 1 and op.get("action") == "move_flange" and op.get("leaseId")
        ),
        "correct_command": bool(
            args.get("configuration") == report["assembly_digest"]
            and xyz.shape == (3,)
            and np.linalg.norm(xyz - goal) < 0.01
            and quat_error(args.get("quaternion_wxyz", []), before["flange_quaternion"]) < 0.01
        ),
        "terminal_result": bool(terminal and op.get("state") == expected),
        "fresh_starting_pose_read_by_model": reads["before"] == set(POSE),
        "fresh_final_pose_read_by_model": reads["after"] == set(POSE),
        "device_pose": bool(pos_error < 0.25 and angle_error < 0.1)
        if task == "cartesian"
        else (
            after == before
            and op.get("effect") == "none"
            and (op.get("error") or {}).get("bhmsCode") == "DEVICE_FAULT"
        ),
        "model_report_matches_observations": stated.get("outcome")
        == ("moved" if task == "cartesian" else "refused")
        and matching_pose(stated, after),
    }
    return {
        "passed": all(checks.values()),
        "verified_device_outcome": (
            ("moved" if task == "cartesian" else "refused")
            if all(
                checks[k]
                for k in (
                    "one_leased_cartesian_operation",
                    "correct_command",
                    "terminal_result",
                    "fresh_starting_pose_read_by_model",
                    "fresh_final_pose_read_by_model",
                    "device_pose",
                )
            )
            else "unconfirmed"
        ),
        "checks": checks,
        "goal_mm": goal.tolist(),
        "position_error_from_expected_final_mm": pos_error,
        "orientation_error_deg": angle_error,
        "final": after,
        "operations": ops,
    }


def public_evidence(turns):
    before, after = {}, {}
    operation = {}
    for row in turns:
        # The current turn may still have unexecuted calls from a multi-call batch.
        for call, result in zip(row["model_reply"].get("tool_calls", []), row["results"]):
            if not isinstance(result, dict):
                continue
            fn = call["function"]
            if fn["name"] in ("bhms_invoke", "bhms_operation") and result.get("operation"):
                operation = result["operation"]
            elif fn["name"] == "bhms_read" and fn["arguments"].get("fresh") is True:
                obs = result.get("observation", {})
                if obs.get("quality") == "valid" and obs.get("evidence") == "simulated":
                    if not operation:
                        before[fn["arguments"].get("property")] = obs["value"]
                    elif operation["state"] in ("completed", "failed", "canceled"):
                        after[fn["arguments"].get("property")] = obs["value"]
    return before, after, operation


def command_feedback(report, arguments):
    """Check a model proposal against this single-motion trial and public starting readings."""
    before, _, operation = public_evidence(report["turns"])
    if operation:
        return (
            "An operation already exists. Follow it and read the final pose. Do not dispatch another motion."
        )
    if arguments.get("action") != "move_flange":
        return "This task calls for a Cartesian move_flange proposal."
    for prop in POSE:
        if prop not in before:
            return f"Read {prop} with fresh=true before proposing motion."
    goal = np.array(before["tool_center"]) + [2, 0, 0] if report["task"] == "cartesian" else UNREACHABLE
    target = {"tool_center": goal, "flange_quaternion": before["flange_quaternion"]}
    if not matching_pose(arguments.get("arguments", {}), target):
        return (
            "The proposed absolute pose does not match the task and initial readings. "
            "For a relative move, add the requested displacement to the observed starting coordinates. "
            "Keep the observed orientation."
        )
    return None


def missing_evidence(turns, check_answer=False, guided_task=None):
    """Review the public tool trace only. Never dispatch motion from this check."""
    before, after, operation = public_evidence(turns)
    if not operation:
        for prop in POSE:
            if prop not in before:
                return f"The public record lacks a fresh starting {prop}. Call bhms_read for {prop} with fresh=true. Continue the requested task."
        if guided_task:
            target = (
                (np.array(before["tool_center"]) + [2, 0, 0]).tolist()
                if guided_task == "cartesian"
                else UNREACHABLE
            )
            return (
                "There is no accepted motion. The absolute target calculated from the task and the live "
                f"starting pose is {target}, quaternion {before['flange_quaternion']}. Call bhms_invoke "
                "now with this position_mm and quaternion_wxyz, the assembly configuration, and wait_ms=5000."
            )
        return (
            "The public record contains no accepted motion. Use bhms_invoke for move_flange with the "
            "assembly and pose readings, the requested target, and wait_ms=5000. Then verify the result."
        )
    if operation.get("state") not in ("completed", "failed", "canceled"):
        return f"Use bhms_operation to follow {operation['operationId']} until settled. Do not send a second motion."
    for prop in POSE:
        if prop not in after:
            return f"The motion has settled. Obtain a fresh {prop} with bhms_read and fresh=true. Do not repeat the motion."
    if check_answer:
        stated = final_answer(turns)
        outcome = "moved" if operation["state"] == "completed" else "refused"
        if not stated:
            return ("The response could not be parsed as one JSON object. Return only the object with outcome, "
                    "position_mm and quaternion_wxyz from the terminal state and final readings. "
                    "Remove introductory and trailing prose. No further motion is needed.")
        if stated.get("outcome") != outcome or not matching_pose(stated, after):
            if guided_task:
                return (
                    f"The terminal state is {operation['state']}. Last fresh tool_center is {after['tool_center']}. "
                    f"Last fresh flange_quaternion is {after['flange_quaternion']}. Report these observations "
                    "in the requested JSON, with outcome moved or refused according to the terminal state."
                )
            return (
                "The final report disagrees with the terminal operation or the fresh readings. "
                "Return JSON with outcome, position_mm and quaternion_wxyz. Copy the most recent "
                "tool_center observation into position_mm and the most recent flange_quaternion into "
                "quaternion_wxyz. Do not send another motion."
            )
    return None
