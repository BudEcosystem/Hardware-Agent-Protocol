# Motor-shaft phase reader

One fitted cartridge has one permanently wired Hall head, one factory EUI-48 and one dedicated Pico USB bridge. Run a separate service for each fitted axis. Two concurrent services can independently observe the stage X and Y motors. The sole BHMS action returns absolute single-turn rotor orientation and a bounded winding-phase candidate for the enrolled motor. It has no electrical connection to STEP, ARM or VM. [Electronics and pinout](../electronics/rotor-reader/README.md) · [Pico firmware and register sequence](bridge/README.md) · [Mechanical installation study](../design/rotor-reader/)

## Read a station

The physical profile and held-out gauge record come from the assembled instrument. Use an individually identified Linux CDC device and a separate protected service state directory for each axis.

```sh
python -m triAct.rotor_reader observe --tty /dev/serial/by-id/ENROLLED_PICO --profile /etc/triact/AX03.json --gauge-record /etc/triact/AX03-registration.json
python -m triAct.rotor_reader serve --tty /dev/serial/by-id/ENROLLED_PICO --profile /etc/triact/AX03.json --gauge-record /etc/triact/AX03-registration.json --transport unix:/run/triact/rotor-AX03.sock --state-dir /var/lib/triact/rotor-AX03
```

Discover device `rotor-phase` and invoke `observe_rotor_phase({"challenge":"<32 lowercase hexadecimal>"})` with a new operation key for each new acquisition. Each result carries axis, pod, mounting, Pico and sensor-head identities, a profile digest and both boot epochs. The host runs on the consuming machine. Call `require_fresh(result, challenge=..., calibration=..., service_epoch=..., reader_boot=..., after_sequence=...)` immediately before use. This rechecks the six actual samples and all interval calculations, the caller’s expected epochs, increasing sequence and Linux boot ID. The 350 ms deadline starts at challenge transmission. Repeating a settled BHMS operation returns its historical response. Transport loss, replaced/missing head, unexpected source boot, stale acquisition clock or sequence discontinuity fences the reader until an explicitly re-established session.

## How the measurement works

A 20-full-step two-phase motor in eighth-step mode has 160 mechanical microstep-bin centers 2.25° apart. The 32-entry winding table repeats five times per mechanical revolution. The two dies each have a separate I²C read path, angular zero, direction, optional cyclic correction curve and observed residual error bound. The center of each die’s three-sample angular range must resolve the same **mechanical** bin, before reduction modulo 32. The algorithm includes the full observed half-span, half a raw count after accounting for maximum correction slope, and both die-specific and shared uncertainties. The returned interval encloses the union of both intervals. Averaging repeat captures cannot reduce a mounting or registration error. Disjoint die estimates and any interval touching a bin boundary refuse the observation. [Calculation](reader.py) · [Strict endpoint schema](endpoint.py)

The three bottom/top pairs are ordered and at least 3 ms apart on each die. Each sequential pair has at most 2 ms of skew, and the host checks the observable acquisition span against the challenge RTT. Static-angle measurements still need a locked-out motion interval, a settled shaft and an independently established load bound. A common magnet, shared power, field disturbance or loosened shoe can affect both outputs alike. The local service assumes the enrolled USB path and host are trusted.

## Commissioning

The JSON profile maps directly to `Calibration`. Supply `axis`, 24-hex `pod_uid`, 16-hex `reader_uid`, 12-hex `head_uid`, `mount_id`, `calibration_id`, `evidence="physical"`, Unix UTC `issued_utc` and `expires_utc`, and `gauge_record_sha256`. Each die uses `bottom_` or `top_` followed by `zero_deg`, `sign` (+1 or −1), `error_deg` and optionally `correction_deg`. The latter contains 8–720 equally spaced correction knots ordered by **raw angle** from 0° around one turn. Piecewise linear signed corrections must preserve a monotonically increasing corrected sensor angle through the wrap. Zero is in corrected sensor coordinates. Also supply `shared_error_deg` and `stationary_span_deg`. No physical calibration is distributed.

Record the actual winding A/B polarity and energized electrical index with an independent phase/current reference and rotor-angle gauge, using both approaches at all 160 positions. Characterize the intended unpowered holding state, load, thermal drift, interfering motor fields, stack tolerances and reassembly. Fit offsets/tables on separate observations. Use a fresh held-out run to verify them. The exact registration-file bytes are SHA-256 bound to the profile. Physical service construction requires the matching record. Its JSON fields are:

* `schema="triact.rotor-registration/1"`, `axis,pod_uid,reader_uid,head_uid,mount_id,calibration_id` matching the profile.
* Nonempty `gauge_id,electrical_phase_reference_id,operating_envelope,held_out_run_id` and positive `shared_bound_deg` at most the profile’s declared common bound.
* `observations` with `mechanical_bin,winding_index,gauge_deg,approach,bottom_raw,top_raw`. Cover every bin in both `CW` and `CCW` approaches using external-gauge and winding evidence. The verifier checks coverage, winding modulo, gauge interval and per-die residuals. The operator owns traceability of the identified gauge, raw records, declared errors and operating envelope. [Verifier](registration.py)

Bench measurements must establish actual winding parity, attachment integrity, loaded rotor error, angular bound and service wiring. If the loaded rotor can rest anywhere in a bin, a midpoint is ambiguous and observation must fail. A single-turn Hall reading does not recover turn count or downstream stage coordinates. The stage observer and custody/interlock checks are independent prerequisites for any recovery action.

## Exercise without hardware

```sh
make -C triAct/rotor_reader/bridge test
python -m triAct.rotor_reader.test_reader
```

`native_reader(directory, rotor_angle_deg=callback, axis="AX03", pod_uid=...)` reads a plant’s **motor rotor angle**. It uses independent fixed synthetic transfer functions to create two raw registers for a compiled C bridge on a PTY. Feed each permanent reader its own callback and identity. The tests run two full strict BHMS services, probe the 160 centers, test replay, wrong source, ambiguity and loss, and retain synthetic provenance. [Native checkout](review/native-checkout.json) · [Register-level checkout](bridge/test_bridge.py)

## Instrument-side continuous dial

Mount the magnetic target on the instrument side of the final grip. The service reads the same RR1 firmware and dual Hall dies used by the shaft reader. Its calibrated output is a signed angle and uncertainty in degrees. This lets a focus knob stop between winding positions. Three interleaved pairs must pass magnetic health, timing, stationarity and die agreement. The interval must fit inside ±70°. The microscope command envelope is ±65°. The nested `die_bounds.*.rotor_angle_deg` fields express each die's registered shaft center modulo 360°. [Dial service and commissioning validator](dial.py) · [BHMS endpoint tests](test_dial.py)

A dial profile adds `application="triact.instrument-dial/1"` to the RR1 calibration fields. Enroll focus as AX01, X as AX03, Y as AX04 and light as AX06. Include the serials of the pod, bridge and head and the final mount identity. The physical serial CLI requires a physical profile and a SHA-256 of the exact gauge-record bytes. The gauge record uses the following fields.

| Required fields | Measurement |
|---|---|
| `schema`, `axis`, `pod_uid`, `reader_uid`, `head_uid`, `mount_id`, `calibration_id` | Use schema `triact.dial-registration/1` and the enrolled installation identifiers. |
| `gauge_id`, `knob_witness_id`, `operating_envelope`, `held_out_run_id`, `shared_bound_deg` | Identify the independent gauge, the mark or encoder on the actual dial, the test conditions and a held-out validation run. Include gauge and common mounting uncertainty in the positive common allowance. |
| `observations[]` | At each nominal `station_deg` from −70 to +70 every 5°, approach in both `CW` and `CCW`. Record measured `gauge_deg` within 0.25° of the station and the actual `bottom_raw`, `top_raw` 12-bit samples. Use the dummy shaft for full-travel commissioning if the microscope has less travel. Transfer to an installed dial requires its own registration and verified travel. |

The validator checks file identity, coverage and per-die residuals. The gauge, attachment, off-grid interpolation error, temperature and calibration traceability need bench evidence. Fixed single-turn readout cannot distinguish a slipped magnetic target from its shaft. The commissioning procedure needs an independent mark or optical displacement measurement for that case.

```sh
python -m triAct.rotor_reader.dial observe --tty "$reader_tty" --profile "$dial_profile" --gauge-record "$dial_record"
python -m triAct.rotor_reader.dial serve --tty "$reader_tty" --profile "$dial_profile" --gauge-record "$dial_record" --state-dir "$state_dir" --transport "unix:$dial_socket"
```

A client invokes `dial-angle.observe_dial` with a fresh 128-bit lowercase hexadecimal challenge. Before acting, check the request challenge, source registration, service and reader boot epochs, sequence advance, host-monotonic expiry and the recomputed interval using `require_fresh_dial`. Refer to the [four-head microscope trials](../../hardware/actuator/modular/workcell/README.md#instrument-side-dial-validation) for compiled-firmware integration evidence.
