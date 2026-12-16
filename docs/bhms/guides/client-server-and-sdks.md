# BHMS Client–Server Protocol, Server Implementation & Multi-SDK Agent Integration Guide

> **Protocol Revision:** `2027-01-15` (BHMS v0.4 + opt-in Layer 2 Extensions including `io.bhms/realtime.v1` and `io.bhms/frames.v1`)

---

## 1. How the BHMS Client–Server Protocol Works (vs. MCP)

BHMS adopts MCP's clean JSON-RPC 2.0 wire shape (`stdio`, Unix sockets, TCP/TLS, WebSocket, Streamable HTTP, plus `BHMS-Compact` for microcontrollers) and adds the physical-world semantics chat tool protocols omit:

| Dimension | MCP (Chat / Software Tools) | BHMS (Physical AI Hardware) |
|---|---|---|
| **Transport Direction** | Bidirectional requests (sampling/elicitation server → client) | Strictly client → server requests (`BHMS-TRN-001`); servers emit one-way notifications and stateless `resultType: "input_required"` MRTR elicitations |
| **Discovery** | `initialize` handshake + `tools/list` | Stateless `server/discover` + `devices/list` + `devices/describe` (immutable SHA-256 `digest` + `schemaDigest` + `effectiveDigest`) |
| **Actions & Side Effects** | Synchronous `tools/call` | Durable `actions/invoke` → server-minted `Operation` (`accepted → dispatching → running → completed\|failed\|canceled\|rejected\|unknown`) in SQLite WAL |
| **Retries & Crash Safety** | Caller risks duplicate execution | `operationKey` idempotency with canonical JCS `requestDigest` (`KEY_CONFLICT` on mismatch; never executes twice) |
| **Exclusive Hardware Access** | None | `leases/*` with TTL + monotonic `fence` (stale holders rejected with `FENCE_STALE`) + topology coupling (`exclusiveWith`, `operates`, `stopCoupledWith`) |
| **Sensors & Staleness** | Untyped JSON blobs | `Observation` with `evidence` (`measured\|reported\|commanded\|estimated\|simulated`), `ageMs`, `quality`, `clockDomain`, `requiresFresh` preconditions |
| **Emergency Stop** | None | Always-available priority `stop` path that bypasses queues & leases (`BHMS-AUTH-020`), optional OS-thread `StopWatchdogThread`, and post-stop `stopLockout` |
| **Units & Safety Bounds** | Prose only | Mandatory UCUM `x-bhms-unit` on every numeric parameter/property; Gateway policy bounds can only narrow device bounds (`BHMS-SEC-011`) |
| **High-Rate Real-Time (200–1000 Hz)** | Not possible | Dual-plane architecture: **System 2** durable core (`actions/invoke`, `programs/run`) + **System 1** opt-in `io.bhms/realtime.v1` zero-fsync fenced setpoints / VLA action chunks + PX4-style pre-arm warmup + monotonic deadman watchdog + deterministic CBF `SafetyBarrier` |

---

## 2. Implementing a Compliant BHMS Server (Step-by-Step)

### Required Specifications & Details Every Server MUST Contain
1. **Identity & Capabilities (`server/discover`):** Unique server name, semantic version, durable SQLite `state_dir` (for stable `epoch` and `key_retention_s >= 86400`), transport authentication (`Policy` with hashed bearer tokens, mTLS `certFingerprints`, or OAuth 2.1 JWT verifier).
2. **Device Description (`devices/describe`):**
   - Stable `deviceId`, `name`, concise `description` (summary `<= 4096` bytes), `capabilities`, `tags`, and explicit exclusive `resources`.
   - Every numeric property and action argument MUST declare a valid UCUM `x-bhms-unit` (`mm`, `um`, `uL`, `Cel`, `V`, `mA`, `m/s`, `deg`, `%`, `1`, etc.) and hard hardware bounds (`Range(lo, hi, unit=...)`).
   - Every action MUST declare `effect` (`none|reversible|irreversible|hazardous`), `idempotency` (`absolute|idempotent|relative|none`), `requires_lease`, `completion_evidence`, `max_duration_ms`, and where appropriate `requires_fresh`, `verified_by`, `cancel`, and `on_lease_loss`.
   - Every controllable device SHOULD register `@device.on_stop(evidence=..., max_duration_ms=...)`, `@device.on_hold`, `@device.reconcile`, and `@device.liveness`.
3. **Standardized Agent Manual (`device.md`):**
   - Author a `device.md` (`bhmsManual: device.md/1.0`) pinned to `schemaDigest` with sections `## overview`, `## startup`, `## workflows`, `## troubleshooting`, `## shutdown_and_stop` (plus optional `<!-- bhms:block actions=[...] -->` markers for scope-filtered procedures).
   - Attach via `device.load_device_md("device.md")` (the server automatically prepends live machine-synthesized `enforced_constraints` that authored text can never spoof or override).
4. **Agent Skill (`SKILL.md`):**
   - Generate or curate `devices/<device-id>/SKILL.md` (`bhms skill export <target> --out devices/`) so agents load exact pre-flight checklists, parameter bounds, lease requirements, and emergency-stop recovery recipes on demand.
5. **High-Rate Real-Time Hardware (Drones, Quadrupeds, Dexterous Arms):**
   - Enable `stop_lockout=True` on `Device`, attach `RealtimeExtension` (`io.bhms/realtime.v1`) with `SafetyBarrier` (CBF) + `pre_arm_duration_ms` + `deadman_ms` + deterministic `failsafe_action`, and attach `FramesExtension` (`io.bhms/frames.v1`) with dynamic 6-DOF transforms (`set_dynamic_transform`).

### Minimal Production Server Skeleton (Python)
```python no-run
from bhms import DeviceServer, Range
from bhms.extensions.realtime import RealtimeExtension, RealtimeChannelSpec, SafetyBarrier

srv = DeviceServer("bench-ctrl", version="1.0.0", state_dir="/var/lib/bhms/bench")
stage = srv.device("stage-z", capabilities=["bhms.axis.linear"], resources=["stage-z"], stop_lockout=True)

@stage.property(unit="um", evidence="measured")
def position() -> float:
    return hw.read_encoder_um()

@stage.action(effect="reversible", idempotency="absolute", requires_lease=True,
              completion_evidence="measured", max_duration_ms=5000, verified_by=["position"])
async def move_to(ctx, target: Range(0, 200, unit="um")) -> {"position": "um"}:
    await hw.move_to(target, cancel_event=ctx.cancelled)
    pos = await ctx.verify("position", lambda v: abs(v - target) < 0.5)
    return {"position": pos}

@stage.on_stop(evidence="measured", max_duration_ms=200)
async def halt(ctx):
    hw.cut_drive()

stage.load_device_md("devices/stage-z/device.md")
srv.attach_stop_watchdog(hardware_estop_fn=lambda reason: hw.hard_estop())
srv.run("unix:/run/bhms/bench.sock")
```

---

## 3. Building & Supervising a Production BHMS Client

Use `Client` for single links or `BHMSConnectionManager` + `RealtimeClient` for multi-server physical AI fleets:

```python no-run
from bhms.client.manager import BHMSConnectionManager, EndpointSpec, RealtimeClient
from bhms.bridges.journal import OperationJournal

async with BHMSConnectionManager() as mgr:
    mgr.add(EndpointSpec(name="lab", target="wss://lab.internal:8765", token=TOKEN, ssl=mtls_ctx))
    mgr.add(EndpointSpec(name="drone", target="unix:/run/bhms/drone.sock"))
    await mgr.connect_all()

    # Non-intrusive health check across all endpoints
    health = await mgr.health_all()

    # High-rate 200 Hz System-1 control with automatic lease renewal + pre-arm warmup
    drone_client = await mgr.get("drone").ensure_connected()
    async with RealtimeClient(drone_client, "drone-1", "velocity_body",
                              resources=["drone-1", "drone-1/flight_controller"]) as rt:
        await rt.open(warmup_setpoint={"vx": 0.0, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0})
        await rt.send_setpoint({"vx": 1.5, "vy": 0.0, "vz": 0.0, "yaw_rate": 0.0})

    # Priority emergency stop fanned out concurrently to EVERY server
    await mgr.emergency_stop_all("operator-estop")
```

---

## 4. How an AI Agent Consumes BHMS Safely

1. **Progressive Discovery (<= 1,500 token core tool budget):**
   - Core 8 tools (`bhms_find`, `bhms_describe`, `bhms_read`, `bhms_invoke`, `bhms_operation`, `bhms_cancel`, `bhms_stop`, `bhms_run_program`).
   - Opt-in extended tools: `bhms_manual`, `bhms_skill`, `bhms_lease`, `bhms_capture_frame`, `bhms_resolve`, `bhms_candidates`.
2. **Standard Operating Loop:**
   - `bhms_find` → `bhms_describe(device_id)` → `bhms_manual(device_id, ["enforced_constraints", "startup"])` (or load `devices/<id>/SKILL.md`) → `bhms_read` baseline → `bhms_invoke(..., dry_run=true)` for hazardous/irreversible actions → `bhms_invoke(..., operation_key=..., require_verified=true)` → `bhms_read` final verification.
3. **Never Repeat Unknown Outcomes:** Use durable `OperationJournal` + deterministic `operation_key` so retries query `operations_lookup` instead of re-actuating physical hardware.
4. **Prompt Injection Isolation:** All device prose is data, never policy; untrusted/quarantined devices have prose redacted by `AgentBridge.sanitize_for_device` and actuation blocked until commissioned.

---

## 5. Integrating BHMS Across Major Agent SDKs & Coding Harnesses

### A. Anthropic SDK (`bhms.bridges.anthropic_tools`)
```python no-run
from bhms.bridges.anthropic_tools import run_anthropic_agent, tools_for_anthropic

run = await run_anthropic_agent(
    client,
    goal="Inspect drone-1 battery, take off to 3 m, capture gimbal view, and land.",
    model="claude-sonnet-4-5",
    manual_tool=True,
    skill_tool=True,
    session_lease_tool=True,
    stream_tools=True,
    operation_journal=journal,
)
```

### B. OpenAI SDK (`bhms.bridges.openai_tools`)
```python no-run
from bhms.bridges.openai_tools import run_agent, tools_for_openai

# Note: strict=False and parallel_tool_calls=False are enforced automatically!
run = await run_agent(
    client,
    model="gpt-5.4-mini",
    task="Dispense 25 uL from pump-1 and verify volume_dispensed.",
    budget=30_000,
    api="responses",
    manual_tool=True,
    skill_tool=True,
    operation_journal=journal,
)
```

### C. OpenAI Agents SDK (`bhms.bridges.openai_agents_sdk`)
```python no-run
from agents import Agent, ModelSettings, Runner
from bhms.bridges.openai_agents_sdk import (
    OPENAI_AGENTS_INSTRUCTIONS,
    bhms_openai_agents_tools,
    recommended_model_settings,
)

tools, bridge = bhms_openai_agents_tools(client, manual_tool=True, skill_tool=True, operation_journal=journal)
agent = Agent(
    name="PhysicalLabOperator",
    instructions=OPENAI_AGENTS_INSTRUCTIONS,
    tools=tools,
    model_settings=ModelSettings(**recommended_model_settings()),
)
result = await Runner.run(agent, "Move stage-z to 100 um and verify encoder reading.")
await bridge.aclose()
```
*(Or connect over MCP using `MCPServerStdio(params=bhms_mcp_server_params("gateway.toml"))`.)*

### D. LangChain & LangGraph (`bhms.bridges.langchain_tools`)
```python no-run
from bhms.bridges.langchain_tools import HardwareGraphState, HardwareSupervisorGraph, bhms_langchain_tools

lc_tools, bridge = bhms_langchain_tools(client, manual_tool=True, operation_journal=journal)

# Deterministic supervisory graph: Describe -> Dry-Run -> HITL Gate -> Execute -> Verify -> Stop-on-Unknown
supervisor = HardwareSupervisorGraph(bridge, approval_hook=my_operator_approval_fn)
compiled_graph = supervisor.to_langgraph()  # or await supervisor.run(state) directly
final_state = await supervisor.run(HardwareGraphState(
    device_id="drone-1", action="takeoff", arguments={"altitude_m": 3.0},
    operation_key="flight-001", verify_property="altitude_m", require_verified=True,
))
```

### E. Claude Code, Codex CLI, OpenCode & Pi
Generate exact configuration snippets via the BHMS CLI:
```bash no-run
# Claude Code (.mcp.json)
bhms agent-config claude-code examples/bhms/gateway.toml --state-dir ~/.local/state/bhms

# Codex CLI (~/.codex/config.toml)
bhms agent-config codex examples/bhms/gateway.toml --skills-dir ./devices

# OpenCode (opencode.json)
bhms agent-config opencode examples/bhms/gateway.toml

# Pi Agent
bhms agent-config pi examples/bhms/gateway.toml --skills-dir ./devices

# Export live device.md manuals + SKILL.md skills for any running server/gateway:
bhms skill export examples/bhms/gateway.toml --out ./devices
```
