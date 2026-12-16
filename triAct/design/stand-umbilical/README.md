# Detachable microscope harness

The keyed 44-contact plug feeds eight permanently mounted drives and the two focus-limit loops from one hub outlet. Each drive retains its individual service connector. The condenser drive uses the adjacent loader outlet. The hub stays to the right of the microscope and each field cable can disconnect independently. [Complete workstation](../field-workstation/README.md) · [Editable stand harness](review/Stand-umbilical.blend) · [Rear service view](review/stand-cable.png) · [Loader lead](../loader-umbilical/README.md)

## Connector and panel fit

| Part | Selection and assembly |
| --- | --- |
| Hub PCB connector | NorComp 180-M44-113R001. Register all 44 pins and both mounting holes to J1. Trim soldered tails to project 1.25 mm beyond the board. [Male drawing](https://content.norcomp.net/rohspdfs/Connectors/18Y/180-M/180-MYY-11YRYYY.pdf) |
| Cable socket | NorComp 180-M44-203L001 solder cup. Full insertion in the saved model gives 2.055 mm nominal pin entry. The 14 sockets in the shallow row set the minimum bottom clearance of 0.485 mm. [Socket drawing](https://content.norcomp.net/rohspdfs/Connectors/18Y/180-M/180-MYY-20YLYYY.pdf) · [Pin registration](review/registration.json) |
| Hood and retention | NorComp 959-025-030R121 die-cast hood with both 4-40 jackscrews. Use the cable exit pointing toward the microscope and cap the opposite entry. The hood specifies a 4.80–11.00 mm cable diameter. [Hood drawing](https://content.norcomp.net/rohspdfs/BackShells/95Y/959-025-030R121.pdf) |
| Panel hardware | Two SFSO4403NR 3/16-inch AF screwlocks, each with a 2.75 mm spacer at the panel and a male stud trimmed to 8.9 mm. The 0.70 mm formed eyelet bonds the connector shell to the chassis. [Screwlock dimensions](https://content.norcomp.net/rohspdfs/DSubHardware/SFS0-440-Y-NR.pdf) |

The 2.75 mm spacers establish the insertion stop. A 0.50 mm trial spacer would have bottomed 14 pins by about 1.77 mm in the purchased CAD. The final socket-floor gaps range from 0.485 to 3.787 mm. The STEP model omits the spring contacts. Verify actual wipe, retention, continuity, insulation and shield bonding on a built pair before commissioning. [Registration and checks](review/registration.json)

## Cable preparation

Use Belden 1401A, 25 twisted pairs of 28 AWG stranded tinned copper. Keep each differential pair intact through the fan-out. Follow the numbered solder cups and wire stripe colours on the schedule. Sleeve and cap the six spare conductors separately. The harness does not join returns from different axes. [Pin-to-pair cutting and termination schedule](review/pin-to-pair.csv) · [Belden cable data](https://www.mouser.com/datasheet/2/46/1401A-966263.pdf)

The exposed common jacket spans 204.25 mm. The path continues inside the hood, through the fan-out and on to the individual plugs. The longest modeled conductor needs 625.47 mm including a provisional 90 mm total for termination and the fan-out. Allow additional stock for stripping trials, routing tolerances and the supplier’s minimum cut. Inspect the actual cable and both terminations before setting the production cut length. [Electrical paths and cut estimate](review/cable-check.json)

Over 111 withdrawal poses between 0 and 22 mm, the minimum centerline radius is 114.77 mm. Subtracting half the nominal 10.668 mm OD leaves 109.43 mm at the inside surface, above the cable's published 107.95 mm minimum for installation. Real routing must preserve that radius at both ends. A 60 mm straight screwdriver shaft clears the right screw but crosses the jacket on the left. [Service-motion report](review/registration.json)

The dedicated 21 mm offset key reaches both jackscrews with both cables seated. Its checked 184° working arc and 4 mm reindexing stroke keep at least 0.90 mm around the modeled steel tool. The installation drawing and receipt include the actual slotted head, captive-screw travel, service sequence and bench acceptance. [Offset-key service study](service-tool/README.md)

## Electrical and clamp qualification

At an assumed copper temperature of 60 °C, a 0.2985 A motor load and 0.100 A housekeeping load give a 0.3985 A shared return on the selected branch. The worst calculated round-trip drops are 0.114 V for the motor and 0.082 V for housekeeping. The calculation includes one HD44 mated-contact allowance per conductor. The pod connector and board losses require separate measurements. Check loaded voltage, temperature, shield continuity and RS-485 signal quality on the populated loom. [Branch calculations and inputs](review/cable-check.json)

With the strap opened 2.55 mm from the manufacturer’s CAD pose, its deepest tooth still overlaps the undeformed circular jacket by 0.784 mm. The nominal PVC wall is 0.737 mm. Deformation and pressure at the braid depend on the real cable. Select the production clamp setting by pull test, then section a sacrificial sample and inspect the braid and inner insulation. The rigid fit study alone cannot qualify this joint. [Clamp cross-section measurements](review/cable-check.json)

## Reproduce

Use Blender 4.5.16, NumPy and the OpenCascade Python binding from cadquery-ocp-novtk 8.0.1.1.0. Run from the repository root in a working copy. The first command downloads the three manufacturer assemblies, checks their pinned STEP hashes and writes a local tessellation cache. The builder starts from the published reader-dock file. The verifier reads the saved stand lead, checks its relationship to the real hub PCB pad coordinates and measures release from the installed hub.

~~~sh
D=triAct/design/stand-umbilical
CACHE=/tmp/triact-cable-model
python "$D/vendor_parts.py" "$CACHE"
python "$D/wiring.py"
blender -b --python-exit-code 1 -P "$D/build.py" -- "$CACHE"
blender -b "$D/review/Stand-umbilical.blend" --python-exit-code 1 -P "$D/verify.py" -- "$CACHE"
python "$D/cable_check.py" "$CACHE"
blender -b "$D/review/Stand-umbilical.blend" --python-exit-code 1 -P "$D/render.py"
~~~
