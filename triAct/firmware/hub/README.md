# USB carrier for the TriAct microscope

The Pico controls eight stand ports and one separate loader link. The protocol reads pod identity, spindle position and supply voltage with motor requests off. Idle reads on AX09 use the loader-side card’s dedicated housekeeping input. The original single-input card loses its controller supply at idle. [Two-input KiCad trace](../../electronics/sim/installed-split-power.json) · [Original trace](../../electronics/sim/installed-power.json) For motion, the local BHMS gateway acquires one branch, observes voltage rising at that pod, sends its finite move and switches the branch off after the spindle settles. Other branches retain their housekeeping supplies. The loader link accepts both the loader's own commands and commands routed to its auxiliary condenser pod. The carrier and board selector keep one motor branch active at a time. A lens change, X/Y correction and focus sweep can therefore run consecutively under one agent goal. [Carrier schematic](../../electronics/hub-controller/hub-controller.kicad_sch) · [Isolated branch card](../../electronics/axis-power/README.md) · [Pod target](../stm32/README.md)

## Operate the carrier

Port 9 serves the cassette and the condenser. Taking EXT supplies the loader and leaves the condenser motor off. For a condenser move, the gateway reads the loader's boot and rail epoch, requests an expiring local permit with TL opcode 8, checks its owner nonce and then reads the pod's actual motor voltage. A cassette claim, stop or expiry fences the permit for that power cycle. A passive spindle read cannot energize the motor. [Host implementation](transport.py) · [Cassette and condenser grant tests](test_hub.py)

Use a Linux host with the repository's Python BHMS SDK installed. An explicit USB serial path and a witnessed per-axis profile bind motion to the correct pod and boot. Inspection reads the carrier feedback bits and three ADC channels. Adding a port returns its housing's UID, downstream encoder, motor rail and controller state.

```sh
python -m triAct.firmware.hub --tty /dev/ttyACM0 inspect --port 3
python -m triAct.firmware.hub --tty /dev/ttyACM0 serve \
  --profile commissioning/AX01.json --profile commissioning/AX03.json \
  --state-dir ./instrument-state --sockets ./instrument-sockets
```

Supply one profile per installed rotary axis. The service verifies identities at startup and writes the socket addresses to `ports.json`. Each device exposes the existing BHMS `move_relative`, `trim_relative`, `spindle_edges`, `motor_voltage` and `motor_permit`. The `commissioned_state` property pairs an idle encoder and physical motor voltage with the last referenced pulse coordinate, bounds, UID, boot and validity. A changed idle encoder invalidates the reference. Each completed powered motion also returns `hub_port` and the final downstream `vm_off_mv`. A change in the spindle reading or boot invalidates the original mechanical witness. [Commissioning fields and stop semantics](../gateway.py)

## Power and communications

- GPIO0/1 carry stand UART0. GPIO3–5 select its receive multiplexer and transmit-enable decoder. GPIO2 gates the selected transmitter. GPIO8/9/10 independently serve the loader UART1. Both links are 115200 baud, 8N1. The firmware releases the driver after the UART's final stop bit.
- GPIO11–14 set the eight request bits through the carrier shift register. GPIO15 requests loader power. Every transition disables the previous branch before latching the next selection. An unplugged host, expired grant or invalid downstream response removes the request. The host also checks the pod reads below 1 V before granting power, at least 9.3 V after enabling and below 1 V after release.
- The physical STOP, VIN supervision, watchdog and latched global permit gate all branches electrically. Each focus branch additionally needs its latched focus permit and two qualified limit loops. GPIO22 senses the physical ARM control. Software only reads it. A recovered input or reconnected cable cannot reapply a previous grant. GPIO16 toggles a 10 ms heartbeat from the serviced control loop. A second, internal 100 ms watchdog resets a stalled Pico.
- The carrier allows 850 ms for an active host grant. Only a successful downstream mutation refreshes it. Telemetry polling cannot retain motor power. The pod has its own leased motion and identity checks. A timeout during a relative move leaves the displacement unknown. Check the actual spindle and camera before recommissioning. [Core](hub.c) · [Pico implementation](pico.c) · [Pin definitions](pins.h)

The USB transport accepts 54-byte TH/1 requests and returns 102-byte TS/1 replies, both little-endian with CRC-16/CCITT-FALSE. Requests contain opcode, port, current 64-bit generation, 32-bit sequence and 32 payload bytes. INFO samples the board. TAKE requests a single port. FORWARD carries exactly one TP pod request, or one TL loader request on EXT. DROP withdraws the matching grant. DROP with port zero withdraws all requests. A random boot nonce and changing generation fence old USB work across resets, USB disconnects, grant expiry and interlock transitions. Each forwarded response must match both CRCs, opcode and originating request. These local-link tokens detect stale traffic. The host controls access to the USB device. [Byte layout](transport.py) · [Loader commands](../../loader/client.py)

The host grants AX09 motion through TL AUX_ENABLE with the loader boot, rising rail epoch and a fresh owner nonce. A cassette transfer keeps AX09 motor power off. After a normal finite move, TP RELEASE inhibits the pod before the loader drops its local motor permit. The gateway measures discharge below 1 V and checks the same spindle position. Emergency STOP, hard inhibit and lease expiry still cut power immediately.

On boot, USB disconnect, global stop/permit loss or an expired EXT grant, the carrier withdraws power and sends a tagged TL STOP to the independently powered loader. A valid reply must show stopped outputs, zero owner, cleared reconciliation and zero retained claim authorization. EXT motion remains inhibited while this acknowledgement is pending. Stand branches still use their own interlocks.

## Build and verification

The release targets the original non-W RP2040 Pico, with 2 MiB flash. Two separate Release builds produced the same 30,528-byte image. Verification reads the ELF vectors and sections, regenerates the flat binary, round-trips the UF2 and checks all 26 GPIO assignments plus the eight RX, direction and shift-register selections against the carrier. [Pico image](review/TriAct-Pico-hub.uf2) · [ELF](review/TriAct-Pico-hub.elf) · [Source and image hashes](review/TriAct-Pico-hub.json)

Use Arm GNU 13.2.Rel1, CMake, Ninja, and Raspberry Pi pico-sdk commit `bddd20f928ce76142793bef434d4f75f4af6e433` (2.1.1) including its pinned TinyUSB submodule. From the repository root, set `PICO_SDK_PATH` to that checkout and `PICO_TOOLCHAIN_PATH` to the Arm GNU installation directory. These commands only build and inspect files. [Raspberry Pi SDK release](https://github.com/raspberrypi/pico-sdk/releases/tag/2.1.1) · [Official hardware API](https://www.raspberrypi.com/documentation/pico-sdk/hardware.html)

```sh
export SOURCE_DATE_EPOCH=1740000000
for build in /tmp/triact-image-a /tmp/triact-image-b; do
  cmake -S triAct/firmware/hub -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release
  cmake --build "$build"
done
python3 triAct/firmware/hub/verify.py /tmp/triact-image-a --compare /tmp/triact-image-b \
  --sdk "$PICO_SDK_PATH" --prefix "$PICO_TOOLCHAIN_PATH/bin/arm-none-eabi-"
make -C triAct/firmware check
```

The native tests run the same carrier core, nine pod processes and the separate loader controller across Linux pseudo-terminals. They exercise branch exclusion, independent focus trips, stale grants, rail loss, expired host control, corrupted frames and EXT response correlation. The camera survey drives the same rack through BHMS and archives the original sensor arrays. The native rail model switches ideally between 0 and 12 V. A powered instrument is needed to measure voltage ramps, transceiver turnaround, connector end-to-end mapping, watchdog delay, deceleration and holding behavior under load. [Run the optical survey](../../console/OPERATING.md#drive-all-nine-pods-in-simulation)
