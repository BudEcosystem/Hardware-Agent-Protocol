# First pickup from a fully stocked cassette

**Hold for mechanical redesign and cut-power testing.** A local cut on the gripper nose clears the centered slide one shelf above it. The source cassette opens the front stops on all six shelves together. An untouched slide can then move toward the loader mouth before a jaw holds it. A second fault occurs if the spring closes the gate on a partially withdrawn slide. Keep the previously reviewed compact workstation as the layout and cost baseline. [Frozen transfer-dock donor](../transfer-dock/README.md) · [Editable comparison assembly](review/First-pickup.blend) · [Dimensioned shop study](review/Throat-study.pdf)

## What bounds the glass

For a centered, square 75 × 25 × 1 mm glass, the original closed tooth allows 0.22 mm toward the opening and the opposite stop allows 0.40 mm toward the back. Raising the comb 3.75 mm clears the outgoing ray for every shelf. The rear stop still acts, but the front then has no positive limit. Shaking, tilting or dragging a loose slide invalidates any bound based only on the original closed pose. In the original dock the next centered shelf touches the gripper at a common face. A 0.001 mm displacement inward separates the surfaces and 0.020 mm outward gives a true overlap. [Original registered cassette](../../magazine-travel/README.md) · [Six-position contact evidence](../transfer-dock/review/six-slots.json)

The candidate brings a pair of stationary mouth tines to the stock face on five inactive shelves. A single 10.02 mm high window at Z156 admits the jaws and selected slide. Both ends of each tine have an 0.85 × 1.30 mm lead. The selected shelf keeps its own stop until the jaw seats and grips. Twelve tapered shelf liners give a nominal 25.18 mm throat. The drawing identifies the inspection datums. [Keeper and liner STEP index](cad/index.json) · [Stock tolerance calculation](review/stock-bounds.json)

| Proposed measured acceptance band | Conditional result |
|---|---|
| Width 24.90–25.10 mm, length 74.90–75.10 mm, undamaged edges, model thickness 1.00 mm | Minimum total transverse running clearance 0.040 mm |
| Finished throat 25.14–25.21 mm over ≥44.50 mm of effective guidance | Maximum absolute modeled yaw 0.3992°, lateral displacement at the jaw ≤0.305 mm |
| Up to 0.050 mm jaw datum error, 0.025 mm pad error and an additional 0.050 mm loaded-profile reserve; width and available side play vary together | Worst leaf demand 0.860 mm of 0.900 mm stroke, leaving 0.040 mm |
| Original closed tooth and rear stop ±0.035 mm; fixed keeper ±0.025 mm and ≤0.050 mm deflection | At least 0.078 mm between the recapturing tooth and a skewed registered stock end; at least 0.067 mm from front-to-back pinch |

These are proposed go/no-go gauges on the fitted cassette and stock. The analysis assumes parallel rigid guide faces, intact glass and a flat 1 mm slide. A bulky label, coverslip overhang, dust or chipped edge can consume the margins. A 0.001 mm clearance test separates exact nominal keeper registration from material overlap. [Parameter calculation](bounds.py)

## Working motion

The head still uses the original 94 mm final X approach and 112 mm side transfer. The candidate relieves the existing nose and slider guide, lengthens the heel by 1.20 mm, narrows the two heel leaves to 1.40 mm and adds a rigid stop after 0.51 mm deflection. A common six-tooth shutter first descends 2.00 mm, then rotates 42° over another 1.61 mm. A final 0.14 mm of axial travel gives a 3.75 mm total stroke. Its shaft runs in two fixed journals and an equal-arm 14.25 mm rocker inverts the existing upward input. The new stamped and machined parts have an editable source, STEP solids and actual motion drivers. The near-side M2 screw and its original captive nut move 7.00 mm inboard to keep the cassette and receiver reliefs separate from the new fastener seat. Both original locating dowels remain. [Solid geometry](turn_gate.py) · [Native build and motion](pickup_model.py) · [STEP part names](cad/index.json)

| Changeover on an occupied rack | State needed before motion continues |
|---|---|
| Retrieve a slide | Approach the selected shelf with the comb closed. Verify the locked shelf, X at slot, jaws gripping one glass. Open and prove the physical gate. Withdraw with grip maintained. |
| Return a slide | Prove selected shelf empty and gate open. Seat glass against the rear datum; keep jaws closed until destination presence/seat and the closed gate are proven. Open jaws and retract. |
| Index or recover | Verify the glass stowed, jaws open and withdrawn, and physical gate closed. Retain the existing independent index brake, stage park and XY-dock permits. |

The saved animation illustrates this alternative sequence. The released loader currently opens the gate before X enters during pickup and opens the jaws before the gate closes on deposit. Its X-slot guard specifically requires GATE_OPEN. The thermal/current budget, link force, cam play, endpoint switches and this new movement sequence still need a matched first article. Any gate switch used for admission must observe its physical output, independently of the upstream input. [Existing loader sequencer](../../../loader/loader.c) · [Existing servo wiring](../../../loader/electronics/README.md)

## Reopened native checks

All six fully populated shelf cases passed the 312-frame working exchange and the return, for 1,872 poses. Five inactive slides remained in the cassette alongside the actual sixth payload. The only coincident faces in the test groups were mount seats and centered stock against the fixed keeper. A 0.001 mm inward displacement clears those five glass contacts. Twelve continuous X traversals cover the 94 mm approach and withdrawal, loaded and empty; twelve continuous Y traversals cover the retracted 112 mm side transfer. The machined upper nose leaves at least **1.086 mm** to the shelf above with the proposed stock limits, ±0.20 mm in neighboring stock elevation and 0.10 mm adverse tool placement. This is a lower bound on the next-shelf nose problem under those conditions. [Six-slot summary and artifact hashes](review/study.json) · [Continuous transfer checks](review/linear-sweeps.json) · [Nose section calculation](review/nose-clearance.json)

A first continuous triangle-sweep screen flagged the long cassette/keeper stroke. A separate double-precision separating-axis test checked the actual triangles through all 37.50 mm of Z travel and every simultaneous X and Y offset within ±0.30 mm. It found zero intersecting triangle prisms at that bound. Increasing both allowances to ±0.50 mm produced 1,480 intersecting prism/triangle pairs, supplying a geometric negative control. The cam, fork, yoke and journals were also checked at 76 positions (0.05 mm input increments) with OpenCascade. No solid volume exceeded the 0.00001 mm³ reporting threshold between the moving steel parts and their frame. Running fits, friction, loaded stiffness, vibration and grip on real glass still need physical measurement. [Continuous index margin](review/index-margin.json) · [Independent stock contact check](review/index-contact.json) · [Gate solid check](review/gate-solids.json)

## Interrupted transfer

The native cassette has a spring-return, power-to-open comb. The loader carrier actually exposes a three-wire, gated 5 V servo connection at J13; the jaw uses the same supply at J11. An optical gate or jaw indication alone cannot sustain the glass or oppose the closing spring after a cut. In the comparison, stop the slide after 30 mm of withdrawal while it still spans the gate. The fully returned tooth intersects the actual 75 × 25 × 1 mm glass envelope by **0.900 mm³**, centered at world (−118.02, −134.80, 156.00). The return path enters the glass over roughly the last 1.1 mm of input travel. A grip-first software change alone cannot remove this contact. [OpenCascade contact samples](review/gate-solids.json) · [Original gate spring and travel](../../handling.py)

A production acceptance design needs a passive gate keep-clear while glass occupies the mouth and unpowered support or a positively latched grip throughout both transfer directions. A self-locking gate drive must include a hand-release route for interrupted slides and independently readable output state. Pull power with dummy glass at multiple crossings and both handoffs, record the stopped positions and peak edge force, and verify intervention keeps the glass retained without pushing it into a hard stop. Also test six actual stock levels with high/low thickness, yaw, static friction and maximum allowed incomplete insertion. The profile must inhibit motion whenever the jaw, tooth or destination state is unproved.

## Quoting scope

Request separate first-article prices for one welded stationary two-tine mask and backing plate, four M3 × 20 fasteners, twelve fitted guide strips, two heel leaves with one heel/stop, local machining on the existing jaw/guide, one six-tooth rotor, two journals, a cam frame, a rocker with two output rollers and an input yoke, four M2 cheek screws, and the cassette/receiver pocket and moved existing fastener. Add actuator matching, direct gate-position feedback, passive glass retention, qualification and loaded cut-power testing as open RFQ lines. Allow for stock sorting and inspection on all six levels. Existing actuator, cassette, index brake and registered dock retain their own package and budgets. This drawing is for engineering quotation; monetary values and unattended production acceptance await the measured implementation.

## Reproduce the engineering evidence

Build the individual solids with CadQuery, run the native Blender patch against the stated unmodified donor, then reopen it to run the checks. Blender 4.5.16 and the repository's CadQuery environment were used.

```sh
python parts.py
blender -b --python-exit-code 1 -P pickup_model.py
for slot in 1 2 3 4 5 6; do
  blender -b review/First-pickup.blend --python-exit-code 1 -P screen.py -- --slot "$slot" --full
done
blender -b review/First-pickup.blend --python-exit-code 1 -P linear_sweeps.py
blender -b review/First-pickup.blend --python-exit-code 1 -P index_contact.py
blender -b review/First-pickup.blend --python-exit-code 1 -P index_margin.py
blender -b review/First-pickup.blend --python-exit-code 1 -P nose_bound.py
python check_parts.py
python bounds.py
python drawing.py
python summarize.py
```
