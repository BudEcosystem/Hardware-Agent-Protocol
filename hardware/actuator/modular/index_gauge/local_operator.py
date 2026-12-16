"""Run the inspection using the installed Ollama model's native tool calls."""

import asyncio
import json

from experiment import final_answer
from live_model_trial import generate


async def inspect(model, operator, offered, task, trace):
    tools = [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in offered
    ]
    messages = [
        {
            "role": "user",
            "content": task
            + " Use bhms_find without filters. Read the assembly property and copy the literal assembly digest for move_to. Use fresh=true on every beam read and wait_ms=5000 for motion. Use this move call shape with observed values: bhms_invoke(device_id=arm_id, action=move_to, arguments={configuration: digest, target: [angle]}, operation_key=unique_string, wait_ms=5000). Put operation_key on the invoke itself. Use bhms_describe with device_id if you need the action contract. Correct an invalid argument after a refusal with mayHaveActed=false. Issue one tool call at a time. Return only a JSON object with passed and last_station.",
        }
    ]
    for _ in range(36):
        result = await asyncio.to_thread(generate, model, messages, tools)
        reply = result["message"]
        trace.append(
            {
                k: result.get(k)
                for k in (
                    "model",
                    "created_at",
                    "prompt_eval_count",
                    "eval_count",
                    "message",
                )
            }
        )
        messages.append(reply)
        calls = reply.get("tool_calls", [])
        if not calls:
            return final_answer(reply.get("content", ""))
        for call in calls:
            fn = call["function"]
            if fn["name"] not in {t["name"] for t in offered}:
                value = {"error": "unknown tool"}
            else:
                value = await operator.call(fn["name"], **fn["arguments"])
            messages.append(
                {"role": "tool", "tool_name": fn["name"], "content": json.dumps(value)}
            )
    return {"outcome": "model turn limit reached"}
