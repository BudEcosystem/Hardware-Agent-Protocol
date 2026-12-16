# AX07 and AX08 under load

The compiled nine-pod rack completed both optical motions under light synthetic drag. A stronger directional detent stopped the iris and selector at different crank angles. A weak cup let the iris spindle finish while the aperture remained open. With the tighter cartridge’s nominal reversal clearance, the selector missed the camera seat on its first and return approaches. All refused acquisitions produced zero frames for the requested setting. [Native receipts](review/checkout.json) · [Original 256 × 256 uint16 frames](review/frames.npz)

| Native trial | Independent result |
|---|---|
| 0.10 N forward, 0.13 N reverse, zero play | Median pixel counts were 2,949 with the iris open, 585 narrowed, 200 with the port at ocular, and 585 after returning to camera with the same narrow iris. |
| 0.30 N reverse iris detent, zero play | Closing from the open setting stopped at physical pulse **+58**, where the assumed load reflected **3.204 mN·m** against **3.176 mN·m** available. Fifteen blocked motor steps tripped native following fault 5. The independent iris value was 91.78% against the 20% request. |
| 0.30 N reverse selector detent, zero play | Returning toward ocular stopped at physical pulse **+30**, with **3.215 mN·m** reflected at the spindle and the pushrod at 4.541 mm between its seats. Fifteen blocked steps tripped fault 5. The camera rejected a direct capture. |
| Same strong iris detent, reduced grip threshold | The spindle reached the requested **−23**, but the knob stayed at **+63** through 86 simulated slipping steps. The independent optical setting was **95.40%**. The setting failed despite a healthy encoder and the follow-up request required a new reference. |

All three failures left the native hub with no active drive, the pod motor permit clear and VM at 0 mV. The iris can remain stable at an intermediate opening. A separately labeled diagnostic image showed the actual partial opening after each iris failure. The selector permits a raw exposure only when its optics are settled. The last registered port string can retain its previous value between seats, so a valid stop requires the independent settled indication. [Per-operation identity, power, encoder, distal state and image hashes](review/checkout.json)

## Reversal with the tighter cartridge

The nominal motor-to-cup reversal is **4.39831°**, made up of **3.57708°** motor-to-spindle and **0.82123°** spindle-to-cup. The calculation subtracts the independent encoder-sleeve play from the measured handwheel-to-cup value to obtain the cup contribution. The test assumes the encoder sleeve remains clamped. At 0.85° per command pulse, the total is 5.17 equivalent pulses. Rounding the two interfaces outward separately gives five upstream and one downstream pulse, with both native gaps initialized at their model midpoints. The host’s own play and cup slip could add more. [Native fit data](../../service-fit/review/fit-limits.json) · [Load topology](../../../firmware/load_plant.c)

The standard Gemko `set_optic("beam_path","camera")` stopped on its first failed optical readback and left the axis requiring a new reference. A separate characterization used three predeclared raw movements within the same registered 0…42 window. Each call ended with a native receipt and a power-off witness. Downstream position was read only for verification. All three attempts to acquire a frame between seats failed.

| Requested motion | Actual knob pulses | Actual pushrod | Distance to requested physical seat |
|---|---:|---:|---:|
| First camera approach, +42 | +38 | 5.49452 mm | **0.46253 mm** |
| Ocular return, −42 | +2 | 0.33914 mm | **0.33914 mm** |
| Second camera approach, +42 | +38 | 5.49452 mm | **0.46253 mm** |

The fixture camera seat is at 5.95705 mm, the ocular seat at 0 mm, with a ±0.10 mm tolerance. The rack retained the original motor limits throughout. These results describe the uncompensated setting command and the separate straight round-trip characterization. [Source settings and seating model](../../../console/remote_optics.py)

A second virtual stand registration used an independent commissioning sweep. It reached both seats with the same six pulses of mechanical play and released the motor for an optical reading after every pulse. The camera and eyepiece arrivals repeat at motor coordinates +46 and −2 for that cartridge. The standard 0…42 profile remains the reference for the failures above. [Public run and four camera captures](../../../console/review/beam-reference/public-checkout.json) · [Independent directional measurements](../../../console/review/beam-reference/metrology.json)

Over the full range between the modeled metal stops, one command can move the selector by up to 0.17147 mm. Two starting positions in the geometric audit show how the motor can reach an allowed bound while the selector remains outside its 0.20 mm seat. The study also locates starting positions where one extra outward pulse after seating would hit the mechanical stop. [Reproducible geometric audit](seek_bounds.py) · [Distances and counterexamples](review/beam-seek-bounds.json)

## Mechanical assumptions

- The native `DriveLoad` plant receives one knot per registered physical knob pulse. The AX08 resisting torque equals axial selector force times pushrod travel per crank radian. AX07 uses tangential force at the 30.6757 mm CAD lever tip times the absolute lever-to-crank angular derivative. N·mm equals mN·m. The unit tests compare both derivatives against differences in actual terminal positions. [Shared CAD leverage calculation](../load_envelope.py)
- Forward drag is 0.10 N and reverse drag is 0.13 N. The stronger reverse force ramps to a 0.30 N plateau, holds and then returns to 0.13 N. The ramp/plateau/ramp breakpoints in physical knob pulses are 38/45/65/70 for AX07 and 18/24/37/42 for AX08. These forces and widths are sensitivity assumptions for the ruled-glass fixture. They are unmeasured on the Gemko.
- The configured drive period is 4 ms, or 250 eighth-steps/s, equivalent to 31.25 full steps/s. The assumed motor start/run capacities are 1.6/1.5 mN·m at this rate. The 45/17 reducer and 80% gear efficiency give 3.176 mN·m of running spindle capacity. A separate 80% external efficiency is applied once. The normal grip limit is 4.0 mN·m and the weak-grip trial uses 2.9 mN·m. The force trials set both extra breakaway and play to zero. The manufacturer’s 5 V, 30 Ω graph describes an L293D drive and the listed 2 mN·m is holding torque. Running force, directionality, backlash, grip and thermal margin on the installed drive require physical measurement. [NMB motor data](https://nmbtc.com/parts/pm15s-020_bi_5v/) · [Manufacturer’s drive conditions and reference curves](https://nmbtc.com/wp-content/uploads/parts/documents/PM15%20data%20sheet.pdf)
- The controller receives ordinary BHMS axis and optics reports. Verifiers read commanded, rotor, spindle and knob counters separately from the private native fixture. Accepted frames come from the geometric target camera. Diagnostic frames remain individually tagged in the archive.

## Reproduce

Use the repository’s console environment with the native rack and SimLab dependencies. The checkout launches six independent local rack fixtures for the five scenarios and uses the existing compiled firmware through BHMS. A new run generates new operation and frame identities. [Console environment setup](../../../console/README.md)

```sh
d=triAct/design/remote-linkage/load_checkout
triAct/console/.venv/bin/python "$d/checkout.py" --out /tmp/triact-load-checkout
triAct/console/.venv/bin/python -m unittest discover -s "$d"
```

The two focused tests check the virtual-work derivatives, modeled obstructions and rounded mechanical play. They also independently hash the published frame pixels and verify the failed-qualification and round-trip receipts.
