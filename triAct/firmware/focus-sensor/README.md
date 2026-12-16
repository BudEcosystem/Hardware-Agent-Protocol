# Independent USB focus reference

This reader pulses the Vishay TCST2202 fork on a separate, USB-powered Raspberry Pi Pico and measures its electrical response. Each observation binds a fresh 128-bit caller challenge to the individual board, boot, acquisition sequence, device clock and commissioned scope/mount. It has an LED drive, four ADC inputs and a separate three-wire park switch on GP3–5. The microscope hub retains both independent supervised NC endpoints and its physical stop/arm latches. [Gemko attachment and optical edge](../../design/focus-reference/README.md) · [Hookup netlist](wiring.csv) · [Pico build evidence](review/release.json)

## Four-wire head and diagnostics

Fit the 10 kΩ end-of-line resistor **at the optical head**, from phototransistor collector to emitter. Use a distinct four-conductor harness for LED A/K and phototransistor C/E. Keep the reader return separate from the microscope’s motion power and supervised loop wiring. The sidecar uses the Pico’s USB supply and local 3V3. The fork is a 950 nm through-beam device. Confirm the package polarity against its drawing. [Vishay TCST2202 and pin designation, pp. 1 and 5](https://www.vishay.com/docs/81147/tcst2103.pdf) · [Raspberry Pi Pico system and ADC wiring](https://datasheets.raspberrypi.com/pico/pico-datasheet.pdf)

| Signal | Reader hookup | Quantity observed |
|---|---|---|
| LED A | 3V3 through 100 Ω, 1%. ADC2/GP28 through 1 kΩ | LED anode relative to reader ground |
| LED K | AO3400A drain. Source returns through 27 Ω, 1%. ADC1/GP27 through 1 kΩ senses the source | Actual LED current and inferred forward drop |
| Emitter gate | GP2 via 100 Ω, 100 kΩ gate pulldown | Active for one short ON conversion phase |
| Receiver C | 4.7 kΩ, 1% pull-up to 3V3. ADC0/GP26 via 1 kΩ | Bright photocurrent, dark level and far-end 10 kΩ continuity |
| Receiver E | Reader return | Optical receiver reference |
| Power | Original Pico’s onboard VSYS/3 divider to ADC3/GP29 | USB supply estimate relative to the Pico ADC reference |

Three 1 nF capacitors from the external ADC inputs to AGND filter the harness. The 100 Ω and 27 Ω series path gives approximately 16 mA for a 1.25 V LED drop at 3.3 V. The AO3400A specifies on-resistance at 2.5 V gate drive. Wire the ADC shunt drain/source orientation and gate pulldown explicitly. [MOSFET data](https://www.aosmd.com/sites/default/files/res/datasheets/AO3400A.pdf)

Each request waits for the inter-sample quiet interval, then records OFF, ON, OFF with 500 µs settling before each acquisition. Each ADC channel discards the first conversion after switching, settles for 8 µs and averages sixteen conversions. The LED returns to OFF before USB transmission. The 100 ms hardware watchdog and external gate pulldown return it to the off state on a stalled/reset controller. These are measurement circuit functions.

The host checks the 12-bit range, VSYS ratio, both dark collector levels, LED-off anode and shunt, dark return stability, LED-on current, anode-minus-shunt forward voltage, agreement with the 100 Ω feed current, and optical polarity. The current acceptance window is 9–23 mA, the forward-voltage window 0.82–1.68 V. A disconnected EOL leads high, a shorted collector leads low. A broken or bypassed LED fails its current/forward-voltage challenge. Healthy optical darkness can also result from an obstructed head or a failed receiver behind an intact EOL. Commission both states and require a clear–blocked–clear sequence and the final one-direction crossing. Evaluate actual resistor tolerances, ADC offset/reference, cable settling, ambient IR, dirt, switch interference, temperature, and optical contrast at the installed head. No physical circuit, noise, latency or stopping distance was measured.

## Commission and read

Use Linux and the repository Python SDK. Select the explicit tty and match the board UID to its USB serial, written in lowercase hexadecimal. Use an unused output pathname for each record. With motion energy isolated, place the installed flag first fully out of the beam, then fully across it.

```sh
reader=triAct.firmware.focus-sensor
tty=/dev/serial/by-id/REPLACE_WITH_SELECTED_USB_DEVICE
uid=REPLACE_WITH_16_LOWERCASE_HEX
python -m "$reader" raw --tty "$tty" --uid "$uid"
python -m "$reader" record --tty "$tty" --uid "$uid" --scope gemko-01 --mount clamp-v1 --state clear --out clear.json
python -m "$reader" record --tty "$tty" --uid "$uid" --scope gemko-01 --mount clamp-v1 --state blocked --out blocked.json
python -m "$reader" commission --clear clear.json --blocked blocked.json --valid-hours 24 --out witness-profile.json
python -m "$reader" observe --tty "$tty" --uid "$uid" --profile witness-profile.json
python -m "$reader" serve --tty "$tty" --uid "$uid" --profile witness-profile.json --state-dir ./witness-state --transport unix:/tmp/gemko-focus.sock
```

Each level record contains nine challenge-bound electrical observations. Commissioning requires stable levels and a clear-minus-blocked contrast of at least 400 counts. The files must be sampled within the preceding 15 minutes in the same device boot and must identify the same instrument, mount and board. The profile binds both captured files by SHA-256 and expires after the requested time, at most 30 days. Recommission after an optical-head or clamp change. An operator-supplied mount revision identifies the physical assembly; the reader cannot independently know a clamp moved. Handle the local profiles and sockets as trusted commissioning material.

## BHMS and freshness

The BHMS device ID is `focus-home`. The `observe_park` action also returns `contact_phases` and `park_state`. The `transport_source` property distinguishes a matched kernel USB descriptor from a local PTY fixture. Read properties `sensor_uid`, `service_epoch` or `last_health` for diagnostics. Invoke `observe` with `{"challenge":"<32 lowercase hex>"}` for fresh evidence. Give each intended new observation a new challenge and operation key. A retry using the same key returns the historical result. Inspect and consume the returned observation at the instant of the control decision.

| Return fields | Interpretation |
|---|---|
| `uid, boot, sequence, reader_epoch` | Hardware identity, random 64-bit boot, strictly consecutive device sample sequence within the live USB session, random service incarnation |
| `scope_id, mount_id, calibration_id` | Instrument and mount revision supplied during commissioning, plus its canonical profile hash |
| `challenge, host_boot_id` | Exact requesting nonce and acquiring Linux boot |
| `issued_monotonic_ns, received_monotonic_ns, valid_until_monotonic_ns` | Same-host monotonic time. Validity ends 120 ms after the request began; the complete transfer consumes part of that budget |
| `device_start_us, device_end_us` | Device monotonic acquisition clock, fenced across boots |
| `sample_phases, contrast_counts` | Three rows of collector, shunt, anode, VSYS/3. Contrast is the mean of the two OFF collector counts minus the ON count |
| `health, state, normalized_shadow` | Electrical diagnostics, `clear` ≤0.10, `blocked` ≥0.90, `edge` between them. Invalid and uncalibrated samples have a null shadow |

Read the initial device boot and service incarnation during a fresh authorized session. Bind those values, the commissioned calibration revision and the independent mount identity in the homing coordinator. Increment the required last sequence after every accepted observation. A transport timeout, changed UID/boot, repeated sample sequence or clock reversal fences the reader session. Reopening creates a new service incarnation and requires new homing ownership. These bounds use the acquiring Linux machine’s boot ID and monotonic clock.

```python
from importlib import import_module
from secrets import token_hex

w = import_module("triAct.firmware.focus-sensor.witness")
nonce = token_hex(16)
observation = reader.sample(nonce)
accepted = w.consume(
    observation, challenge=nonce, uid=bound_uid, boot=bound_device_boot,
    reader_epoch=bound_reader_epoch, calibration_id=commissioned_profile_hash,
    after_sequence=last_accepted_sequence,
)
last_accepted_sequence = accepted["sequence"]
```

## Firmware and evidence

The 22-byte request is ASCII `FHQ1`, 16 binary nonce bytes and little-endian CRC-16/CCITT-FALSE over the first 20 bytes. The 82-byte response is `FHR1`, eight literal board-ID bytes, 64-bit boot, 32-bit sequence, 16-byte original nonce, 64-bit start/end µs, twelve 16-bit ADC counts in phase/channel order, and CRC over the first 80 bytes. All numeric fields are little-endian. USB CDC is binary and the host takes an exclusive advisory tty lock. The optical-only request remains available to earlier clients. A second 22-byte request with magic `FPQ1` challenges both the optical channel and the independent SPDT park switch. Its 85-byte `FPR1` reply has the same 80-byte field layout before the original CRC, with the new magic, then three contact masks and CRC16. GP3 commands a current-limited wetting driver off/on/off. The two contact inputs pass through protected transistor stages and 3.3 V Schmitt buffers to GP4 (NC) and GP5 (NO). The populated reader circuit models 5.64 V and 1.71 mA at a selected contact. [Routed reader and circuit checks](../../electronics/focus-reader/README.md) Eight contact checks over each 0.8 ms interval must agree. Stable masks [0,2,0] indicate a depressed switch and [0,1,0] indicate a released switch. Every other pattern is invalid. The hard end switches retain their direct path to the hub. Correlated replies with invalid identity or acquisition clocks close the session.

Two independent Release builds using Arm GNU 13.2.Rel1, Pico SDK 2.1.1 and its pinned TinyUSB produced identical 26,108-byte flash images. Verification checks the ELF vectors and sections, GPIO wiring manifest, critical symbols and reconstructed UF2 payload. The seven test cases exercise the compiled C decoder/encoder with a PTY, deterministic ADCs and a real strict BHMS socket. They cover cable and drive faults, old/corrupt frames, changed boot/UID, duplicate sequence, clock reversal, exclusive ownership, disconnect, timeout, archival BHMS replay and calibration mismatch. They do not exercise a physical GPIO, fork or instrument. [UF2](review/Focus-witness.uf2) · [ELF](review/Focus-witness.elf) · [Build manifest](review/release.json) · [Integration tests](test_sensor.py)

```sh
d=triAct/firmware/focus-sensor
export SOURCE_DATE_EPOCH=1740000000
# Set PICO_SDK_PATH to SDK 2.1.1 with its pinned TinyUSB, and PICO_TOOLCHAIN_PATH to Arm GNU 13.2.Rel1.
cmake -S "$d" -B /tmp/reader-a -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake -S "$d" -B /tmp/reader-b -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/reader-a
cmake --build /tmp/reader-b
python "$d/verify_release.py" --build /tmp/reader-a --compare /tmp/reader-b --sdk "$PICO_SDK_PATH" --prefix "$PICO_TOOLCHAIN_PATH/bin/arm-none-eabi-" --out /tmp/reader-release
python -m unittest discover -s "$d" -v
```
