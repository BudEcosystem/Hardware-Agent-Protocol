# BHMS-Universal IO & Bus Bridge — Agent Manual

## overview
`bhms-universal-1` is a real-time BHMS-Compact v3 microcontroller I/O and digital bus bridge. It lets you probe attached digital peripherals (`i2c_scan`, `i2c_xfer`, `spi_xfer`), read inputs (`digital_read_mask`, `analog_read_ch`), and safely drive GPIO, PWM, and RC servo outputs without reflashing the microcontroller.

## startup
1. Read `safe_tripped` to confirm outputs are not latched in fail-safe mode.
2. Run `i2c_scan(bus=0)` first — this is a safe, read-only 7-bit bus scan returning a 16-byte bitmask of all ACKing I2C addresses (`0x08..0x77`).
3. NEVER drive an unknown GPIO pin with `pin_configure(mode=2)` or `digital_write` without first verifying the wiring with the user (via Elicitation) to avoid electrical shorts or unintended relay actuation.

## workflows
- **Discover I2C modules:** Call `i2c_scan(bus=0)`, decode set bits, then query `WHO_AM_I` registers via `i2c_xfer` or let the Gateway mount semantic virtual devices (e.g., SHT31 `0x44`, INA219 `0x40`, SSD1306 `0x3C`).
- **Safe relay/GPIO control:** Call `pin_configure(pin=N, mode=2, safe_level=0)` first so STOP/HOLD always returns the pin to `0`, then toggle with `digital_write(pin=N, level=true|false)`.
- **Hard real-time escalation:** If a task requires >50 Hz closed-loop PID, stepper ramping, or standalone headless operation, switch to `io.bhms.provisioning.v1` to synthesize, simulate, and flash dedicated firmware.

## troubleshooting
- `PRECONDITION` on `pin_configure` / `digital_write`: The pin is reserved (e.g., UART TX/RX pins 0–1) and cannot be modified.
- `DEVICE_FAULT` (fault 7) on `i2c_xfer`: I2C NACK — verify device address with `i2c_scan` and wiring pullups.
- `INHIBITED` on output actions: `safe_tripped=true` from a prior STOP or HOLD. Verify hardware safety, then invoke `stop_unlatch(token=1)`.

## shutdown_and_stop
- Normal shutdown: Set all active output pins back to their safe levels via `digital_write` or `pwm_write(..., duty=0)`.
- STOP and HOLD latch `safe_tripped=true` and request the configured digital output levels and zero PWM duty. The controller reports driver success. The latch alone cannot establish pin voltage, servo position or the state of equipment on a bus.
- A failed write leaves the latch set and the outcome unconfirmed. Check the outputs independently before unlatching.
