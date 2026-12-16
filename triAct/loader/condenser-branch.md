# Adjusting the condenser between slide exchanges

On the original loader carrier, port 9 feeds both the glass-handling motors and the condenser motor. The stage lock permits glass handling only at the exchange position. To inspect a field elsewhere, the proposed adapter gives the existing condenser drive its own switched motor feed. One attached AX09 drive still operates the same knob. Its logic and encoder remain available between moves. [Carrier and wiring](electronics/README.md) · [Editable adapter](../electronics/condenser-branch/adapter/adapter.kicad_pro) · [Socket shim](../electronics/condenser-branch/shim/)

| State confirmed at the dock | Motor power available through port 9 |
|---|---|
| Pin held in receiver and stage restrained | Glass handling on a new loader lease |
| Pin fully retracted and glass mechanisms stowed | Condenser on a new AX09 lease |
| Pin moving, conflicting proof, or lost local supervision | Both motor paths inhibited |

The adapter takes switchable power upstream of the glass cut. Two series PhotoMOS relays switch that power from independent witnesses on the X/Y relay pair. A voltage supervisor measures the branch after those switches. The loader reads glass voltage on GP6, the hard chain on GP7 and condenser voltage on GP28. The hardwired condenser gate also requires a positive local request and valid, exclusive voltage proof. The old carrier’s original J2.1 permit and J2.7 power stop at the adapter. The existing tile, encoder, UART and logic/return connections remain in use. The public loader inventory reports both voltage-good booleans and the local condenser permit. Both voltage-good signals being low means neither has reached the motor-ready threshold. The dock supervisor needs separate voltage measurements at the actual loads before admitting pin travel. [Circuit limits and single-fault cases](../electronics/condenser-branch/review/electrical.json) · [Dock interposer](../electronics/dock-interposer/README.md) · [Motor-voltage supervision](../electronics/dock-supervisor/review/verification.json)

## What the agent did

A client loaded a ruled reference slide through the console. It invoked the public MCP field-tuning tool, which tried four combinations of iris and condenser position, chose the setting with the highest repeatable edge score and verified it in a fresh pair of images. The client then returned the slide to shelf 1. In this synthetic optical setup the best setting was 68% iris and 0.5 mm condenser. All ten native frame payloads have independent image hashes and actuator readings at exposure. The loader supply stayed off throughout each condenser adjustment. Its supply came back on for the final slide return, and the custody ledger advanced twice. [Four fields and supply traces](review/condenser-branch/field-and-supplies.png) · [Raw frames, actuator readings and job events](review/condenser-branch/field-run.zip) · [Replay result](review/condenser-branch/field.json)

The fault test freezes the loader process while AX09 is actually enabled. The independent compiled hub drops power on loss of the locator heartbeat and refuses direct grants for X, Y and port 9. After communications resume, the pod reports below 1 V and the loader reports its local permit off. The local controller tests also inject simultaneous voltage-good inputs, loss of the hard chain and stale ownership. The camera, motion plant, contacts and voltages used in these tests are simulated. [Frozen-controller regression](test_stage_dock.py) · [Native serial faults](test_loader.py) · [Interrupt-level electrical checks](test_index_gpio.c)

## Reproduce the field run

From the repository root in the console Python environment, use the following commands. The replay reads the saved archive and recomputes the four scores and the winner using the raw pixels.

```sh
python -m unittest triAct.console.test_condenser_branch triAct.loader.test_stage_dock
python -m triAct.loader.condenser_check
python triAct/loader/verify.py
```

The separate 21,660-byte RP2040 image requires the shim and split supply wiring. Two clean Release builds with the Pico SDK 2.1.1 and Arm GNU 13.2.Rel1 reproduced its binary. The stock shared-supply release reproduced its own previous binary with the option off. To repeat the split build, put the Arm tools on PATH and set PICO_SDK_PATH to the SDK checkout. [Reviewed UF2](review/condenser-branch/loader-split.uf2) · [Source and image hashes](review/condenser-branch/firmware.json)

```sh
export SOURCE_DATE_EPOCH=1795305600
for build in /tmp/triact-split-first /tmp/triact-split-second; do
    cmake -S triAct/loader/rp2040 -B "$build" -G Ninja -DTRIACT_SPLIT_SUPPLY=ON
    cmake --build "$build"
done
python triAct/loader/verify.py --split-builds /tmp/triact-split-first /tmp/triact-split-second
```

## Conditions to check on the Gemko

At the modeled 0.5 A load the adapter needs at least 11.55 V at J24.5 to cover worst-case switching, cable and eFuse losses and reliably cross its local supervisor pickup. The circuit specification calls for 11.60 V or more under load on the first article. Measure this with the actual harness and confirm that each branch and actuator loses torque when its upstream permission is removed. The Panasonic switches are rated for 0.5 complete on/off cycles per second. Their control is the change of dock mode. The dock supervisor enforces 2.1 s between X/Y assertions and inhibits immediately on a fault. Measure the rate at the actual relay contacts, along with discharge, coast and the real interval before the pin may enter. The shim raises the Pico by 13.51 mm in the reviewed mechanical model. The cable, USB access, closed shell and separate active-board mounting need a fitted check. Confirm that the cassette supports loose glass without torque throughout pickup and return before commissioning unattended transfers. [Power simulation](../electronics/condenser-branch/review/supply.json) · [Installed stack study](../electronics/condenser-branch/review/stack-fit.json) · [Panasonic switching data](https://industry.panasonic.com/global/en/products/control/relay/photomos/number/aqz202) · [First-pickup study](../design/rotor-reader/first-pickup/) · [Build estimate](../design/remote-linkage/COST.md)
