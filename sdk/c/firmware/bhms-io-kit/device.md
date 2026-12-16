---
bhmsManual: device.md/1.0
deviceId: bhms-universal-1
title: "BHMS Universal IO & Bus Bridge (bhms-universal-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.io.gpio, bhms.io.pwm, bhms.io.adc, bhms.io.i2c, bhms.io.spi]
resources: [io/pins, io/i2c, io/spi]
ttlMs: 60000
cacheScope: private
---

# BHMS Universal IO & Bus Bridge (`bhms-universal-1`)

## overview
`bhms-universal-1` is a real-time BHMS-Compact v3 microcontroller I/O and digital bus bridge (`bhms-io-kit`) exposing GPIO, safe pin-mux configuration, PWM, RC servo pulses, ADC reads, I2C scanning/transfers, SPI transfers, and a controller-side STOP/HOLD fail-safe latch (`safe_tripped`) without reflashing the MCU.

- **Device Kind:** `native`
- **Capabilities:** `bhms.io.gpio`, `bhms.io.pwm`, `bhms.io.adc`, `bhms.io.i2c`, `bhms.io.spi`
- **Exclusive Resources:** `io/pins` (GPIO/PWM/servo/unlatch), `io/i2c` (I2C transactions), `io/spi` (SPI transactions)
- **Tags:** `io-kit`, `universal`, `compact-v3`, `arduino`, `mcu`

### Properties (All `observable=true`, `readEffect=none`)
- `digital_in_0` (`boolean`, `measured`): Digital input state of channel 0.
- `analog_in_0` (`1`, integer `[0..65535]`, `measured`): Raw ADC count of channel 0.
- `safe_tripped` (`boolean`, `reported`): Controller latch set by `STOP` or `HOLD` until `stop_unlatch`. The latch does not measure physical pin voltages.
- `gpio_mask_0` (`1`, integer `[0..4294967295]`, `measured`): 32-bit bitmask of GPIO pins `0..31` digital levels.

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="bhms-universal-1", sections=["enforced_constraints"])` and `bhms_describe(device_id="bhms-universal-1")` to verify scopes, reserved pins, and narrowed bounds.
2. Read baseline properties via `bhms_read(device_id="bhms-universal-1", properties=["safe_tripped", "gpio_mask_0", "digital_in_0", "analog_in_0"])`. Confirm `safe_tripped == false` before calling output or bus-write actions.
3. Run `i2c_scan(bus=0)` (read-only, no lease required) to discover attached 7-bit I2C peripherals (`0x08..0x77`).
4. **Wiring safety check:** NEVER configure or drive an unknown GPIO pin (`pin_configure(mode=2|3|4)`, `digital_write`, `pwm_write`, `servo_write`) without confirming physical wiring with the operator to prevent electrical shorts or unintended relay actuation.
5. Acquire only the needed exclusive leases (`io/pins`, `io/i2c`, or `io/spi`) and run `dry_run: true` preflight before actuating outputs or writing bus peripherals.

## workflows
### Passive Input & Bus Discovery (No Lease Required)
<!-- bhms:block actions=[digital_read_mask,analog_read_ch,i2c_scan] -->
- **Digital bank read (`digital_read_mask`):** Pass `bank=0` (pins `0..31`) or `bank=1` (pins `32..63`) to read a 32-bit measured level mask (`effect=none`, `completionEvidence=measured`).
- **ADC read (`analog_read_ch`):** Pass `channel` in `[0..15]` to read the raw 16-bit ADC count (`effect=none`, `completionEvidence=measured`).
- **I2C discovery (`i2c_scan`):** Pass `bus` in `[0..3]`. Returns a base64-encoded 16-byte bitmask of ACKing 7-bit addresses (`0x08..0x77`) so you can inspect `WHO_AM_I` registers or let the Gateway mount semantic virtual devices (e.g., SHT31 `0x44`, INA219 `0x40`, SSD1306 `0x3C`).
<!-- /bhms:block -->

### Safe GPIO, PWM & RC Servo Output (`io/pins`)
<!-- bhms:block actions=[pin_configure,digital_write,pwm_write,servo_write] -->
1. Always call `pin_configure(pin=N, mode=M, safe_level=S)` **first** so the controller records the mandatory fail-safe level (`0` or `1`) applied on `STOP` or `HOLD` (`mode`: `0`=INPUT, `1`=INPUT_PULLUP, `2`=OUTPUT, `3`=PWM, `4`=SERVO). When `mode=2`, the pin is immediately driven to `safe_level`.
2. Drive digital outputs via `digital_write(pin=N, level=true|false)` (`completionEvidence=reported`), PWM via `pwm_write(pin=N, duty=[0..65535])`, or RC servos via `servo_write(pin=N, pulse_us=[500..2500])` (`us`).
3. Verify external physical effect independently (e.g., via `gpio_mask_0`, `digital_read_mask`, `analog_read_ch`, or an external sensor) because output writes report driver success without electrical readback.
4. For hard real-time loops (`> 50 Hz` closed-loop PID, stepper ramping, or standalone headless operation), escalate to dedicated firmware via `io.bhms.provisioning.v1`.
<!-- /bhms:block -->

### I2C & SPI Bus Transactions (`io/i2c`, `io/spi`)
<!-- bhms:block actions=[i2c_xfer,spi_xfer] -->
- **I2C transfer (`i2c_xfer`):** Requires lease on `io/i2c`. Pass `bus` (`[0..3]`), 7-bit `addr` (`[8..119]`, `0x08..0x77`), base64 `tx` bytes, and `rx_len` (`[0..64]`). Returns base64 `rx` (`completionEvidence=measured`). Note `idempotency=relative` — bus writes/reads can advance peripheral state or FIFOs.
- **SPI transfer (`spi_xfer`):** Requires lease on `io/spi`. Pass `bus` (`[0..3]`), non-reserved `cs_pin` (`[0..63]`), `mode` (`[0..3]`), `clk_khz` (`[10..20000] kHz`), and base64 `tx` (max 64 bytes). Returns full-duplex base64 `rx` (`completionEvidence=measured`, `idempotency=relative`).
<!-- /bhms:block -->

## troubleshooting
- **`INHIBITED` on output or bus-transfer actions:** `safe_tripped == true` from a prior `STOP` or `HOLD` (or HAL backend unavailable). Confirm physical wiring and outputs are safe, inspect pin states independently, then clear via `stop_unlatch(token=1)`.
- **`PRECONDITION` on `pin_configure`, `digital_write`, `pwm_write`, or `servo_write`:** Pin is reserved by the MCU (e.g., UART TX/RX pins `0..1`, `detail=pin`) or `mode > 4`. Select a non-reserved GPIO pin.
- **`OUT_OF_RANGE` on `i2c_xfer` / `spi_xfer`:** `rx_len > 64`, `tx` length `> 64` bytes, `addr` outside `[8..119]`, `clk_khz` outside `[10..20000]`, or `cs_pin` is reserved.
- **Device faults (`DEVICE_FAULT`):**
  - Fault `1`: `digital_write` HAL pin-mode or write failure.
  - Fault `2`: `pwm_write` HAL failure.
  - Fault `3`: `pin_configure` HAL pin-mode or initial safe-level write failure.
  - Fault `4`: `analog_read_ch` ADC HAL failure.
  - Fault `5`: `servo_write` HAL failure.
  - Fault `6`: `i2c_scan` HAL bus error.
  - Fault `7`: `i2c_xfer` NACK or bus error — verify address with `i2c_scan`, power, and I2C pull-up resistors.
  - Fault `8`: `spi_xfer` HAL failure — verify CS pin, SPI mode (`0..3`), and clock rate (`clk_khz`).
- **`UNSUPPORTED`:** Underlying board HAL does not implement the requested peripheral (e.g., servo/ADC/I2C/SPI callback unset).
- **`STALE` / `LEASE_CONFLICT` / `DEVICE_UNAVAILABLE` / `unknown` outcome:** Re-describe on `STALE`; inspect leases on `io/pins`, `io/i2c`, or `io/spi` on `LEASE_CONFLICT`; check MCU serial/transport link on `DEVICE_UNAVAILABLE`. Because `i2c_xfer` and `spi_xfer` have `idempotency=relative`, NEVER blindly re-invoke on an `unknown` outcome — check `bhms_operation(operation_key=...)` and read device/peripheral state first.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence=reported`, `stopMaxDurationMs=200`).
- **On Disconnect:** `unknown` (transport drop does not guarantee outputs revert unless the controller triggers HOLD/STOP).
- **Stop Lockout:** Protocol `stopLockout=false`, while firmware latches **`safe_tripped=true`** on both `STOP` and `HOLD` (`io/pins` resource mask) until explicit `stop_unlatch`.
- **STOP / HOLD Physical Effect:** Applies each configured `OUTPUT` pin's `safe_level`, sets all `PWM` pins to duty `0`, and invokes board `safe_all`. Because HAL writes return driver status without electrical readback, if any write fails the stop returns `initiated` with `evidence=none` while leaving `safe_tripped=true` — independently inspect pin voltages, servo positions, and bus-attached peripherals before unlatching.
- **Normal Shutdown Sequence:**
<!-- bhms:block actions=[digital_write,pwm_write] -->
  1. Return active digital outputs to their safe levels via `digital_write` and set active PWM channels to `duty=0` via `pwm_write`.
  2. Read `gpio_mask_0` / `digital_read_mask` to inspect pin states, then release leases on `io/pins`, `io/i2c`, and `io/spi`.
<!-- /bhms:block -->

## recovery_and_rearm
<!-- bhms:block actions=[stop_unlatch] -->
After any `STOP` or `HOLD` (`safe_tripped == true`):
1. Independently verify physical pin states, connected relays, servos, and I2C/SPI peripherals are safe.
2. Acquire a lease on `["io/pins"]`.
3. Call `stop_unlatch(token=1)` (`token` in `[0..255]`) to clear `safe_tripped`, `hold_active`, and endpoint inhibit.
4. Read `safe_tripped` to confirm `false` before resuming writes.
<!-- /bhms:block -->
