# Two-reader dry workstation with the transfer dock

Open the [complete editable assembly](Compact-docked-workstation.blend) or [operator overview](Workstation.webp). The left-side dock and its machined gripping members come from the separately reviewed [transfer-dock package](../../transfer-dock/README.md). The rear right carries the [two-position X/Y reader rack](../README.md). All nine actuator cartridges, both stage reader circuits, the six-slot loader, the hub and the original desk coordinates are present.

The reopened installation contains the exact face and vertex arrays generated from the two rack fabrication solids. The rack occupies 110 × 37 mm, 68.6% less local desk area than the source carrier. The dock travels with its assigned stage and loader members. Its exhibited contact and blocked-pin cases are inherited from the dock donor. This package adds the smaller rack to those modeled cases. [Compact rack STEP, print and price](../README.md) · [Dock geometry and qualification](../../transfer-dock/README.md)

**Assembly evidence.** Retained scene geometry and transforms match the dock donor at 19 poses, including the obstructed-pin pose. All 81,206 authored animation keyframes match, across 69 actions. Across the timeline, the rack and dock stay at least **331.698 mm** apart along the world X axis. The calculation bounds every nested translation over its full range and includes both extreme shapes of each flexible part. In the operator pose, both eye positions, nine clutch strokes, nine quarter-wheel turns, all eight iris/selector marker sightlines and the seated slide-label camera path passed their native checks. The standalone dock checks returned identical signed glass-to-jaw gaps at 19 poses, and identical mesh contacts and pin measurements at 17 poses. The two contacts coincide at full engagement; at the deliberately blocked pose, both have 4.65 mm vertical separation. The rack's 52 mm board lift, 7 mm GH withdrawal and USB plug/body approach were repeated on the combined scene. [Mesh, motion, binding and service checks](fit.json) · [Operator and optical access](operator-access.json) · [Transfer and blocked-pin evidence](transfer.json)

**Cost scope.** The two-piece rack and keeper hardware allocate ₹53.90 from existing print/fastener stock, or ₹83.90 with four additional compatible bench screws. Buying a one-off printed pair and all three new fastener/tie packs starts at ₹349 on the published pickup basis. The printer's domestic delivery adds ₹79. Price the bench attachment, hardware-shop freight, physical fit, transfer-dock mechanics and commissioning separately for an installed bill. The compact option has no electronic additions and has not been deducted from the workbook's earlier build allowance. [Itemized rack cost and supplier links](../README.md#india-cost-22-november-2026)

## Reproduce the combined review

From the repository root, use Blender 4.5 LTS and both frozen donors. The build reads the released dock hash in [source.json](source.json). It replaces only the 43 former rack members. Both independent donor releases remain available. The new native includes the meshes and does not need an external Blender library at viewing time.

```sh
p=triAct/design/rotor-reader/compact
sha256sum -c "$p/docked/release.sha256"
blender -b --python-exit-code 1 -P "$p/docked.py" -- build
blender -b --python-exit-code 1 -P "$p/docked.py" -- verify
blender -b --python-exit-code 1 -P "$p/docked.py" -- access
blender -b --python-exit-code 1 -P "$p/docked.py" -- transfer
blender -b --python-exit-code 1 -P "$p/docked.py" -- render
```

This is a CAD-reviewed first article. Use the dock's commissioning and mounting requirements, gauge actual PCB/plug dimensions and service slack, and qualify the anchoring fixture and its pull strength at the bench. [Fabrication and mounting sequence](../README.md#installation-and-service)
