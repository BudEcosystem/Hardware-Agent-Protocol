# Gemko beam-selector optical reference

The high-play simulated cartridge reaches the camera at motor coordinate **+46** and returns to the ocular port at **−2**. These are released input-motor readings from a separately registered native fixture. Its initial ocular datum is zero. The crank stays within its original −18° to +18° CAD sector. With the original 0–42 motor registration, the same six-pulse transmission stops 0.463 mm short of the camera centre and 0.339 mm short on the ocular return. Both are outside the ±0.100 mm optical band. [Independent directional arrivals](review/beam-reference/arrivals.json) · [Original bounded failure](../design/remote-linkage/load_checkout/review/checkout.json)

## Use the registered virtual stand

Start the normal console and connect its MCP bridge. Open a session with the following arguments, then use the ordinary `set_optic` and `capture` tools. The HTTP equivalent is `POST /api/runs` with `source: "agent"` and the same options. The profile works with the native cassette option. [Console setup](OPERATING.md)

```json
{"goal":"Select the camera port and independently verify the return field","stand":"gemko","backend":"firmware","beam_reference":true}
```

The optional fixture has its own drive registration, six-pulse load and independent virtual selector witness at the distal slider. The agent receives “ocular”, “transit” or “camera”. It reads the AX08 UID, boot, motor coordinate, spindle encoder, hardware supply release and their transport epochs. Each one-pulse trim occupies a held AX08 lease and finishes with the motor supply off. The controller observes the motor and optical endpoints before and after every pulse. It stops on first arrival, requires an intervening transit, repeats the landing observation and checks the measured directional coordinate. A discrepancy invalidates the active journey. A repeated request at an already verified port reads the spindle without moving. [Controller](beam_reference.py) · [Registered fixture profile](review/beam-reference/registration.json)

A session writes accepted directional arrivals into `calibrations/beam-reference/<identity>.json`. The key covers the registered stand, mount, pod UID, load, firmware and commissioning evidence. Each save holds a file lock and merges the new direction into the current record. A new session checks its current source port and released drive datum before using prior arrivals. The public request accepts a boolean selecting the built-in fixture. Physical backends and other stand types reject this option. The standard Gemko profile continues to use 0–42 pulses.

## Bounds and physical commissioning

A separate metrology program steps the compiled native C transmission and reads an independent simulated crank dial. It previews each candidate on a disposable software copy to enforce the unchanged CAD sector, then records the motor coordinate on first arrival at the independently computed optical band. Four alternating legs gave +46, −2, +46 and −2 with zero simulated stalls or slips. The agent loads the pinned registration and the published directional results. Detailed metrology traces remain available for independent review. [Commissioning jig](../design/remote-linkage/beam-reference/qualify.py) · [Full simulated dial trace](review/beam-reference/metrology.json)

The largest downstream motion per pulse across the full metal-adjuster interval is conservatively bounded at **0.17147 mm**. With 0.200 mm total seat width, the sum of release overshoot and twice the optical edge uncertainty must be **strictly below 0.02853 mm**. This deterministic fixture assumes both are zero. The smallest CAD hardstop gap measured from the nominal seat centre is 0.179989 mm. For an approach from a newly verified inner transit edge, a worst-case single pulse still has more than 0.1085 mm clearance to the hard stop under those assumptions. An additional outward pulse from an already seated position can hit an adjuster. A two-pulse blind approach is unsafe at the ocular end. [Full stop geometry and adverse cases](../design/remote-linkage/load_checkout/review/beam-seek-bounds.json) · [Mounted stop pairs](../design/remote-linkage/beam/review/Stops-and-service.json)

A fitted instrument needs two independently observed downstream seat bands, including a valid transit state and a detectable sensor fault. Measure both window edges, stop locations, individual loaded and released one-pulse displacements, rebound, directional motor arrivals and repeatability on the actual fitted stand. Establish the optical meaning of each seat with fresh exposures. Include load direction, clutch/adapter changes, slip, temperature, operator disturbance and sensor uncertainty in the error budget. The spindle alone measures upstream motion. A cubic model, camera darkness or previous calibration cannot demonstrate a current physical seat. This release supplies a simulated instrument registration only.

## Reproduced evidence

| Fresh camera exposure | Motor coordinate at rest | Median native counts |
|---|---:|---:|
| Initial ocular | 0 | 200 |
| First camera | +46 | 506 |
| Returned ocular | −2 | 200 |
| Returned camera | +46 | 506 |

The public MCP session issued 46, 48 and 48 released one-pulse operations. Each exposure carries a distinct raw frame ID, camera operation and bracketing optical samples. The receipt includes the released spindle readings, VM-off readings, operation IDs and optical sequence for every step. [Public console receipt](review/beam-reference/public-checkout.json) · [Four raw 12-bit frames stored in uint16 arrays](review/beam-reference/frames.npz)

The native fault tests disconnected the distal control at the start, held it in transit after departure, stalled the actual simulated rotor under load, and disconnected the optical witness. All four runs refused another move and a new exposure, retained zero motor supply voltage and wrote no arrival. Additional tests challenge a reused optical observation, a gateway or sensor restart, and a port change just before the next pulse. The controller also refuses an impossible remembered arrival or mismatched pod UID before its first pulse. [Native regression tests](test_beam_reference.py) · [Stall receipt](review/beam-reference/faults/stalled.json) · [Detached-in-transit receipt](review/beam-reference/faults/unseated_after_departure.json) · [Learned arrivals across independent sessions](review/beam-reference/faults/persistence.json)

Run these commands from the repository root with the console's Python environment, a C compiler, the native rack dependencies, and the optional MCP adapter installed. The public checkout accepts an output directory for independent reproduction.

```sh
python triAct/design/remote-linkage/beam-reference/qualify.py
python -m unittest triAct.console.test_beam_reference
python triAct/design/remote-linkage/beam-reference/agent_checkout.py --output /tmp/triact-ax08-public-check
```
