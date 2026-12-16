"""LangChain & LangGraph adapter for BHMS physical hardware agents.

Provides:
* :func:`bhms_langchain_tools` — wraps every BHMS tool from :class:`AgentBridge` as a LangChain
  ``StructuredTool`` (when ``langchain-core`` is installed) or a duck-typed ``BhmsLangChainTool``
  supporting ``await tool.ainvoke(arguments)`` with full BHMS refusal, lease, and journal safety.
* :class:`HardwareSupervisorGraph` — deterministic LangGraph-compatible Plan -> Preflight ->
  Human-in-the-Loop (HITL) Gate -> Execute -> Verify -> Stop-on-Fault supervisory state machine
  that works both standalone AND as a compiled ``langgraph.graph.StateGraph`` when ``langgraph``
  is installed!
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from bhms.bridges.core import AgentBridge, ToolResult
from bhms.bridges.journal import OperationJournal
from bhms.client.client import Client


@dataclass
class BhmsLangChainTool:
    """Async LangChain-compatible tool wrapper when ``langchain-core`` is not installed."""

    name: str
    description: str
    args_schema: dict[str, Any]
    _bridge: AgentBridge

    async def ainvoke(self, input_args: dict[str, Any] | str) -> str:
        args = json.loads(input_args) if isinstance(input_args, str) else dict(input_args)
        res = await self._bridge.call(self.name, args)
        return json.dumps(res.function_output(), ensure_ascii=False, separators=(",", ":"))


def bhms_langchain_tools(
    source: Client | AgentBridge,
    *,
    session_lease_tool: bool = False,
    auto_lease_tool: bool = True,
    stream_tools: bool = False,
    manual_tool: bool = True,
    skill_tool: bool = False,
    resolve_tool: bool = False,
    discovery_tool: bool = False,
    operation_journal: OperationJournal | None = None,
) -> tuple[list[Any], AgentBridge]:
    """Return ``(tools, bridge)`` ready for LangChain ``bind_tools`` / LangGraph ``ToolNode``."""
    bridge = (
        source
        if isinstance(source, AgentBridge)
        else AgentBridge(
            source,
            session_lease_tool=session_lease_tool,
            auto_lease_tool=auto_lease_tool,
            stream_tools=stream_tools,
            manual_tool=manual_tool,
            skill_tool=skill_tool,
            resolve_tool=resolve_tool,
            discovery_tool=discovery_tool,
            operation_journal=operation_journal,
        )
    )
    try:
        from langchain_core.tools import StructuredTool  # type: ignore[import-not-found]
    except ImportError:
        StructuredTool = None

    tools: list[Any] = []
    for defn in bridge.tool_definitions():
        tname = defn.name
        if StructuredTool is not None:
            async def _coro(_name: str = tname, **kwargs: Any) -> str:
                res = await bridge.call(_name, kwargs)
                return json.dumps(res.function_output(), ensure_ascii=False, separators=(",", ":"))

            tools.append(
                StructuredTool.from_function(
                    coroutine=_coro,
                    name=defn.name,
                    description=defn.description,
                )
            )
        else:
            tools.append(
                BhmsLangChainTool(
                    name=defn.name,
                    description=defn.description,
                    args_schema=defn.input_schema,
                    _bridge=bridge,
                )
            )
    return tools, bridge


@dataclass
class HardwareGraphState:
    """State carried through the BHMS LangGraph supervisory workflow."""

    device_id: str
    action: str
    arguments: dict[str, Any]
    operation_key: str
    verify_property: str | None = None
    require_verified: bool = False
    description: dict[str, Any] | None = None
    preflight: dict[str, Any] | None = None
    human_approved: bool | None = None
    invoke_result: ToolResult | None = None
    verification: ToolResult | None = None
    stop_result: ToolResult | None = None
    status: str = "init"  # "init" | "preflight_failed" | "awaiting_approval" | "completed" | "stopped" | "failed"
    trace: list[str] = field(default_factory=list)


class HardwareSupervisorGraph:
    """Deterministic LangGraph-ready supervisory pipeline: Describe -> Dry-Run Preflight -> HITL Gate -> Execute -> Verify -> Stop-on-Fault."""

    def __init__(
        self,
        bridge: AgentBridge,
        *,
        approval_hook: Callable[[HardwareGraphState], Awaitable[bool] | bool] | None = None,
        stop_on_unknown: bool = True,
    ) -> None:
        self.bridge = bridge
        self.approval_hook = approval_hook
        self.stop_on_unknown = stop_on_unknown

    async def node_describe(self, state: HardwareGraphState) -> HardwareGraphState:
        res = await self.bridge.call("bhms_describe", {"device_id": state.device_id})
        state.trace.append(f"describe:{'err' if res.is_error else 'ok'}")
        if res.is_error or not res.data:
            state.status = "preflight_failed"
            state.preflight = res.error or {"message": res.summary}
            return state
        state.description = res.data.get("description")
        return state

    async def node_preflight(self, state: HardwareGraphState) -> HardwareGraphState:
        if state.status == "preflight_failed":
            return state
        dry = await self.bridge.call(
            "bhms_invoke",
            {
                "device_id": state.device_id,
                "action": state.action,
                "arguments": state.arguments,
                "dry_run": True,
                **({"require_verified": True} if state.require_verified else {}),
            },
        )
        state.preflight = dry.data if not dry.is_error else (dry.error or {"message": dry.summary})
        if dry.is_error:
            # When using AgentBridge automatic per-operation leases (no explicit session lease),
            # dry-run reports LEASE_REQUIRED because preview does not acquire leases; proceed to HITL/execute.
            code = (dry.error or {}).get("bhmsCode") if isinstance(dry.error, dict) else None
            if code == "LEASE_REQUIRED" and getattr(self.bridge, "_session_lease", None) is None:
                state.trace.append("preflight:auto_lease_deferred")
                return state
            state.trace.append(f"preflight:err:{code or 'unknown'}")
            state.status = "preflight_failed"
            return state
        state.trace.append("preflight:ok")
        return state

    async def node_hitl_gate(self, state: HardwareGraphState) -> HardwareGraphState:
        if state.status == "preflight_failed":
            return state
        act_spec = ((state.description or {}).get("actions") or {}).get(state.action) or {}
        needs_human = act_spec.get("effect") in ("hazardous", "irreversible")
        if not needs_human:
            state.human_approved = True
            state.trace.append("hitl:auto_reversible")
            return state
        if self.approval_hook is None:
            state.human_approved = False
            state.status = "awaiting_approval"
            state.trace.append("hitl:paused_for_human")
            return state
        ans = self.approval_hook(state)
        approved = await ans if hasattr(ans, "__await__") else bool(ans)
        state.human_approved = bool(approved)
        state.trace.append(f"hitl:{'approved' if approved else 'denied'}")
        if not approved:
            state.status = "awaiting_approval"
        return state

    async def node_execute(self, state: HardwareGraphState) -> HardwareGraphState:
        if state.status in ("preflight_failed", "awaiting_approval") or state.human_approved is False:
            return state
        res = await self.bridge.call(
            "bhms_invoke",
            {
                "device_id": state.device_id,
                "action": state.action,
                "arguments": state.arguments,
                "operation_key": state.operation_key,
                **({"require_verified": True} if state.require_verified else {}),
            },
        )
        state.invoke_result = res
        op_state = ((res.data or {}).get("operation") or {}).get("state") if res.data else None
        state.trace.append(f"execute:{op_state or ('err' if res.is_error else 'ok')}")
        if op_state == "unknown" and self.stop_on_unknown:
            state.stop_result = await self.bridge.call(
                "bhms_stop",
                {"device_ids": [state.device_id], "reason": f"supervisory graph stop after unknown outcome on {state.action}"},
            )
            state.status = "stopped"
            state.trace.append("stop:triggered")
        elif res.is_error:
            state.status = "failed"
        else:
            state.status = "completed"
        return state

    async def node_verify(self, state: HardwareGraphState) -> HardwareGraphState:
        if state.status != "completed" or not state.verify_property:
            return state
        obs = await self.bridge.call(
            "bhms_read",
            {"device_id": state.device_id, "property": state.verify_property, "fresh": True},
        )
        state.verification = obs
        state.trace.append(f"verify:{'err' if obs.is_error else 'ok'}")
        return state

    async def run(self, state: HardwareGraphState) -> HardwareGraphState:
        """Execute the full supervisory workflow deterministically."""
        state = await self.node_describe(state)
        state = await self.node_preflight(state)
        state = await self.node_hitl_gate(state)
        state = await self.node_execute(state)
        state = await self.node_verify(state)
        return state

    def to_langgraph(self) -> Any:
        """Compile into a real ``langgraph.graph.StateGraph`` when ``langgraph`` is installed."""
        from langgraph.graph import END, START, StateGraph  # type: ignore[import-not-found]

        graph = StateGraph(HardwareGraphState)
        graph.add_node("describe", self.node_describe)
        graph.add_node("preflight", self.node_preflight)
        graph.add_node("hitl_gate", self.node_hitl_gate)
        graph.add_node("execute", self.node_execute)
        graph.add_node("verify", self.node_verify)
        graph.add_edge(START, "describe")
        graph.add_edge("describe", "preflight")
        graph.add_edge("preflight", "hitl_gate")
        graph.add_edge("hitl_gate", "execute")
        graph.add_edge("execute", "verify")
        graph.add_edge("verify", END)
        return graph.compile()


__all__ = [
    "BhmsLangChainTool",
    "HardwareGraphState",
    "HardwareSupervisorGraph",
    "bhms_langchain_tools",
]
