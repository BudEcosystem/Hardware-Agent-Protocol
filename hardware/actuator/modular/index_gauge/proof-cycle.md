# Proving an index with the existing flag

The operator now provisionally reads each index, moves the same flag to both sides of the station and reads the sensors again. At the index, only the web beam should be dark. On either side, only the aperture beam should be dark. Both channels at the other station should remain light. No new moving part, amplifier or protocol field is required. The earlier two-point routine remains available with `--proof point`. [Flag and line PCB](line_board/README.md) · [Fixture plan](PLAN.md)

## Why two sides

A 3.5 kΩ series resistance in the B web conductor can make a lit beam report dark. In the control run the fixture slips 90° as it reaches B. At the index, the actual flag misses both beams. The electrical signals still match a registered flag. A real Qwen checkpoint decision accepted this false registration. Moving to the neighboring witness position exposes the mismatch.

A single witness position also admitted a different fault. Swapping the web and aperture channels at B while slipping the fixture +2.8° gives the expected electrical responses both at the commanded index and at 27.2°. The second side at 32.8° breaks that agreement. The paired procedure rejected both fault cases before completing the cycle. [Static false pass](results/proof-check-point/trial.json) · [Single-witness false pass](results/proof-check-single/trial.json) · [Degraded cable](results/proof-final-resistance/trial.json) · [Swapped channels](results/proof-final-swapped/trial.json)

The angle comes from ray intersections with the reopened STEP mesh. Across five beam radii (0.2–0.6 mm) and three independent tangential setup errors per beam (−0.5, 0 and +0.5 mm), the opposite beam signature was fully clear or fully obscured on all nine rays at offsets from 1.45° through 4.15° on either side. The midpoint is **2.8°**, with 1.35° to each sampled end. [45-case geometry sweep](results/proof-geometry.json)

A separate whole-revolution search allowed ambiguous switching on partially obscured beams and ±0.10° independent pose error. It tested 7,200 shaft offsets at 0.05° increments and 2,001 nominal web-cable resistances from 0 to 20 kΩ, with and without channel transposition. Resistances producing the same pair of digital outputs share one calculation. Across these cases, the only admitted paired signature had normal channel order and a shaft offset within ±1.45°. A healthy-looking input still occurred up to 1.15 kΩ in this nominal model. The procedure verifies optical response at the measured poses. Measuring cable resistance, physically calibrating angle or detecting a fault that changes between poses requires additional evidence. [Offset search, resistance intervals and assumptions](results/proof-coverage.json)

## Assembly motion and time

| Procedure | Settled angles from park, degrees | Travel | Simulated motion | Sensor windows |
|---|---|---:|---:|---:|
| Index only | −15, +30 | 60.0° | 8.002 s | 0.3 s |
| One side | −15, −12.2, +30, +27.2 | 62.8° | 10.320 s | 0.5 s |
| Both sides | −15, −17.8, −12.2, +30, +32.8, +27.2 | 74.0° | 13.444 s | 0.7 s |

The paired inspection ends at **+27.2°** after observing the B witness. Production work that must finish at the exact index needs a separate return and fresh evidence. The MuJoCo runs use the installed offset mass and the existing trajectory collision and torque screens. Host, network and inference latency add to these simulated times. The native Blender scene now follows the simulated shaft trajectory at 25 frames/s, with markers for the parked check and all six readings. Seven working-point positions were read back from the saved file. [Motion and test receipts](results/proof-replay.json) · [Blender scene](cad/index-station.blend) · [Working-point readback](cad/blender-readback.json)

## Agent behavior and qualification

On a direct tool-calling attempt, the local Qwen model reported success after five of the six moves in a healthy installation. On another, it reported success with the channels swapped. The evidence checker denies qualification in both cases. An inspection now qualifies only with the full ordered route, completed leased moves for the enrolled assembly and fresh, matching measurements from the station at every pose. The fixture's monitored client also withholds the next motion on a mismatching reading. A deliberately issued next-pose request after a failed A reading reached no upstream operation. Other HMS clients require their own enforcement. [Truncated direct-tool trace](results/proof-qwen-healthy/trial.json) · [Refusal and upstream receipts](results/proof-refusal/trial.json)

In the checkpoint runs the host discovered and bound the two devices, formatted MCP calls and requested fresh readings. The real local model selected whether to proceed from each reading. The monitor checked that choice before dispatch. The held-out electrical fault and shaft clock were visible only in the experiment records. Independent replay reconstructed each raw ADC burst using the optical mesh and a separate electrical network solution. Of the three final monitored runs, only the complete healthy route qualified. [Healthy run](results/proof-final-healthy/trial.json) · [All decisions and replays](results/proof-replay.json)

The new Claude requests and a separate provider model-list check returned HTTP 401. The live results here use `qwen3:4b-instruct-2507-q8_0` on the local Ollama service. Earlier Claude receipts for the original wiring study remain in the electrical design package. [Ollama structured response format](https://docs.ollama.com/capabilities/structured-outputs)

## First article

Trace the beam pair across both witness positions using an independent angular reference. Measure the actual angular intervals, amplifier hysteresis, backlash on each reversal, cable resistance and terminal settling. Repeat the missing flag and transposed-channel cases. Protective stopping time and industrial duty rating require separate qualification. The microscope uses independent X and Y displacements for its own commissioning check. [Microscope results](../workcell/results/stage-identity/README.md)
