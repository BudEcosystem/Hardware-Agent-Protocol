# Steady illumination for the two distal readers

AX07 and AX08 each use one white 5 mm lamp with its own **220 Ω, ¼ W resistor at the source end** of the cable. Both branches take steady DC from the workstation installation’s protected 5 V accessory feed. Each UB0240 retains its standard USB data and power lead. The lighting harness has no electrical connection at either camera and needs no PCB or software output. Confirm the spare 5 V feed at installation. [Distal-reader budget](../../design/distal-reader/COST.md)

## Wire list and purchase lots

| Item | Quantity fitted | Purchase basis for one workstation |
|---|---:|---|
| D7, D8, Robomart RM000803, two-lead 5 mm white lamp | 2 | One 10-pack ₹21–₹24 incl GST. Vendor lists a clear lens and supplies no die grade or package tolerance. Each head needs a matte diffuser and the incoming checks below. [Lamp](https://robomart.com/product/white-round-led-transparent-5mm-dip-pack-of-10/) |
| R7, R8, 220 Ω ±5% axial ¼ W | 2 | One 10-pack ₹5.60 incl GST. Use a part documented at 0.25 W to 70°C, with absolute temperature coefficient ≤500 ppm/°C in this resistance range. Gauge resistance and retain its lot or supplier documentation. [Indian lot](https://www.rytronics.in/product/220-ohm-resistor-1-4-watt-pack-of-10pcs/) · [Yageo CFR-25JR-52-220R grade](https://www.yageogroup.com/component-documentation/download/specsheet/CFR-25JR-52-220R) |
| Two-core flexible red/black tinned copper, 26 AWG | Two branch runs and a common pigtail cut from 2 m total | ₹14/m regular, ₹12.59/m shown on sale, incl GST. Measure required lengths and leave service slack at each clamp. [Wire](https://roboticsdna.in/product/2pin-26awg-tinned-1-1amp-copper-insulated-pvc-red-black-wire-1meter-continues/) |
| J7, J8, keyed two-pole inline connector with mated pigtails | 2 mated pairs | RoboticsDNA RDNA-B465.1, two pairs ₹30.97 incl GST. Confirm pin correspondence on both plug halves by continuity. [Service leads](https://roboticsdna.in/product/2-pin-jst-sm-connector-male-female-2-pairs/) |
| Source termination, solder/splices, heat-shrink, two diffusers and retention | 1 set | Workshop consumables from the existing light-branch allowance. Use a strain-relieved source termination compatible with the actual regulated outlet. |

At regular wire price and ₹24 per lamp lot, the purchasable lots above cost **₹88.57** before delivery. The **₹150–₹450** existing allowance for both branches leaves ₹61.43–₹361.43 for termination, diffusers and consumables. The lot quantities cover one installation. Incoming rejection, extra wire, freight or provisioning a missing protected outlet can change landed cost. [Cost basis](../../design/distal-reader/COST.md)

| Source and wire | AX07 iris | AX08 selector |
|---|---|---|
| Protected +5 V | +5 V splice → R7 → J7.1 red → D7 anode | +5 V splice → R8 → J8.1 red → D8 anode |
| Lighting return | D7 cathode → J7.2 black → return splice | D8 cathode → J8.2 black → return splice |

Label the two detachable pairs **IRIS LIGHT** and **SELECTOR LIGHT**. Mount the resistors next to the protected supply, ahead of the outgoing field wires. Insulate each lead independently, relieve strain on the jackets and leave the resistor bodies able to dissipate heat. Keep the head connectors outside the reader’s view, control stroke and microscope hand-access paths. Continuity-test the designated + and return pin on the assembled harness with power disconnected. The laser-printed pattern, diffuser and lens should stay clean and stationary after tightening the ties.

## Current, heat and fault behavior

The input acceptance envelope is **4.75–5.25 V at the source connector** with enough regulated capacity for 60 mA and upstream short-circuit protection compatible with the common pigtail. The calculation allows up to 0.25 Ω common round-trip resistance, 1 Ω per outgoing/return pair including its contacts, and **200–240 Ω effective** per series resistor from cold to fault-heated. The nominal lot tolerance is tighter. The reference circuit uses no PWM. Check the actual DC source ripple and rolling-shutter banding with the camera’s fixed exposure.

For the selected retail LED lot, require documented ≥20 mA continuous forward-current and ≥40 mW ratings over the intended 15–40°C head environment. At the actual operating currents, verify that forward drop remains within **2.6–4.1 V** over that range. Refuse an undocumented lot for a qualified installation until those ratings are established. A water-clear retail package alone cannot establish die ratings, diffuser transmission or target brightness. Kingbright’s published 5 mm white-lamp data illustrates how ratings depend on temperature and drive current. Its part drawing also illustrates why “5 mm” does not specify flange or overall height. [Manufacturer electrical curves and drawing](https://www.kingbrightusa.com/images/catalog/SPEC/WP7083QWW-D.pdf)

| State | Current or dissipation per branch |
|---|---:|
| Nominal 5.00 V, 220 Ω, fitted diode example | **8.738 mA** |
| Intact branch over the accepted voltage/drop/resistor envelope | **2.64–13.25 mA** |
| Intact branch, maximum resistor / LED dissipation | **35.12 mW / 34.46 mW** |
| Cable short to lighting return or internally shorted LED | **≤26.25 mA**, **≤137.82 mW** in the source resistor |
| Both branches short to return | **≤52.50 mA** total |
| Open field wire, failed-open LED or resistor | Affected branch goes dark. Other branch retains its own current path. |

The highest ideal resistor stress is 55.2% of its 0.25 W rating. At that current, the maximum allowed field-loop drop is 26.25 mV, with another 13.13 mV possible in the shared feed when both branches are shorted. The normal current lower bound includes both drops. For power in a healthy LED, (P=V_f(V_s-V_f)/R) peaks at (V_f=V_s/2). Twelve ngspice DC cases exercise both nominal branches, rail/resistor extremes, and one open or short in either branch. The illustrative diode parameters provide a nominal operating point. The analytical current and heat bounds use the stated incoming acceptance envelope. [SPICE netlist](lighting.cir) · [Script](check.py) · [Numerical results](review/dc.json)

A short **before** R7/R8 relies on the source’s protection. A short **across the resistor itself** defeats that branch’s lamp current limit and may destroy its LED. Joined positive branch wires could also feed one lamp through two resistors. Inspect the insulated split and verify each resistor from source splice to its disconnected head plug before applying power. The two-pin connector must maintain polarity; the positive supply can exceed a typical white LED’s reverse rating. An open, dark, saturated or poorly lit target needs a fresh image/contrast check before that station is admitted.

## Fitting and acceptance

The released head model reserves a nominal Ø5 mm body, Ø5.44 mm flange and about 6.62 mm from flange back to the modeled tip in a Ø5.12 mm saddle hole. Gauge the delivered lamp, flange and leads against the printed saddle prior to assembly, and verify axial retention, no housing interference, light spread and glare across every tag and condenser height. The low-cost vendor publishes no dimensioned flange drawing. Confirm resistor case temperature in the real insulated harness, including a temporary field-end short at the maximum supply voltage, using a current-limited bench source. The DC model supplies no optical displacement accuracy rating. [Head geometry](../../design/distal-reader/parts.py) · [Camera acceptance criteria](../../design/distal-reader/review/vision/README.md)

To reproduce the circuit check with ngspice 42 or later:

```bash
python3 triAct/electronics/distal-light/check.py --ngspice ngspice --write
```
