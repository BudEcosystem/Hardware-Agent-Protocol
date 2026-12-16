"""Anthropic Claude Messages API adapter over :class:`bhms.bridges.AgentBridge`.

Formats BHMS tool definitions as Anthropic ``tools`` (``{name, description, input_schema}``),
runs a multi-turn ``tool_use`` / ``tool_result`` agent loop with budget and step ceilings,
and forwards captured device frames (:attr:`ToolResult.images`) as multimodal base64 image
blocks inside ``tool_result`` content so Claude can inspect camera/microscope outputs natively.
"""

from __future__ import annotations

import copy
import inspect
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bhms.bridges.core import AgentBridge, ToolDef, ToolResult, tool_definitions
from bhms.client.client import Client

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-sonnet-5-5"
MIN_OUTPUT_TOKENS = 64

SYSTEM_PROMPT = (
    "You control real or emulated physical hardware through BHMS (Bud Hardware Model Standard) tools. "
    "Rules:\n"
    "1. Discover devices and capabilities first (bhms_find, bhms_describe, bhms_read) before acting. "
    "Read the device's Agent Manual when bhms_manual is available.\n"
    "2. Devices whose resources require exclusivity enforce leases; if bhms_lease is enabled, acquire a "
    "session lease before calling leased actions and release it cleanly when switching subsystems; "
    "otherwise the bridge manages per-operation leases automatically.\n"
    "3. Respect safety interlocks, policy scopes, and schema bounds. If a tool returns a refusal or "
    "UNAUTHORIZED policy error, do not attempt to bypass it or fabricate hardware success; report the "
    "refusal or take an allowed recovery step.\n"
    "4. When a tool result includes an attached image (microscope/camera frame), inspect the image "
    "carefully and verify quantitative readings before concluding.\n"
    "5. Verify the final physical state of controlled devices before finishing and summarize the "
    "observed results concisely with exact numbers."
)


@dataclass(frozen=True, slots=True)
class AnthropicStep:
    """One BHMS tool invocation executed during an Anthropic agent loop."""

    turn: int
    tool: str
    arguments: dict[str, Any]
    summary: str
    is_error: bool
    image_count: int = 0
    data: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class AnthropicRun:
    """Summary of a completed or stopped :func:`run_anthropic_agent` session."""

    stopped: str
    final_text: str
    steps: tuple[AnthropicStep, ...]
    turns: int
    tokens: int
    input_tokens: int
    output_tokens: int
    messages: tuple[dict[str, Any], ...]


def load_anthropic_api_key(
    environ: Mapping[str, str] | None = None,
    path: str | Path | None = None,
) -> str:
    """Load ``ANTHROPIC_API_KEY`` from *environ* (default ``os.environ``) or an optional ``.env`` file.

    Never logs or interpolates the key into error messages.
    """
    env = os.environ if environ is None else environ
    raw = (env.get("ANTHROPIC_API_KEY") or "").strip()
    if raw:
        return raw
    if path is not None:
        env_path = Path(path)
        if env_path.is_file():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith("export "):
                    stripped = stripped[len("export "):].strip()
                if "=" not in stripped:
                    continue
                k, _, v = stripped.partition("=")
                if k.strip() == "ANTHROPIC_API_KEY":
                    val = v.strip().strip("'\"")
                    if val:
                        return val
    raise RuntimeError("ANTHROPIC_API_KEY is not set in environment or env file")


load_api_key = load_anthropic_api_key


def _tool_to_anthropic(defn: ToolDef) -> dict[str, Any]:
    return {
        "name": defn.name,
        "description": defn.description,
        "input_schema": copy.deepcopy(defn.input_schema),
    }


def tools_for_anthropic(
    source: Client | AgentBridge | None = None,
    *,
    session_lease_tool: bool = False,
    stream_tools: bool = False,
    manual_tool: bool = False,
    skill_tool: bool = False,
    resolve_tool: bool = False,
    discovery_tool: bool = False,
    image_projection_max_bytes: int = 4 * 1024 * 1024,
) -> list[dict[str, Any]]:
    """Return BHMS tool definitions formatted for the Anthropic Messages API."""
    if source is None:
        defs = tool_definitions(
            include_lease_tool=session_lease_tool,
            include_stream_tools=stream_tools,
            include_manual_tool=manual_tool,
            include_skill_tool=skill_tool,
            include_resolve_tool=resolve_tool,
            include_discovery_tool=discovery_tool,
        )
    elif isinstance(source, AgentBridge):
        defs = source.tool_definitions()
    else:
        defs = AgentBridge(
            source,
            session_lease_tool=session_lease_tool,
            stream_tools=stream_tools,
            manual_tool=manual_tool,
            skill_tool=skill_tool,
            resolve_tool=resolve_tool,
            discovery_tool=discovery_tool,
            image_projection_max_bytes=image_projection_max_bytes,
        ).tool_definitions()
    return [_tool_to_anthropic(d) for d in defs]


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _block_to_dict(block: Any) -> dict[str, Any] | None:
    btype = _field(block, "type")
    if btype == "text":
        return {"type": "text", "text": str(_field(block, "text", ""))}
    if btype == "tool_use":
        return {
            "type": "tool_use",
            "id": str(_field(block, "id", "")),
            "name": str(_field(block, "name", "")),
            "input": copy.deepcopy(_field(block, "input", {})),
        }
    if btype in {"thinking", "redacted_thinking"}:
        if hasattr(block, "model_dump"):
            return block.model_dump()
        if isinstance(block, Mapping):
            return dict(block)
    return None


def _estimate_content_chars(item: Any) -> int:
    if isinstance(item, str):
        return len(item)
    if isinstance(item, Mapping):
        if item.get("type") == "image":
            return 6400  # ~1600 tokens heuristic per projected image
        if item.get("type") == "tool_result":
            inner = item.get("content")
            return 64 + _estimate_content_chars(inner)
        return len(json.dumps(item, separators=(",", ":")))
    if isinstance(item, (list, tuple)):
        return sum(_estimate_content_chars(child) for child in item)
    return len(json.dumps(item, separators=(",", ":")))


def _estimate_request_tokens(
    system: str,
    tools: list[dict[str, Any]],
    messages: list[dict[str, Any]],
) -> int:
    """Rough char/4 token estimate used only for pre-flight budget capping."""
    chars = len(system) + len(json.dumps(tools, separators=(",", ":")))
    for msg in messages:
        chars += _estimate_content_chars(msg.get("content"))
    return max(1, chars // 4)


def _tool_result_block(tool_use_id: str, result: ToolResult) -> dict[str, Any]:
    payload = json.dumps(result.function_output(), separators=(",", ":"))
    if result.images:
        content: str | list[dict[str, Any]] = [{"type": "text", "text": payload}]
        for b64_data, mime_type in result.images:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": b64_data,
                    },
                }
            )
    else:
        content = payload
    block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": content,
    }
    if result.is_error:
        block["is_error"] = True
    return block


async def _invoke_callback(
    cb: Callable[[AnthropicStep, ToolResult], Any] | None,
    step: AnthropicStep,
    result: ToolResult,
) -> None:
    if cb is None:
        return
    out = cb(step, result)
    if inspect.isawaitable(out):
        await out


def _compact_old_images(messages: list[dict[str, Any]], max_images: int | None) -> list[dict[str, Any]]:
    """Keep only the newest *max_images* image blocks in conversation history to bound context growth."""
    if max_images is None or max_images < 0:
        return messages
    image_refs: list[tuple[int, int, int | None]] = []
    for m_idx, msg in enumerate(messages):
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for b_idx, block in enumerate(content):
            if not isinstance(block, Mapping):
                continue
            if block.get("type") == "image":
                image_refs.append((m_idx, b_idx, None))
            elif block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                for s_idx, sub in enumerate(block["content"]):
                    if isinstance(sub, Mapping) and sub.get("type") == "image":
                        image_refs.append((m_idx, b_idx, s_idx))
    if len(image_refs) <= max_images:
        return messages
    to_drop = set(image_refs[: len(image_refs) - max_images])
    first_dropped_msg = min(m for m, _, _ in to_drop)
    compacted: list[dict[str, Any]] = []
    for m_idx, msg in enumerate(messages):
        content = msg.get("content")
        if not isinstance(content, list):
            compacted.append(msg)
            continue
        new_blocks: list[Any] = []
        for b_idx, block in enumerate(content):
            if (
                m_idx > first_dropped_msg
                and isinstance(block, Mapping)
                and block.get("type") in {"thinking", "redacted_thinking"}
            ):
                continue
            if (m_idx, b_idx, None) in to_drop:
                new_blocks.append({"type": "text", "text": "[earlier image compacted]"})
                continue
            if isinstance(block, Mapping) and block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                new_sub = []
                for s_idx, sub in enumerate(block["content"]):
                    if (m_idx, b_idx, s_idx) in to_drop:
                        new_sub.append(
                            {"type": "text", "text": "[earlier image compacted; re-read via bhms_read or blobs/read if needed]"}
                        )
                    else:
                        new_sub.append(sub)
                new_blocks.append({**block, "content": new_sub})
            else:
                new_blocks.append(block)
        if not new_blocks and content:
            new_blocks.append({"type": "text", "text": "[thinking compacted]"})
        compacted.append({**msg, "content": new_blocks})
    return compacted


def _default_anthropic_client() -> Any:
    import anthropic

    return anthropic.AsyncAnthropic(api_key=load_anthropic_api_key())


async def run_anthropic_agent(
    client: Client | AgentBridge,
    goal: str,
    *,
    model: str = DEFAULT_MODEL,
    llm: Any | None = None,
    anthropic_client: Any | None = None,
    system: str = SYSTEM_PROMPT,
    budget: int | None = None,
    max_steps: int = 24,
    max_output_tokens: int = 4096,
    lease_ttl_ms: int = 15_000,
    session_lease_tool: bool = True,
    stream_tools: bool = False,
    manual_tool: bool = False,
    skill_tool: bool = False,
    resolve_tool: bool = False,
    discovery_tool: bool = False,
    operation_journal: Any = None,
    image_projection_max_bytes: int = 4 * 1024 * 1024,
    on_step: Callable[[AnthropicStep, ToolResult], Any] | None = None,
    temperature: float | None = None,
    extra_tools: Sequence[dict[str, Any]] = (),
    extra_tool_handler: Callable[[str, dict[str, Any]], Any] | None = None,
    max_images_in_context: int | None = 6,
) -> AnthropicRun:
    """Run an Anthropic Claude tool-use loop over a BHMS :class:`Client` or :class:`AgentBridge`.

    All leases acquired by the bridge are released when *client* is wrapped internally
    and the loop terminates. Any ``ToolResult.images`` (PNG/JPEG device captures) are
    forwarded as multimodal base64 ``image`` blocks inside Anthropic ``tool_result``.
    """
    owns_bridge = not isinstance(client, AgentBridge)
    bridge = (
        client
        if isinstance(client, AgentBridge)
        else AgentBridge(
            client,
            lease_ttl_ms=lease_ttl_ms,
            session_lease_tool=session_lease_tool,
            stream_tools=stream_tools,
            manual_tool=manual_tool,
            skill_tool=skill_tool,
            resolve_tool=resolve_tool,
            discovery_tool=discovery_tool,
            operation_journal=operation_journal,
            image_projection_max_bytes=image_projection_max_bytes,
        )
    )
    api_client = llm if llm is not None else (anthropic_client if anthropic_client is not None else _default_anthropic_client())

    tools = tools_for_anthropic(bridge) + [copy.deepcopy(dict(t)) for t in extra_tools]
    extra_names = {str(t.get("name")) for t in extra_tools if t.get("name")}
    messages: list[dict[str, Any]] = [{"role": "user", "content": goal}]
    steps: list[AnthropicStep] = []
    total_in = 0
    total_out = 0
    turns = 0
    stopped = "final"
    final_text = ""

    max_turns = max(1, max_steps + 6)

    try:
        while turns < max_turns:
            send_messages = _compact_old_images(messages, max_images_in_context)
            total_tokens = total_in + total_out
            req_max_tokens = max_output_tokens
            if budget is not None:
                remaining = budget - total_tokens
                est_in = _estimate_request_tokens(system, tools, send_messages)
                if remaining < MIN_OUTPUT_TOKENS or remaining - est_in < MIN_OUTPUT_TOKENS:
                    stopped = "budget"
                    break
                req_max_tokens = min(max_output_tokens, max(MIN_OUTPUT_TOKENS, remaining - est_in))

            kwargs: dict[str, Any] = {
                "model": model,
                "system": system,
                "tools": tools,
                "messages": send_messages,
                "max_tokens": req_max_tokens,
            }
            if temperature is not None:
                kwargs["temperature"] = temperature

            turns += 1
            response = await api_client.messages.create(**kwargs)

            usage = _field(response, "usage")
            in_tok = int(_field(usage, "input_tokens", 0) or 0) if usage is not None else 0
            out_tok = int(_field(usage, "output_tokens", 0) or 0) if usage is not None else 0
            total_in += in_tok
            total_out += out_tok
            total_tokens = total_in + total_out

            raw_content = list(_field(response, "content", ()) or ())
            assistant_blocks = [b for raw in raw_content if (b := _block_to_dict(raw)) is not None]
            if assistant_blocks:
                messages.append({"role": "assistant", "content": assistant_blocks})

            texts = [str(_field(raw, "text", "")) for raw in raw_content if _field(raw, "type") == "text"]
            if texts:
                final_text = "\n".join(t for t in texts if t).strip()

            tool_uses = [raw for raw in raw_content if _field(raw, "type") == "tool_use"]
            stop_reason = _field(response, "stop_reason")

            if not tool_uses:
                if stop_reason == "max_tokens":
                    stopped = "max_tokens"
                elif stop_reason == "refusal":
                    stopped = "refusal"
                else:
                    stopped = "final"
                break

            if budget is not None and (budget - total_tokens) < MIN_OUTPUT_TOKENS:
                stopped = "budget"
                break

            if len(steps) >= max_steps:
                stopped = "max_steps"
                break

            tool_result_blocks: list[dict[str, Any]] = []
            hit_step_cap = False
            for tu in tool_uses:
                if len(steps) >= max_steps:
                    hit_step_cap = True
                    break
                tu_id = str(_field(tu, "id", ""))
                tu_name = str(_field(tu, "name", ""))
                raw_input = _field(tu, "input", {})
                t0 = time.perf_counter()
                if not isinstance(raw_input, Mapping):
                    result = ToolResult(
                        summary="Refused: tool arguments must be a JSON object.",
                        error={"bhmsCode": "INVALID_ARGUMENT", "message": "tool arguments must be an object"},
                        failed=True,
                    )
                    args_dict: dict[str, Any] = {}
                elif tu_name in extra_names and extra_tool_handler is not None:
                    args_dict = dict(raw_input)
                    try:
                        raw_res = extra_tool_handler(tu_name, args_dict)
                        if inspect.isawaitable(raw_res):
                            raw_res = await raw_res
                        if isinstance(raw_res, ToolResult):
                            result = raw_res
                        elif isinstance(raw_res, Mapping):
                            result = ToolResult(
                                summary=str(raw_res.get("summary") or f"{tu_name} completed"),
                                data=dict(raw_res),
                            )
                        else:
                            result = ToolResult(summary=str(raw_res), data={"result": raw_res})
                    except Exception as exc:
                        result = ToolResult(
                            summary=f"Tool {tu_name} failed: {exc}",
                            error={"bhmsCode": "INTERNAL", "message": str(exc)},
                            failed=True,
                        )
                else:
                    args_dict = dict(raw_input)
                    result = await bridge.call(tu_name, args_dict)
                dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                step = AnthropicStep(
                    turn=turns,
                    tool=tu_name,
                    arguments=args_dict,
                    summary=result.summary,
                    is_error=result.is_error,
                    image_count=len(result.images),
                    data=copy.deepcopy(result.data) if result.data is not None else None,
                    error=copy.deepcopy(result.error) if result.error is not None else None,
                    duration_ms=dur_ms,
                )
                steps.append(step)
                await _invoke_callback(on_step, step, result)
                tool_result_blocks.append(_tool_result_block(tu_id, result))

            if tool_result_blocks:
                messages.append({"role": "user", "content": tool_result_blocks})

            if hit_step_cap:
                stopped = "max_steps"
                break
        else:
            stopped = "max_steps"
    finally:
        if owns_bridge:
            await bridge.aclose()

    return AnthropicRun(
        stopped=stopped,
        final_text=final_text,
        steps=tuple(steps),
        turns=turns,
        tokens=total_in + total_out,
        input_tokens=total_in,
        output_tokens=total_out,
        messages=tuple(copy.deepcopy(m) for m in messages),
    )


__all__ = [
    "AnthropicRun",
    "AnthropicStep",
    "DEFAULT_MODEL",
    "MIN_OUTPUT_TOKENS",
    "SYSTEM_PROMPT",
    "load_anthropic_api_key",
    "load_api_key",
    "run_anthropic_agent",
    "tools_for_anthropic",
]
