# Retained six-slide exchange

The optional controller grips the selected slide while the cassette gate is still closed. It opens the gate only with the head seated. After delivering the slide it takes the empty head back to the same shelf, closes the gate and parks. A return trip begins with the empty head opening the destination and ends with the gate closing before the jaw releases. The stage clip takes custody before the jaw opens. Independent endpoint, shelf, single-sheet and custody signals govern each transition. [Compiled transfer sequence](retained_sequence.h) · [Physical first-pickup and cut study](../design/rotor-reader/first-pickup/README.md)

The TL/TS wire protocol keeps its frame sizes. TS byte 58 is the pickup revision. Zero identifies the original mechanism and one the retained option. The host binds the revision and physical boot to a custody journal, and the dock qualification includes that revision. A disturbed handoff leaves the inventory uncertain and requires inspection. Existing revision-zero journals retain their registration signatures. Physical enrollment of revision one awaits the fitted mechanism, proof of loaded retention and measured sensor and servo endpoints. [Installed loader](endpoint.py) · [Sensor installation, board files and cost](retained-witness/README.md) · [Native plant](retained_plant.py)

The public agent interface loaded the labeled ruled reference with five other slides in place, tested four illumination settings, compared ten original synthetic camera frames and returned the reference to its source shelf. In a second run the actual compiled hub dropped the loader supply with the slide 29.274 mm out. The simulated travel bolt held the slide and the host declined to replay the interrupted transfer. This experiment used an idealized 1.40 mm clip and stationary travel after power loss. A separate Blender study evaluates the proposed 1.27 mm stage clip and spring preload assumptions. [Replay and original frames](review/retained/session.zip) · [Replay summary](review/retained/session.json) · [Operator display](review/retained/activity.png) · [Geometry of the replacement cam](../design/rotor-reader/passive-handoff/stage/README.md)

The plant ran both directions at all six shelves, 30 cuts, a double sheet, a slipped shelf, two ineffective docked-jaw detents and a cut with the original spring gate. Each run used raw TL/TS frames with the compiled controller. Reproduce the protocol fixtures with `make -C triAct/loader retained-native` and `python3 -m unittest triAct.loader.test_retained_plant triAct.console.test_retained_cassette`. Replay the saved package with `python3 -m triAct.loader.retained_check`. Real glass strength, sensor mounting, loaded spring forces, compliance, gearbox fit and coast remain unmeasured. [Plant cases and assumptions](review/retained/plant.json)

## Bench pulse measurements

J11, J12 and J13 retain their existing 50 Hz outputs. The mechanical drawings give them different strokes. The Pico build takes six endpoint widths from an explicitly selected header. Pulses continue while the mechanism is handing the key to its passive lock. OFF removes the output requests. Holding force after a cut depends on the measured spring, key and geometry. [RP2040 implementation](rp2040/main.c) · [Example pulse profile](rp2040/retained-bench-pulses.h)

| Output | Example endpoints | Drawing movement |
|---|---|---|
| J11 jaw | GRIP 1382 µs, OPEN 1618 µs | 23.58° |
| J12 stage clip | CLOSED 1020 µs, OPEN 1980 µs | 96° with SC1 |
| J13 cassette gate | CLOSED 1338 µs, OPEN 1662 µs | 32.36° |

These are nominal logic-analyzer examples for the drawings. Establish direction, pulse-to-angle response, neutral, safe range, locked-contact window and loaded current on each fitted article, starting with the actuator uncoupled. Supply that instrument's header when building for it. Installing a calibrated header alone does not establish hardware qualification. [Gate, jaw and clip CAD](../design/rotor-reader/passive-handoff/) · [Qualification and bench image](review/retained/firmware.json)

Build with the Pico SDK and toolchain described in the loader README. Set `-DTRIACT_SPLIT_SUPPLY=ON -DTRIACT_RETAINED_CASSETTE=ON -DTRIACT_RETAINED_PWM_PROFILE=/absolute/path/to/profile.h`. The supplied UF2 was reproduced in two independent build directories with the bench header. [Bench UF2](review/retained/loader-retained.uf2)
