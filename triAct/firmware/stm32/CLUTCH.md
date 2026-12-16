# Rev D manual clutch supervision

The optional Rev D cartridge reads two challenged fork apertures and retains a takeover epoch while its logic supply and boot survive. The flag is integral to the sliding fork. A positive reading identifies an interval of fork travel. The spindle encoder supplies a separate shaft-motion witness. Broken dogs, a slipping cuff, motion inside an encoder bin, and the absolute location of a stage need independent verification. [Mechanical study](../../design/clutch-reader/CURRENT.md) · [Reader electronics](../../electronics/clutch-reader/)

## Wiring and firmware selection

| STM32 signal | Board function |
|---|---|
| PA8 / PA9 | ENG / REL sense with external 100 kΩ pull-ups at the MCU card. A low pad indicates returned light. MCU input pulls are disabled. |
| PA10 / PA11 | ENG / REL LED requests. Active high, both off at reset. |
| PB9 / PB6 | Rev D straps to 3.3 V / return. Opposing internal pulls require the physical straps to read high / low. |
| PA0 / PA1 | Existing spindle quadrature; each observed interrupt contributes to idle motion history even if the signed count has returned. |

The original Rev C image expects PB9 low. The guarded image checks both Rev D straps at startup and latches a hardware fault on a mismatch. Its code uses the same local ARM, bridge inhibit and non-repeating STEP outputs as the original phase-board firmware. The optical veto is software supervised. The existing independent hub stop and VM circuit retain their original electrical path.

Each 1 ms slot challenges one of three illumination conditions in sequence. Darkness must yield no light. The engaged emitter may illuminate only ENG, and the release emitter may illuminate only REL. An exclusive ENG or REL yields `engaged` or `released`; a completely dark pair of lit slots yields `transition`; stray light, crosstalk, both apertures transmitting or a missed slot yields `invalid`. A new engaged result needs the whole cycle. Loss of an expected ENG return and contradictory samples veto the drive at their observation. The firmware accepts slot spacing of 0.7–1.3 ms and treats a last sample older than 2 ms as invalid. A deterministic native check entered a dark transit or the release aperture at each of six relative pulse/scan phases at a 2 ms STEP period. Across those 12 cases the veto arrived within three ideal 1 ms ticks; at most one further STEP request was issued before recognition. The 3 ms nominal scan and the already launched 20 µs STEP one-shot are timing design values. Measure detection time, subsequent shaft travel, optical pretravel, contact margin and loaded stopping on a built article at worst voltage and temperature. Short physical excursions between challenges can escape observation.

An emitter or detector that fails dark while its own aperture is blocked cannot be diagnosed at that static pose. Exercise both end positions independently at commissioning and service, and reject a missing exclusive return. A missing vane together with one failed-dark branch can counterfeit a single illuminated channel. This reader provides an operational witness with a physical proof test, and does not establish single-fault-tolerant operator protection.

The matched Rev B fork uses the same 2.35 mm stroke. Its tolerance model treats any light within 0.295 mm of either stop as a possible endpoint indication. Acceptance depends on measuring the head and the actual dog overlap together. The wider aperture means the earlier Rev A commissioning window cannot establish powered clearance on this fork. Gauge the two end positions in both directions under operating load, illumination and temperature. At the most adverse actual ENG indication the full-depth dog overlap must be at least 0.260 mm. At the most adverse REL indication the dog faces must have at least 0.430 mm separation. Scope both optical inputs against bridge disable, motor release and fork travel. [Matched-fork tolerances and receiving procedure](../../design/clutch-reader/revision-b/README.md)

## Commission and hand back

1. Remove motion energy. With logic retained, check both apertures in their full installed endpoints and through the transition, including darkness, open harness and independently stuck sense tests. Measure the joint’s optical interval against dog engagement and measure the actual positional datum, shaft sign, electrical phase, approach flank and safe travel window.
2. Read UID, boot, encoder, invalid edges and clutch history from the bound port. A direct serial connection can use `python -m triAct.firmware.gateway --tty PORT --inspect`. On BHMS request a fresh `clutch_state` on the mounted axis. Enroll `clutch_epoch` in the normal per-axis commission JSON at the verified datum, with the other existing registration fields. An initial value of zero applies only if actually observed for that boot.
3. Use the ordinary leased `move_relative` or `trim_relative` action. The gateway checks the epoch before switching the rail, the pod binds that epoch and current encoder atomically when it accepts the claim, and the gateway checks again after release. During motion the local pod independently withdraws ARM and bridge when the optical witness becomes unsafe.
4. Manual release invalidates the current reference. Walking the spindle while idle also invalidates it, even where opposing A/B transitions return to the same signed count. Return to the old fork interval, cycle the motor rail, repeat a prior request or restart the client, and the old reference stays stale. An interrupted move also latches a local fault. Keep motor power removed for hand work. Fresh autonomous use needs verified reengagement and independent recommissioning at an actual datum. Handle a latched pod fault during deliberate service using the existing physical supply/service procedure, then commission from the observed state. The gateway provides no automatic fault-clear or position reset.

The passive BHMS property `clutch_state` returns `axis`, `uid`, `boot`, `clutch_state`, `clutch_epoch`, `clutch_required`, `encoder_edges`, `motor_permit` and `vm_mv`. A registration using the guard also gets the three clutch fields in `commissioned_state`, alongside `reference_valid`. The diagnostic stays available on a fault and can report a new boot of the same unit. A different UID is rejected. An older board reports unsupported through the diagnostic and keeps its existing operation with an unguarded profile. A guarded board refuses an unguarded claim.

## Wire compatibility

Passive READ with `a=82` uses the normal request CRC and echoed challenge. Its lease-field high nibble is 1. Bytes 32–35 carry the unsigned takeover epoch. Bytes 36–39 contain `0x434c5400 | state` (0 unsupported, 1 engaged, 2 released, 3 transition, 4 invalid). Unknown markers give unsupported. The usual READ and phase/backlash diagnostics are unchanged. Guarded CLAIM uses `a=lease_ms`, `b=−(clutch_epoch+1)`, `c=current_encoder`, so the existing hub and nested loader protocol carry it unchanged. Unsupported boards refuse nonzero extension fields. An epoch reaching 2,147,483,647 latches a storage fault. A different verified boot always requires a new profile.

## Reproduction

From the repository root, the following commands drive compiled native C through the real serial framing, switched hub and BHMS client.

```sh
make -C triAct/firmware check
python3 -m unittest -v triAct.firmware.test_clutch triAct.firmware.test_gateway triAct.firmware.test_gateway_play
python3 -m triAct.firmware.test_clutch --receipt /tmp/Clutch-native-checkout.json
```

The deterministic C checks include all 64 three-phase light combinations, duplicate/superseded requests, a changed witness between guarded claim and electrical reference, missed slots, an out-and-back encoder interrupt count, and epoch exhaustion. Public native tests cover ordinary completion, idle release/reseat, release during a live train, excursion and return between the gateway read and the atomic claim, AX09 behind the loader, hand rotation and harness errors. The fixture opt-in is `native_fixture(clutch_axes=(3,4))`. Only the private bench controls can call `fixture.set_clutch(axis, state, hand_pulses=...)`; this operator stimulus is absent from the public agent API. The injected displacement changes the simulated spindle and knob. Back-driving the motor through an engaged real clutch, dog face friction and coast are outside that fixture. [Native checkout with operation IDs and executable hashes](review/Clutch-native-checkout.json)

Build the target using the pinned toolchain and vendor sources described in the [STM32 build guide](README.md).

```sh
make -C triAct/firmware/stm32 CLUTCH=1 verify
```

[Guarded binary](review/TriAct-G031K8-clutch.bin) · [Linked ELF](review/TriAct-G031K8-clutch.elf) · [Static target verification and hashes](review/TriAct-G031K8-clutch.json)
