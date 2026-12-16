# TriAct rotary primitive actuator specification

The TA90-A/post-mount-1 rotary primitive uses one candidate Harmonic Drive FHA-17C-100-L-C1024-B servo actuator. The pickup uses four identical units. The motor, reduction gear, output bearing and primary holding brake form one purchased assembly. The 160 mm face-to-face rotary primitive adds the mounting structure and output adapter. The installed arm uses a 130 mm straight link and a 76 × 76 mm elbow as its two passive primitive types. [Current arrangement](generated/post-mount/layout.json) · [Configured structural BOM](generated/post-mount/configured-bom.csv)

| Manufacturer quantity | Selected variant |
|---|---|
| Reduction and maximum output speed | 100:1 and 48 rpm |
| Continuous stall torque and current | 28 N·m at 0.8 A RMS |
| Maximum output torque and maximum current | 57 N·m and 1.6 A RMS. Admissible motor operation depends on speed, duty and thermal conditions. |
| Output torque constant and maximum DC bus | 42 N·m/A RMS and 330 V DC |
| Primary brake | 49 N·m holding torque, 24 V ±10%, 1.0 A opening and 0.15 A holding current, 150 ms to open and 100 ms to close |
| Feedback | C1024 incremental sinusoidal feedback with reference and commutation tracks |
| Braked assembly | 3.2 kg, 18 mm through-bore, 1.09 kg·m² inertia referred to the output |
| Transmission accuracy and repeatability | Accuracy <0.7 arcmin, repeatability magnitude <0.1 arcmin (6 arcsec), lost motion <1 arcmin at the actuator output under catalog conditions |
| Torsional stiffness | 13,000 N·m/rad up to 7 N·m, 17,000 from 7 to 25 N·m, 25,000 above 25 N·m |
| Output bearing | Cross-roller, tilt stiffness 64 N·m/arcmin. Dynamic tilting moment 188 N·m. Static tilting moment 480 N·m under the catalog's specified loading condition. |

The manufacturer gives the motor, brake and inertia in tables 12.1–12.3, angular performance and stiffness in tables 35.1–35.2 and output bearing data in table 36.1. Peak torque, primary brake holding torque and bearing tilting moment describe different load cases. The manufacturer provides separate speed–torque curves and combined-load rules. [Actuator and brake tables](https://harmonicdrive.de/fileadmin/Downloads/Produkte/Projektierungsanleitungen/ED_FHA_C_E_1018853_11_2019_V03.pdf#page=12) · [Accuracy, stiffness and bearing data](https://harmonicdrive.de/fileadmin/Downloads/Produkte/Projektierungsanleitungen/ED_FHA_C_E_1018853_11_2019_V03.pdf#page=35)

## Arm operating assumptions

The arm twin caps motor effort at 28 N·m and screens static demand against a 14 N·m design allowance. Its reference motion rate is 15°/s and its joint study range is ±65° for the external cable routing. The current four-axis pickup model carries 0.25 kg at 25 mm offset. The dynamic study envelopes 10 N at 25–50 mm. The 180°/s² healthy retained-drive stop reached 26.65 N·m, leaving 1.35 N·m to the modeled cap. A separately modeled secondary output clamp has an assumed 18 N·m capacity and still requires a physical retention test. [Model constants](kit.py) · [Loaded stops](generated/post-mount/dynamic-loads/README.md) · [Secondary clamp](generated/post-mount/dynamic-loads/power/brake-faults/README.md) · [Complete-arm precision](generated/post-mount/positioning/README.md)

## Procurement and verification status

The manufacturer lists the L winding with C1024 as an on-request combination. The cabinet design identifies YukonDrive-1021-A-A-O EtherCAT as the amplifier quotation candidate. Supplier acceptance of the actuator ordering string, radial exit, motor drawing, matching feedback input, cable set, motor file and supply/regeneration limits remains open. Bench work includes measuring thermal duty, achieved torque, brake holding and stopping response, output reversal and tool-point displacement. [Drive selection, pinout and procurement conditions](workcell/electronics/README.md)

The nMotion NAxis CHD comparison covers six 48 V alternatives, output-encoder quantization on this pickup, mounting changes and the brake and bearing evidence needed to select a candidate. [Alternative actuator comparison](nmotion-chd.md)
