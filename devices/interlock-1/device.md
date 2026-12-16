---
bhmsManual: device.md/1.0
deviceId: interlock-1
title: "I2C MCP23017 Safety Interlock (interlock-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [io.bhms.safety.v1]
resources: [interlock-1/bus]
ttlMs: 60000
cacheScope: private
---

# I2C MCP23017 Safety Interlock (`interlock-1`)

## overview
`interlock-1` is the hardware-backed I2C safety interlock monitor and laser shutter relay controller built on a Microchip MCP23017 16-bit GPIO expander (`examples/bhms/autonomous_fab/fab_cell.py`, with an extended power-bus telemetry variant in `examples/bhms/hifi_lab/hifi_cell.py`). Behind the Gateway (`autonomous-perovskite-fab` or `hifi-physical-ai-cell`), it is mounted as `lab/interlock-1`.

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.safety.v1`
- **Exclusive Resources:** `interlock-1/bus`
- **Hardware Architecture (`i2c-1` serialized bus):**
  - **MCP23017 GPIO Expander at `0x20`:**
    - `GPIOA` (`0x12`, hardware interlock inputs): bit 0 `BIT_DOOR_CLOSED` (`0x01`), bit 1 `BIT_KEYSWITCH_ARMED` (`0x02`), bit 2 `BIT_LEAK_FAULT` (`0x04`, active high = fault), bit 3 `BIT_ESTOP_HEALTHY` (`0x08`), and (in the HiFi Lab variant) bit 4 `BIT_EXTRACTOR_OK` (`0x10`).
    - `OLATB` (`0x15`, safety relay outputs): bit 0 `OUT_LASER_SHUTTER` (`0x01`) controls the physical laser beam shutter relay.
  - **HiFi Lab Extended Telemetry (`hifi_cell.py` variant, tag `simulator`):** Additionally reads bus rail voltage (`reg 0x02`) and load current (`reg 0x04`) from the TI INA219 monitor at I2C address `0x40` and exposes individual interlock input flags.
- **Safety Coupling:** `lab/laser-1` independently checks live MCP23017 `GPIOA` interlock bits prior to any emission, and `arm_laser_shutter(open_shutter=true)` refuses to open the shutter whenever any interlock line is unsafe.

### Observable Properties
All properties are `observable: true` with `readEffect: "none"` and require no lease.

- **Core properties (Autonomous Fab `fab_cell.py`, `evidence=measured`; also on HiFi Lab, `evidence=simulated`):**
  - `safe_for_laser` (`boolean`): Composite live MCP23017 `GPIOA` safety evaluation (`door_closed && keyswitch_armed && !leak_fault && estop_healthy`, plus `&& extractor_ok` on HiFi Lab).
  - `door_closed` (`boolean`): Enclosure door switch state (`GPIOA` bit 0, `BIT_DOOR_CLOSED`).
- **Extended properties (HiFi Lab `hifi_cell.py` variant only, `evidence=simulated`):**
  - `keyswitch_armed` (`boolean`): Laser keyswitch input (`GPIOA` bit 1).
  - `leak_detected` (`boolean`): Fluidics leak fault input (`GPIOA` bit 2; `true` = fault).
  - `estop_healthy` (`boolean`): Hardware E-stop loop status (`GPIOA` bit 3).
  - `rail_voltage_v` (`V`, `number`): 24 V bus rail voltage via I2C INA219 (`0x40`, reg `0x02`).
  - `rail_current_ma` (`mA`, `number`): 24 V bus rail current via I2C INA219 (`0x40`, reg `0x04`).

## startup
1. Call `bhms_describe` on `interlock-1` (or `lab/interlock-1` behind Gateway) to confirm the live `digest` and which diagnostic properties are exposed.
2. Read `enforced_constraints` via `bhms_manual(device_id="interlock-1", sections=["enforced_constraints"])` to verify principal scopes (`invoke:lab/interlock-1/*`) and lease requirements.
3. Call `bhms_read` on `["safe_for_laser", "door_closed"]` (plus `keyswitch_armed`, `leak_detected`, `estop_healthy`, `rail_voltage_v`, `rail_current_ma` when present) and confirm `quality == "valid"`.
4. Acquire a lease on `["interlock-1/bus"]` (or rely on per-operation lease acquisition via `bhms_invoke`) before toggling the laser shutter.
5. Run `dryRun: true` preflight before opening the shutter if verifying scopes and leases without energizing `OLATB`.

## workflows

### Laser Shutter Control
<!-- bhms:block actions=[arm_laser_shutter] -->
- `arm_laser_shutter(open_shutter=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=true`, `resources=["interlock-1/bus"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=2000`).
- Required parameter: `open_shutter` (`boolean` — `true` sets `OLATB` bit 0 `OUT_LASER_SHUTTER`, `false` clears it).
- Returns `{shutter_open (boolean), safe_for_laser (boolean)}`.
- **Safe laser-window pattern:**
  1. Read `safe_for_laser` and `door_closed` via `bhms_read`. Only proceed when both are `true`.
  2. Call `arm_laser_shutter(open_shutter=true)` immediately before authorized `lab/laser-1` pulse firing; confirm `shutter_open == true && safe_for_laser == true`.
  3. Immediately after laser pulsing completes — or immediately upon any fault or abnormal reading — call `arm_laser_shutter(open_shutter=false)` and confirm `shutter_open == false`.
- **Hard Rule:** Never attempt to bypass an open interlock. Closing (`open_shutter=false`) is always allowed even when `safe_for_laser == false`.
<!-- /bhms:block -->

## troubleshooting
- **`DEVICE_FAULT` (`effect="none"` / `mayHaveActed=false`) on Shutter Open:** MCP23017 `GPIOA` interlock lines are unsafe (e.g., enclosure door open, E-stop tripped, keyswitch disarmed, leak detected, or extractor fault). The shutter relay was NOT energized. Read `door_closed` and `safe_for_laser` (plus extended flags if present), command `arm_laser_shutter(open_shutter=false)` to ensure the shutter remains closed, abort laser plans, and alert a human operator.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED`:** Another client holds `interlock-1/bus`. Wait for release or coordinate leases cleanly before toggling the shutter.
- **`STALE` / `DEVICE_UNAVAILABLE` / I2C NACK:** Re-describe via `bhms_describe`, check `lab-srv` upstream health, and re-read `safe_for_laser` via `bhms_read`. Never assume the interlock is safe when telemetry is stale or unavailable.
- **`INVALID_ARGUMENT`:** Ensure `open_shutter` is passed as a strict JSON boolean (`true` or `false`).
- **Unknown Operation Outcome (`state == "unknown"`):** Query `bhms_operation(operation_key=...)` and verify interlock/shutter state (`bhms_read` on `interlock-1`, and `shutter_open` on `lab/laser-1` if available); if in doubt, issue `arm_laser_shutter(open_shutter=false)` (idempotent safe close).

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence: "none"`, `stopMaxDurationMs: n/a`) — calling `bhms_stop` cancels queued/in-flight operations and revokes leases on `interlock-1/bus`, but does **not** automatically invoke a hardware shutter-close handler.
- **On Disconnect:** `unknown` — losing the client connection does not guarantee automatic shutter closure; always close the shutter explicitly before disconnecting.
- **Stop Lockout:** `false` — no protocol-level lockout latch is set by `bhms_stop` (physical safety remains enforced by the live MCP23017 `GPIOA` interlock lines).
- **Safe Shutdown Sequence:**
  1. Invoke `arm_laser_shutter(open_shutter=false)` and verify `shutter_open == false`.
  2. Read `safe_for_laser` and `door_closed` via `bhms_read` to log final safety status.
  3. Release any held leases on `interlock-1/bus`.
