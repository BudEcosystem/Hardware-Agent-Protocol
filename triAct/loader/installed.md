# Installed cassette service

The device `triact-loader` controls the actual shared hub's port 9 over the TL/TS wire protocol. It reads positive seat, empty, clamp, stage-safe, brake and index signals. The labels in its inventory come from the operator's physical slot registration. The controller has no barcode reader. Only the indexed shelf is electrically observed. The other five identities depend on that registration, the rack contact staying closed and previously witnessed transfers. The loader reports a random per-boot witness. Physical port identification during commissioning binds the service to this instrument. [Endpoint](endpoint.py) · [Sensor pins](electronics/connections.csv) · [Firmware state machine](loader.c)

## Commission a cassette

With motor power withdrawn, park the carriage, close both retainers, engage the brake, empty the stage and gripper, and inspect all six shelf labels. Read the physical hub's current loader boot over its already identified USB serial port.

```sh
python -m triAct.firmware.hub --tty /dev/ttyACM0 inspect --loader
```

Create a profile from the live 16-digit hexadecimal `controller_boot`. The following labels and boot illustrate the file format. Keep the state directory private to this registered cassette and instrument.

```json
{
  "cassette_id": "rack-013",
  "registration_id": "microscope-04-commissioning-027",
  "controller_boot": "0123456789abcdef",
  "slots": ["slide-A", "slide-B", "", "calibration-01", "", ""],
  "stage": ""
}
```

Start the service with the profile and a durable state directory. Add the rotary port profiles with repeated `--profile` arguments to share the same exclusive tty. The CLI publishes a Unix socket under `triact-loader` in `ports.json`. On first registration it compares the boot, zero motion-rail witness, selected shelf, stage, open empty jaws, rack and braked/closed state. Apply the physical custody reconcile key once at the witnessed park after the hub's startup STOP has finished. The local hard-latch reset at J3 is separate. [Hub CLI](../firmware/hub/__main__.py) · [Front-end wiring](wiring.md)

```sh
python -m triAct.firmware.hub --tty /dev/ttyACM0 serve \
  --loader-profile /path/to/cassette.json \
  --state-dir /path/to/commissioned-state --sockets /path/to/sockets
```

## Observe and transfer

1. Read the BHMS property `inventory` with `fresh=True` and require a valid observation. It reports six `registered_slots`, the last journaled `slots` and `stage`, the cassette/registration IDs, a monotonic journal `revision`, `uncertain`, `reason`, raw `sensors`, controller `phase` and `action`, `controller_boot`, `custody_epoch`, `claim_ready` and the two evidence descriptions. An interrupted transfer leaves the last committed labels visible with `uncertain=true`.
2. Obtain a BHMS lease on `triact-loader`. Invoke `transfer_slide` with `direction` equal to `load` or `return`, the exact registered `slide_id`, physical `slot` from 1 to 6 and `expected_revision` from the fresh inventory. Each action uses a new operation key and independent native claim. The physical stage-safe signal, registered source/destination, positive station witnesses and exclusive EXT grant must agree. The frame sequence is bounded and leased. Keep the BHMS lease active for the whole operation.
3. A completed operation returns `operation`, `slide_id`, `slot`, `direction`, `revision`, native `command_sequence`, `terminal_sensors`, `controller_boot`, `reported_landed` and `rail_off`. The service verifies the landing, open empty jaws, closed retainers, selected shelf, local owner release and downstream motion supervisor off before it commits the receipt. The SQLite receipt also stores the controller's phase, output and raw contacts at each observed phase transition. A second call with the same operation key retrieves the durable result. A new load/return requires a new grant and current inventory revision.

A normal load closes with all outputs off. Housekeeping RAM retains eligibility for a future claim only after a clean landing and release. In between operations the firmware samples the parked carriage, gripper, stage and slot occupancy, selected index, brake, rack, hard-chain and I/O health. Normal motion-rail withdrawal and optical head movement may occur during imaging. The stage-safe input must assert at the next transfer. A changed parked witness latches a discontinuity counter and cancels eligibility. A held reconcile key cannot rearm after STOP, reset, an interrupted command or a change in those witnesses. A physical reset/reconcile does not issue a movement. A short sensor glitch shorter than the controller sampling interval can escape detection. [Power and sampling](rp2040/main.c) · [Guard logic](loader.c)

## Stop, restart and recover

Use BHMS `operations/cancel` for the active operation or a device-scoped `stop`. The endpoint fences subsequent transmissions, drops its own EXT grant and sends TL STOP. A quiet or lost host also leaves the independent hub and loader lease deadlines running. Motion-rail withdrawal after a clean release keeps housekeeping alive. Loss of power during an owned action trips the loader. A physically separate NC pole on the global STOP may also be wired in series with the loader's local J3 stop chain for a direct hardwired path.

A short index fault can leave Z holding stationary while the spring brake reseats. STOP or loss of hard permit withdraws that torque immediately. Treat an interrupted index as unregistered until the cassette is physically supported and its lock, position and inventory are checked. [Brake contacts and commissioning](wiring.md#index-brake)

Before sending a transfer command, the service durably marks custody pending. It clears the marker atomically with the verified receipt. Interruption, uncertain replies, observed boot change or a latched parked-custody change leave the journal uncertain. A controller reset starts a new boot. Restore service by inspecting the stage, gripper, brake, cassette and all labels, returning the apparatus to the specified empty-stage registration state, and recording a new registration/profile and state directory. Preserve the previous journal with the interrupted operation. An idle stop with unchanged physical custody can instead be recovered by checking the unchanged inventory and applying the physical reconcile key. No step automatically reissues an interrupted command.

Run `python -m unittest -v triAct.loader.test_endpoint triAct.console.test_rack_cassette` from the repository with the BHMS SDK and console dependencies installed. The former sends real SDK calls through a Unix socket, the native hub and loader serial processes, including cancellation, a lost custody witness, restart and duplicate operation replay. The latter uses the installed geometry emulator for independent custody, including multiple materials in one commissioned session. No physical stage, cassette, sensor or motor was exercised. [Installed SDK regressions](test_endpoint.py) · [Geometric integration checks](../console/test_rack_cassette.py)
