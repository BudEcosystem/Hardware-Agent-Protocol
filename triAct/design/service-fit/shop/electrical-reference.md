# Internal controller procurement

Request one populated, 0.80 mm four-layer **pod-internal** board per cartridge, nine boards for the workstation. The component order includes the STM32G031, motor driver, transceiver, supervisor and two downward-facing VCNT2020 sensors. The shaped board, both sensor packages and soldered interfaces must be present for the mechanical checkout. The repository's board order is separate from the mechanical packet. The ZIP member `Evidence/provenance.json` identifies the released board, schematic, BOM and fabrication ZIP by SHA-256.

| Repository path under `triAct/electronics/pod-internal/` | Shop use |
|---|---|
| `pod-internal.kicad_pcb`, `pod-internal.kicad_sch` | Editable board and schematic |
| `bom.csv`, `connections.csv` | Part numbers, circuit quantities and net assignment |
| `fab/gerbers-drill.zip` | Board artwork and drills |
| `lead-paths.json`, `README.md`, `review/` | Internal wire fit, programming and electrical checkout |

Terminate J1 field lands 1–5 as LOG12, branch RTN, RS485 P, RS485 N and independently switched VM. Leave J1.6 open. J2.1–4 are A1/A2/B1/B2. Verify winding pairs with an ohmmeter. J4 is the programming/test pad set. Fit five insulated field pigtails and four motor leads with controlled joints and strain relief. The Ø0.53 mm model represents the fitted insulated leads. Gauge the real wire, terminations and bend before applying power.

The modeled body jack has a six-position keyed insert, a Ø7.52 mm jacket passage and a Ø11.10 mm ferrule envelope centered on local +Y at Z32. Select a compatible jack and field plug from actual mating drawings and qualify retention, contact rating, wire bend, polarity and connector withdrawal with the current housing and the populated board. The hub's HD44 and the loader's Binder connectors occupy other stations. Leave their procurement on their own harness orders.

The spindle carries the 24-period track as the finish on one keyed sleeve. The card carries both detectors. Check the two waveform phases and optical margin through the full revolution. Record field and motor isolation, current, temperature and released-wheel drag under the electrical acceptance procedure before installing on the stand. Use this single internal board in the cost roll-up.
