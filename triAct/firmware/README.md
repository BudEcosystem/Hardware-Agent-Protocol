# Reusable rotary pod firmware

Rev D adds an opt-in measured clutch interval and persistent per-boot takeover history for manual operation. The native and STM32 paths use the same guard. [Commissioning, manual handback and native checkout](stm32/CLUTCH.md)

In the base build, one firmware image controls the nine rotary stations. The optional stage recovery kit uses a guarded recovery image on AX03 and AX04 and the original guarded image on the other seven drives. The hub port and commissioned microscope profile assign the axis. The silicon UID identifies the attached pod. The STM32G031K8 reads the downstream spindle encoder, drives the DRV8428, observes switched motor voltage and reports through the isolated RS-485 branch. The hub's physical focus-limit and stop circuit has independent control of motor power. [Per-port image map and first-article kit](../electronics/stage-recovery/README.md) · [Target build, pin map and image](stm32/README.md) · [Active pod circuit](../electronics/rotary-pod/) · [Independent power and stop studies](../electronics/README.md)

## Build and exercise it

From the repository root on Linux, run the native state machine and transport checks, then run the BHMS gateway checks in the checkout's SDK environment. The PTY tests start a native controller for each case and use the same binary command protocol as the STM32. Run the separate target verification for the ARM image.

```sh
make -C triAct/firmware check
python3 -m unittest -v triAct.firmware.test_gateway triAct.firmware.test_gateway_play
make -C triAct/firmware/stm32 verify
```

The [serial gateway](gateway.py) exposes one commissioned spindle through BHMS. Use its `--help` for the explicitly selected serial port, witness profile, journal and transport. `--inspect` reads the named port. `move_relative` accepts 5 or more signed microsteps inside the commissioned window. It compares both the incremental and cumulative reported spindle counts with the transmission ratio. `trim_relative` accepts 1–4 steps with reported completion. A small trim can end inside the same encoder interval, so the acquisition agent checks the camera or a stage readback. A reconnect with unresolved motion requires a new physical reference. The retained operation journal handles retries by operation key. [Gateway integration tests](test_gateway.py)

## Control and transmission

The studied motor takes 20 full steps per revolution. The driver uses eight microsteps per full step. A 17-tooth motor pinion drives the 45-tooth output gear, and the quadrature head produces 96 edges per spindle revolution. The expected change is 17 edges per 75 motor pulses. The provisional following-error trip is three spindle edges in the pod. The gateway checks individual and cumulative settled motion to within one edge. This sensing ends at the spindle. Cuff slip, belt slip or backlash in the microscope need downstream measurement. [Motor and gear fit study](../design/motor-fit/README.md) · [DRV8428 mode and timing data](https://www.ti.com/lit/ds/symlink/drv8428.pdf)

### Commissioned upstream backlash

A stand profile can specify `upstream_backlash_pulses` (0–64 motor microsteps) and `initial_flank_pulses` (0–width). Zero is contact on the negative flank and the full width is contact on the positive flank. Measure the reversal width upstream of the spindle encoder and record the starting flank at the same datum as the encoder and electrical phase. Measure in both directions over the operating sector with the installed clutch and under the intended load. A reproducible approach against a measured flank can establish either endpoint. Positive width requires an explicit initial flank. Omitting both fields retains the zero-play behavior.

The existing `move_relative` and `trim_relative` actions command exactly the requested signed number of motor pulses inside the existing absolute and per-move limits. For a move of `d` pulses, the new flank is `clamp(old_flank + d, 0, width)`. The predicted spindle displacement in motor-equivalent pulses is `d − (new_flank − old_flank)`. The pod checks the predicted spindle against the actual encoder on every control tick with the existing three-edge trip. The gateway also checks each settled displacement and accumulated displacement since the commissioned datum to within one encoder edge, reads the pod's applied model before the first STEP and again at HOLD, and observes the spindle after release. A command spent entirely taking up play must leave the encoder unchanged. Sub-edge motion and rotation inside the gap cannot be independently confirmed at the spindle.

The public `commissioned_state` reports the commanded rotor coordinate (`absolute_pulses`), actual raw `encoder_edges`, `motor_permit`, and measured `vm_mv`. It also exposes `datum_pulses`, `datum_encoder_edges`, `encoder_sign`, `upstream_backlash_pulses`, `initial_flank_pulses`, current `play_flank_pulses`, and cumulative `spindle_model_pulses` relative to that datum. Receipts for a positive-width profile include those same model values and measured encoder count. The switched carrier reports `vm_off_mv` after each release. An independent optical reading is needed to confirm the driven knob or lens. The cartridge's estimated cup play must stay outside this upstream model. A lost move acknowledgement, interrupted motion, discrepant observation, or manual movement needs a new physical witness before resuming.

A native nine-port checkout completed ten switched-rail moves with a 13-pulse upstream gap. The first 324 commanded pulses gave 317 predicted and independently simulated spindle pulses, 72 encoder edges and 314 independent knob pulses. Four successive commands consumed 13 reversal pulses without an encoder edge. All ten receipts recorded the motor rail at 0 mV after release. The encoder also rejected a mischaracterized axis, and sustained simulated stall tripped the original following-error threshold. Reproduce the checkout with `python -m triAct.firmware.test_gateway_play --report /tmp/backlash-checkout.json` from the repository root using the Python SDK environment. [Native motion receipts](hub/review/backlash-checkout.json) · [BHMS integration and fault tests](test_gateway_play.py)

The pod boots inhibited. A controller first claims a lease, then supplies a commissioned lower and upper pulse bound around a witnessed datum, plus the encoder sign. The firmware checks a requested finite target against that window before applying power. After 30 ms of wake, the Rev C pod clocks the DRV8428 to the commissioned electrical phase with the windings disabled. It enables winding current, waits 2 ms for the shared fault line, and checks that the encoder stayed still before starting. It actively checks the motor rail at 9.3 V and checks encoder behavior throughout. A 12 ms settle interval follows the last pulse. The gateway then inhibits motor drive and verifies the spindle reading again. The independent stop path still needs physical timing and braking measurements. [Portable state machine](pod.c) · [Hardware implementation](stm32/main.c)

The target firmware requires the Rev C board strap. The gateway requires an explicit `phase_index` on physical profiles. The index describes the rotor phase at the mechanical datum and is independent of the incremental spindle encoder. Initial commissioning needs a physically established electrical home or a measured nonzero phase. The pod retains the index while logic power is available. Following an MCU reset, slipped motor or manual displacement, reacquire the physical datum and matching rotor phase. A held rotor can relax when winding current is released, including movement below the spindle encoder resolution. Re-engagement displacement at the microscope needs a physical check. [Rev C schematic](../electronics/pod-phase/pod-phase.kicad_sch) · [Driver indexer and bridge states](https://www.ti.com/lit/ds/symlink/drv8428.pdf)

The default-low permit, lost-lease cutoff, fresh boot identity and controller generation prevent automatic resumption after a power interruption. STOP invalidates the active reference and leaves a fault latched. CLEAR acknowledges a software trip only with recovered motor voltage. A hard-open limit or a separately latched power circuit requires its own recovery. The firmware does not home by driving a microscope into an end stop.

The [Pico carrier and USB gateway](hub/README.md) select the physical port, fence its rail request and return the motor voltage after release. The [ToupTek camera service](../camera/README.md) owns a separate USB path.

## Point-to-point wire format

Each isolated two-wire differential link serves one pod at 115200 baud, 8N1. Multi-byte integers are little-endian. The CRC is CRC-16/CCITT-FALSE with polynomial 0x1021 and initial value 0xFFFF. The request and response have different sync words. The device discards a corrupted or incomplete frame and searches for the next valid start. The controller UID and commissioning witness belong to the gateway's trust boundary. [C decoder and encoder](wire.c) · [Linux serial client](link.py)

| Request offset | Width | Contents |
|---|---:|---|
| 0 | 4 | ASCII TP, version 1 and opcode |
| 4, 8, 12 | 4 each | Boot epoch, owner generation, command sequence |
| 16, 20, 24 | 4 each | Signed arguments A, B, C |
| 28, 30 | 2 each | Reserved zero and CRC of preceding 30 bytes |

| Opcode | Arguments and effect |
|---|---|
| 1 READ | Fresh snapshot. Sequence can be a nonce to correlate delayed responses. |
| 2 CLAIM | Current boot and owner, nonzero claim nonce in sequence, lease duration A from 50–3000 ms. A successful claim advances the owner generation and resets its command sequence. |
| 3 REFERENCE | Signed lower and upper motor pulse bounds A/B and encoder sign C. Accepted once per claim. The hub supplies independently witnessed coordinates. |
| 4 MOVE | Signed pulse count A, interval B of 2–100 ms, C zero. Maximum 1500 pulses per move, subject to commissioned limits. |
| 5 RENEW | New lease duration A. An expired lease stays tripped. |
| 6 STOP | Priority inhibit independent of owner. No pulse is scheduled by this command. |
| 7 CLEAR | Current boot/owner and next sequence, all arguments zero. After acknowledgement a new claim and reference are required. |
| 9 PHASE_REFERENCE | For Rev C, bounds A/B around the datum and C = encoder sign × (1 + commissioned phase index). The index runs from 0 to 31 relative to the driver home vector. Each forward STEP advances one index. A retained index must agree with the supplied witness. |
| 8 RELEASE | Current boot/owner and next sequence, zero arguments. After a completed HOLD, the pod drops the driver permit and reports IDLE. On AX09 the loader then withdraws local motor voltage. A fresh claim and reference are required for another move. |

For a characterized axis, PHASE_REFERENCE argument C is the encoder sign times `1 + phase + 32 × (flank + 65 × width)`. Adding 262144 to the unsigned code requires the previous electrical phase and backlash witness to remain valid up to the instant the pod accepts the reference. The gateway sets this on subsequent play-aware moves. A retained width, flank or phase mismatch is refused before winding power. Earlier firmware rejects the extension. READ with A=81 returns the three A=80 phase flags and bit 12 to identify this diagnostic. Bytes 32–35 then report the signed modeled spindle displacement since the current reference; bytes 36–39 report `width × 256 + flank`. Raw encoder, commanded rotor position, UID, owner, sequence, supply and CRC fields retain their usual layout.

The 64-byte response starts with TR, version and echoed opcode. Its fields are defined in `pod_reply` and `Reply.decode`. They include status, mode, fault, permit, boot/owner, last accepted sequence, commanded pulse position, raw encoder count, remaining pulses, move sequence, 96-bit serial, measured VM, remaining lease, invalid transition count, request CRC and response CRC. Byte 11 now carries the 5-bit commanded electrical phase in bits 3–7. Passive READ with A=80 requests additional readback using the three high bits of the lease field. Bit 15 reports support, bit 14 marks a valid phase witness and bit 13 reports the MCU bridge-enable command. The lease value uses the low 12 bits. Ordinary READ retains its earlier form. Manual or invalid encoder edges during unpowered idle invalidate the phase, including an excursion that later returns to the same encoder count. The next move requires a fresh commissioned phase. These signals report the controller logic and encoder. Actual winding current needs measurement. A retry of the latest identical mutation returns DUPLICATE and the current state. A mismatched or superseded sequence cannot move the spindle twice. The host sends each request once. A timed-out relative move has an unknown effect until reconciled from evidence.

Servicing the port does not prove mechanical readiness. On the real stand, verify current, sensor direction, clutch engagement, travel limits, stop timing and camera registration for each installation. The physical power, shaft fit and optical system remain under qualification.
