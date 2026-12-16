---
bhmsManual: device.md/1.0
deviceId: tool-dock-1
title: "Arm Magnetic Tool-Changer Rack (tool-dock-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [io.bhms.tool-rack.v1]
resources: [tool-dock-1/bay]
ttlMs: 60000
cacheScope: private
---

# Arm Magnetic Tool-Changer Rack (`tool-dock-1`)

## overview
`tool-dock-1` is the automatic magnetic/pneumatic tool-changer rack serving `arm/bhms-arm` in the Autonomous Perovskite Fab Cell (`examples/bhms/autonomous_fab/fab_cell.py`). Behind the Gateway (`autonomous-perovskite-fab`), it is mounted as `lab/tool-dock-1`.

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.tool-rack.v1`
- **Exclusive Resources:** `tool-dock-1/bay`
- **Hardware & Firmware Coupling:**
  - Mating a tool engages its resistor-encoded ID into `arm/bhms-arm` (`sim_arm` firmware control FIFO `tool <ohm>` or `tool none`) and waits `100 ms` (`80 ms` when undocking `"none"`) so the C firmware ADC debounce settles cleanly.
  - **Tool-ID Resistance Table:**
    - `gripper`: `1000.0 Ohm` — wafer pick/place at `wafer_transfer`.
    - `knob_turner`: `3300.0 Ohm` — rotary dials (`n2_valve`, `lamp_dimmer`, `spin_dial`, `nd_wheel`).
    - `button_presser`: `10000.0 Ohm` — pushbuttons and toggle sliders (`polarizer_slider`, `spin_start`, `probe_clamp`).
    - `none`: `0.0 Ohm` — undocks the active tool.
  - **Dock Station Pose (`station_map_json["tool_dock"]` on `lab/cell-cam-1`):** `base_yaw=0.0`, `shoulder_pitch=10.0`, `elbow_pitch=20.0`, `wrist_pitch=0.0`, `wrist_roll=0.0` (`deg`).
- **Topology:** `tool-dock-1/bay` is not listed in `exclusiveWith`, so mating can be coordinated alongside `arm/bhms-arm` without lease deadlock; release `arm/bhms-arm/joints` before moving `lab/microscope-1/stage` or firing `lab/laser-1`.

### Observable Properties
- `docked_tool` (`string`, `evidence=measured`, `readEffect=none`, `observable=true`, no lease required): Name of the tool currently mated in the dock (`"none"`, `"gripper"`, `"knob_turner"`, or `"button_presser"`). Starts as `"none"`.

## startup
1. Call `bhms_describe` on `tool-dock-1` (or `lab/tool-dock-1` behind Gateway) to confirm the live schema `digest` and exact `tool_name` enum.
2. Read `enforced_constraints` via `bhms_manual(device_id="tool-dock-1", sections=["enforced_constraints"])` to confirm scopes (`invoke:lab/tool-dock-1/*`) and lease requirements.
3. Call `bhms_read` on `["docked_tool"]` to inspect the currently mated tool (`quality == "valid"`).
4. Acquire a lease on `["tool-dock-1/bay"]` (or rely on per-operation lease acquisition during `bhms_invoke`).
5. Optionally run `dryRun: true` preflight before mating a tool to verify the tool enum and lease availability with zero physical effect.

## workflows

### Mating & Undocking Tools with `arm/bhms-arm`
<!-- bhms:block actions=[mate_tool] -->
- `mate_tool(tool_name=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=true`, `resources=["tool-dock-1/bay"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=2500`).
- Required parameter: `tool_name` in `["gripper", "knob_turner", "button_presser", "none"]`.
- Returns `{tool_name (string), tool_id_ohm (Ohm), station (string)}`.
- **Recommended 2-step tool-change sequence:**
  1. Ensure `arm/bhms-arm` is enabled (`arm/bhms-arm/enable`) and moved to the `tool_dock` pose from `lab/cell-cam-1/station_map_json` (if swapping from a previously mounted tool, call `arm/bhms-arm/tool_unmount` first).
  2. Call `mate_tool(tool_name="knob_turner")` (or `"gripper"` / `"button_presser"`), wait for completion (`tool_id_ohm` confirms resistor detection after the `100 ms` ADC settle window), then call `arm/bhms-arm/tool_mount` so the arm registers the new tool ID and resets its multi-turn spindle angle (`knob_angle_deg = 0.0 deg`).
  3. To undock cleanly, call `arm/bhms-arm/tool_unmount` followed by `mate_tool(tool_name="none")` (`tool_id_ohm == 0.0`).
<!-- /bhms:block -->

## troubleshooting
- **`INVALID_ARGUMENT` / `OUT_OF_RANGE`:** `tool_name` must strictly match one of `"gripper"`, `"knob_turner"`, `"button_presser"`, or `"none"`.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED`:** Another client holds `tool-dock-1/bay`. Check active leases, wait for release, and acquire cleanly before retrying.
- **Arm Rejects Tool Action After `mate_tool`:** Calling `mate_tool` only couples the physical resistor ID on the dock; you must also call `arm/bhms-arm/tool_mount` so the arm firmware latches the detected tool ID. Verify `docked_tool` via `bhms_read` and cross-check `arm/bhms-arm` tool telemetry.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe via `bhms_describe`, confirm `lab-srv` (and `arm` subprocess FIFO when enabled) is healthy, and re-read `docked_tool`.
- **Unknown Operation Outcome (`state == "unknown"`):** Query `bhms_operation(operation_key=...)` and read `docked_tool` via `bhms_read` to confirm which tool is physically seated before re-invoking.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence: "none"`, `stopMaxDurationMs: n/a`) — calling `bhms_stop` cancels queued/in-flight operations and revokes active leases on `tool-dock-1/bay`.
- **On Disconnect:** `unknown` — disconnecting leaves whichever tool is currently mated in place.
- **Stop Lockout:** `false` — no post-stop protocol latch is applied.
- **Safe Shutdown Sequence:**
  1. Ensure `arm/bhms-arm` has completed any active knob/button/grip task and unmounted the tool (`arm/bhms-arm/tool_unmount`).
  2. Optionally call `mate_tool(tool_name="none")` to return the bay to an undocked state and verify `docked_tool == "none"` via `bhms_read`.
  3. Release any held leases on `tool-dock-1/bay`.
