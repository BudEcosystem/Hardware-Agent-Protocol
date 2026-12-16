# BHMS-Compact C library and Arduino library

Lets a small microcontroller (ATmega328P class and up) be a BHMS device. The
endpoint speaks the compact binary binding of
[spec/bhms/11-compact-binding.md](../../spec/bhms/11-compact-binding.md) over
serial; a gateway (Task 9b) holds the full description keyed by the digest the
endpoint reports and translates to JSON-RPC.

* No heap, no recursion, every buffer sized by `include/bhms_config.h`.
* Framing is `protocol/serial/frame.{c,h}`, used unchanged (decoder side). That
  layer has no encoder in C, so `src/bhms_tx.c` adds the transmit side with the
  same header, FCS-16 and byte stuffing as `frame.py` (checked against it).
* Tables live in flash on AVR (`BHMS_PROGMEM`).

```
include/bhms.h          API, wire constants, message codecs (the one header to read)
include/bhms_hal.h      the HAL a port implements
include/bhms_config.h   bounds: ring, active ops, argument/result bytes, timeouts
src/bhms_codec.c        message and value codecs (byte-exact to spec 11.2/11.4)
src/bhms_tx.c           frame encoder (host buffer and streaming-to-HAL)
src/bhms_endpoint.c     the endpoint state machine
hal/host/               host HALs: in-memory (unit tests), POSIX fd (device simulator)
arduino/BHMS/           Arduino library (self-contained copies; see scripts/sync_arduino.sh)
tests/                  C unit tests, Python pty harness (tests/host), simavr runner
tools/bhms_digest.py    sidecar JSON -> digest and `digest8` C initialiser
```

## Using it

```c
BHMS_FIELDS(led_in)  = { BHMS_BOOL() };              /* argument layout, in flash */
BHMS_FIELDS(led_out) = { BHMS_U8() };                /* result layout */
static const bhms_action actions[] BHMS_PROGMEM = {  /* index = position = compact.index */
    BHMS_ACTION(led_run, /*cancel*/0, /*flags*/0,
                BHMS_FIELDS_REF(led_in), BHMS_FIELDS_REF(led_out)) };
static const bhms_property props[] BHMS_PROGMEM = { BHMS_PROPERTY(adc_read, BHMS_U16) };
static const bhms_device dev = { {0x23,0x8a,...}, /*flags*/0, actions, 1, props, 1,
                                 /*stop*/0, /*user*/0 };
bhms_endpoint ep;
if (bhms_init(&ep, &dev, &hal) != BHMS_OK) halt();  /* persists the new boot epoch first;
                                                      a failed init leaves an inert endpoint */
for (;;) bhms_poll(&ep);            /* drain UART, process frames, watch stop pin */
```

Callbacks (all bounded, non-blocking, called from `bhms_poll`):

| Callback | Contract |
|---|---|
| `uint8_t run(user, const bhms_value *args, bhms_call *call)` | Arguments are decoded and already inside the local limits. Return `BHMS_RUN_DONE` (fill `call->results`, `call->evidence`), `BHMS_RUN_STARTED` (finish later with `bhms_op_finish`), `BHMS_RUN_FAILED` (`call->fault`) or `BHMS_RUN_REJECTED` (not started; `call->error`, default `PRECONDITION`). |
| `uint8_t cancel(user, handle)` | `BHMS_CANCEL_CONFIRMED` (ended now), `_ACK` (will finish via `bhms_op_finish`), `_REFUSED`. NULL refuses. |
| `uint8_t read(user, fresh, bhms_value *out, bhms_sample *meta)` | Return a `BHMS_Q_*` quality; no value is sent for invalid/unknown (CMP-060). |
| `uint8_t stop(user, reason, uint8_t *evidence)` | Make the device safe. `BHMS_STOPACK_CONFIRMED` or `_INITIATED` (then call `bhms_stop_confirmed`). NULL device stop => `STOP_SUPPORTED` clear. |

Field limits are in wire units (`BHMS_U16_RANGE(0, 1000)` for a `u16` field with
`scale 0.1` means 0.0 to 100.0). Application calls: `bhms_op_finish`,
`bhms_op_progress`, `bhms_publish` (unsolicited VALUE), `bhms_stop_confirmed`,
`bhms_set_inhibit`. The description sidecar JSON (with `compact` layouts) must
use the same indices, types and scales; `tools/bhms_digest.py sidecar.json --check`
validates it against the BHMS device model and prints the `digest8` initialiser;
`--header out.h` writes `#define BHMS_DIGEST8 {...}` for the firmware to `#include`
(the example's `led_analog_digest.h`; a test keeps it equal to the sidecar).
An integer wire field without `scale` needs a `type: integer` (or `multipleOf: 1`)
schema in the sidecar (BHMS-DEV-071).

Two v0.2 rules for the sidecar and the read callbacks (spec/bhms/11-compact-binding.md): an action's
`maxDurationMs` is the endpoint's own execution bound, and the gateway adds a link allowance for the
INVOKE and the RESULT on the wire (§11.12, BHMS-CMP-052), so do not pad it for the link; and a read
callback that acquires the value itself reports its age (`meta->age_ms = 0` for a value read in the
call), because a reading of unknown age (`BHMS_AGE_UNKNOWN`, the default) fails every `maxAgeMs` and
`requiresFresh` (BHMS-CMP-061). A RESULT with evidence `measured` verifies the effect only through the
action's `verifiedBy` properties, which the gateway reads fresh after it (BHMS-CMP-036).

For setpoints, see the [filter sidecar](tests/host/filter.sidecar.json) and
[host endpoint](tests/host/sim_filter.c). The gateway compares the measured
wavelength with the admitted target within ±0.5 nm and requires lock. Adapt
`compact.checks` to your sensors and tolerances. Acquire each checked value
during the FRESH read and report age zero only for that acquisition. Regenerate
the digest header and deploy the matching sidecar and firmware together. Use a
gateway that implements checks and request a verified effect before advancing
to the next instrument. Older sidecars without checks do not assert agreement
with the target.

Thread-safety: single owner. Call every `bhms_*` function from one context; none
is interrupt-safe.

## Hardware abstraction layer (`include/bhms_hal.h`)

| Hook | Notes |
|---|---|
| `uart_read(ctx)` | next byte or -1; non-blocking |
| `uart_write(ctx, buf, n)` | may block |
| `millis(ctx)` | free-running ms counter |
| `stop_pin(ctx)` | optional; nonzero while the stop input is asserted |
| `epoch_load/epoch_store(ctx, ...)` | optional pair: the persistent boot counter (EEPROM/flash); erased reads as 0; `store` returns 0 only when durable. Without them `PERSISTENT_EPOCH` is not advertised. |

The Arduino wrapper (`arduino/BHMS/src/BHMSDevice.h`) uses a `Stream`, `EEPROM`, `millis()` and an optional digital pin.
It defaults to the original four-byte boot counter. Set the constructor's `eeprom_addr` to −1 to disable persistence.
The final `epoch_slots` argument selects a CRC-32 ring when it is at least two. Reserve
`16 * epoch_slots` bytes, initially erased to `0xff`, starting at `eeprom_addr`. The LedAnalog example
reserves bytes 0–63. A single slot or a range beyond EEPROM capacity causes `begin()` to fail.
Review any earlier counter and other EEPROM data before changing layouts. There is no automatic migration.

The portable ring can recover an older valid slot for diagnostics when another record is corrupt.
The wrapper checks the `degraded` flag and declines to claim a persistent epoch in this case.
It preserves the damaged image for inspection. The gateway must then treat every HELLO as a possible reset.

### Reject commands delayed across a restart

The v3 endpoint accepts an optional connection tag in the high 32 bits of the
existing HM session. A reset clears the tag in RAM, even on boards that
repeat the same epoch. Rebuild both the firmware and all objects using
`bhms_endpoint` because its layout now includes a `uint32_t session_tag`.
No additional serial bytes or EEPROM writes are needed.

For a host using the C codec, request `BHMS_HELLO_REQ_SESSION_TAG` with a
fresh nonzero nonce. Check the HELLO digest, nonce, `BHMS_V3_SESSION_TAG`
bit and the received frame session against `bhms_hello_session(&hello)`.
Use that full session on each subsequent control frame. The Python gateway
can enforce this with `require_session_tag = true`. A tag does not
authenticate a device. See [§11.13](../../spec/bhms/11-compact-binding.md#tagged-sessions)
for compatibility and reconnect rules.

### Hold a running action when its lease ends

For a sidecar declaring `onLeaseLoss: "hold"`, register
`bhms_set_hold_handler` after initialization and before receiving HELLO.
A v3 endpoint then advertises `BHMS_V3_HOLD` and `BHMS_V3_HOLD_HANDLE`.
A request naming an active handle selects the resource mask from that
action's firmware table. End the affected operation with `bhms_op_finish`
when it actually ends. Return `BHMS_HOLD_REPORTED` only after applying the
procedure. Return `BHMS_HOLD_UNCONFIRMED` when the driver cannot establish
that it ran. Neither value certifies a physical measurement.

Rebuild the host codec and all users of `bhms_hold` and `bhms_hold_ack`
together because both decoded structs now include a handle. See the
[message layouts](../../spec/bhms/11-compact-binding.md#hold-on-lease-loss).
The bundled I/O kit also has a revised sidecar digest and reports STOP
evidence as `reported`. Install the matching sidecar and firmware together.

### Keep an operation dependent on live run permits

[GuardedLed](arduino/BHMS/examples/GuardedLed/GuardedLed.ino) uses the
built-in LED to demonstrate local expiry. Match its
[sidecar](arduino/BHMS/examples/GuardedLed/guarded_led.sidecar.json)
to the compiled firmware. The example reserves EEPROM bytes 0–63.

1. Enable `BHMS_DEV_FENCING`. Set `BHMS_ACT_REQUIRES_LEASE | BHMS_ACT_RUN_GUARD`
   on each guarded action and use an accurate resource mask. An active
   guarded operation excludes concurrent work sharing any of its slots.
2. Register a hold procedure with `bhms_set_hold_handler` or the Arduino
   wrapper's `onHold`. Apply it locally and finish only operations that
   really ended. An unconfirmed procedure inhibits new invocations.
3. Set `compact.runGuardMs` to the compiled `BHMS_RUN_GUARD_MS` (default
   750 ms), `requiresLease` to true and `onLeaseLoss` to `hold`. Recompute
   the sidecar digest. Use a gateway implementing
   [guarded execution](../../spec/bhms/11-compact-binding.md#guarded-execution).
4. Poll continuously. The local deadline is serviced by the main loop.
   Bound callback and transmit latency. A stopped clock or stalled loop
   defeats this software timeout. Validate the actual hold on the intended
   device, including power loss and driver failure.

Rebuild all translation units together. The decoded `bhms_invoke` and the
caller-owned `bhms_endpoint` changed size. Each replay slot has 20 bytes
of additional fields. The four-slot AVR build uses 81 additional static
bytes even with no guarded actions. To compile the example with the
same toolchain as LedAnalog, run
`sdk/c/scripts/avr_build.sh /tmp/bhms-guarded GuardedLed`.

## Build and test

```sh
cmake -S sdk/c -B build -DCMAKE_BUILD_TYPE=Debug   # ASan+UBSan on by default
cmake --build build && ctest --test-dir build --output-on-failure
```

* `test_codec`: spec 11.10 vectors byte for byte, every layout, stuffing round trip.
* `test_endpoint`: state machine over the in-memory HAL (epochs, replay ring,
  conflicts, session checks, fences, TTL, BUSY, async/cancel, stop, stop pin,
  NEW_SESSION, corruption, oversize, bounded polling, init validation).
* `e2e_native_pty`: `tests/host/test_e2e.py` drives the native `sim_device` over
  a pty; the harness (`tests/host/bhms_host.py`) is an independent struct-based
  implementation of the layouts using `protocol/serial/frame.py`.
* `description_mirror`: BHMS-DEV-071 mirroring of the example sidecar and the canonical
  spec example, and the generated digest header.
* `arduino_library_in_sync`: the Arduino copies equal the sources
  (`scripts/sync_arduino.sh` regenerates them).

The local AVR harness needs avr-gcc, binutils-avr, avr-libc, arduino-core-avr, libsimavr-dev,
libelf-dev and a host compiler. From the repository root, run the following commands. For a locally
unpacked Ubuntu toolchain, set `BHMS_AVR_PREFIX` to its `usr` directory first.

```sh
out="$(mktemp -d)"
sdk/c/scripts/avr_sim_test.sh "$out/avr"
export BHMS_SIMAVR_COMMAND="$out/avr/runner --mcu atmega328p --freq 16000000 --adc0-mv 1667 --led-pin 5 --eeprom $out/uno.bin $out/avr/atmega328p/atmega328p.elf"
PYTHONPATH="$PWD/sdk/python/src" python3 -m pytest -q sdk/python/tests/test_compact_simavr.py
```

The existing lab worker script is also available for a configured Docker worker.

```sh
sdk/c/scripts/run_avr_on_worker.sh      # ships sdk/c to ~/hms-lab, builds the image,
                                        # builds 328P/2560, runs the e2e in simavr
```

`scripts/avr_build.sh` builds the example for ATmega328P and ATmega2560 and
writes `sizes.txt`; `scripts/avr_sim_test.sh` builds `tests/simavr/runner.c`
(libsimavr, UART0 on stdin/stdout, LED pin events on stderr, EEPROM persisted to
a file) and runs the same `test_e2e.py` against the firmware.

## Limits

* One `bhms_endpoint` per UART; `BHMS_MAX_ACTIVE` operations at a time (default 2).
* Argument and result blocks are bounded by `BHMS_MAX_ARGS`/`BHMS_MAX_RESULT`
  (default 16); `bhms_init` rejects a table that exceeds them. The protocol
  allows 182 bytes; raise the macros if needed (RAM grows by ring size times it).
* `bhms_poll` runs callbacks inline and writes replies synchronously; a slow
  callback delays the link by its duration. A 64-byte UART RX buffer fills in about
  5.5 ms at 115200 baud, so any callback (or other main-loop work between polls)
  longer than about 5 ms drops bytes, possibly a STOP frame. Such actions must
  return `BHMS_RUN_STARTED` and do their work from the main loop in small steps.
* The hardware stop input must be latched by the HAL (pin-change ISR or capture)
  and held until read once; a pulse that arrives while a callback is running would
  otherwise be lost. The Arduino wrapper does this on interrupt-capable pins
  (Uno: 2 and 3); other pins are level-polled only.
* `bhms_init` failure (table exceeds the bounds, missing HAL hook) leaves the
  endpoint inert: `bhms_poll` and the application calls do nothing. Check the
  return value; the example sketch blinks the LED fast and halts.
* `PERSISTENT_EPOCH` requires a successful counter read and a durable update before serving work.
  The AVR wrapper checks the write by reading it back. Platforms with emulated EEPROM need
  their own initialization and durable commit support. Verify power loss behavior on each board.
