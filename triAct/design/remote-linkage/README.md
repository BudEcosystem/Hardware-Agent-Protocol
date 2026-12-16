# Fitted Gemko workstation

[Open the assembled Blender model](review/Linked-workstation.blend) · [Full-resolution operator view](review/Linked-workstation.png) · [Four control details](review/Fitted-controls.webp) · [Optical controls in motion](review/Optical-controls.mp4)

The loader stays on the left, the microscope in the centre and the hub on the right. All nine drives stay in their original positions. The operator uses the same exposed handwheel and clutch at each station. On the iris and camera selector, the common cup turns a short shaft and a cable carries the movement to the microscope’s original lever. A shorter stay on the condenser-height drive leaves the adjacent coarse-focus wheel free.

![Assembled dry-slide retrofit](review/Workstation.webp)

## Mechanisms

| Control | What moves | Design and fabrication |
|---|---|---|
| Aperture iris · AX07 | The rear slider-crank drives a lined cable. A second pinned link turns the original iris lever. The front termination, collar and lever travel together when the condenser rises. | [Iris assembly, shop drawings and fit prints](iris/README.md) |
| Camera or eyepieces · AX08 | A captured crank, a formed conduit and two guided plungers move the selector rod 5.957 mm through a nominal 36° input stroke. Adjustable stops sit beyond the commanded positions. | [Selector assembly, STEP and tooling](beam/README.md) |
| Condenser height · AX09 | The existing cup turns the height knob. A fork, internal nutplate and two-piece mount carry the reaction into the retrofit focus yoke. The main shoe moves 15 mm closer to the spindle. | [Stay assembly and four machined parts](condenser/README.md) |

The optics and condenser assemblies reuse the rotary cartridge, electronics and cup family. Their passive fittings match this modeled Gemko. The condenser station needs two holes in its own retrofit jacket. The stand dimensions, actual selector stop, iris scale, load, backlash and repeatability require physical commissioning. Prototype prints are available for fit checks. The running surfaces, gears, pinning and loaded parts have individual material and finishing requirements. [Universal cartridge](../service-fit/README.md) · [Supported controls](../controls.md) · [One-off costs](COST.md)

## What the agent exercised

The native fixture runs the hub, nine pod controllers and the routed loader channel through BHMS. It renders a non-biological ruled target through a simulated 12-bit specimen camera. The calibrated iris scale and height conversion are fixture assumptions. Every capture below came from a distinct camera operation. The source archive contains all eight unscaled arrays, the matching settings and their hashes. [Motor operations and camera receipts](review/Optical-tour.json) · [Raw sensor arrays](review/Sensor-frames.npz)

| Blender frame | Recorded move or exposure | Median sensor counts |
|---:|---|---:|
| 350 | Camera port dark with the eyepieces selected | 200 |
| 400 | 42 motor pulses select the camera port. The rod travels 5.921 mm. | — |
| 431 | Iris readback 20.79% | 861 |
| 495 | Iris readback 70.33% | 3,239 |
| 545 | Eyepieces again | 200 |
| 595 | Camera again | 3,239 |
| 803 | Condenser lowered to −2.00 mm | 1,564 |
| 1,211 | Condenser raised to +2.00 mm | 1,565 |
| 1,419 | Condenser returned to 0.00 mm | 3,238 |

A detached iris or selector cable produces a spindle movement without the expected distal readback. Each challenge ended with the motor rail at 0 mV and further commands to that axis refused pending a fresh reference. A selector stopped between detents also prevented capture. In the real instrument, fresh camera pixels and independent position readings must establish the optical effect. [Camera and iris comparisons](review/Camera-evidence.png) · [Condenser comparison](review/Condenser-evidence.png) · [Operating the console](../../console/OPERATING.md)

In a separate run, an external agent used the public MCP interface to load the micrometer, issue 11 optical commands and return the slide to slot 04. The console displayed the requested 0.253 mm condenser position alongside the simulated readback of 0.25 mm. The reference and returned fields both measured 3,241 median counts. Each event links to the operation and its own captured field. [Live console view](review/Agent-console.png) · [Public run and screenshots](review/Agent-console.json) · [All 14 raw frames and event trace](review/Agent-console-raw.zip)

## Geometry and access

The open native file starts at frame 350. The original loader sequence remains at the beginning of the timeline. Scrub 350–595 for the iris and selector, then 603–1,419 for condenser lift. Each moving frame corresponds to one motor pulse. Pauses between moves make the stops easy to inspect. The displayed frame rate is a presentation choice. The portable-open check hides the repository before evaluating the wheel, lever, selector and condenser poses and rendering a frame. [Native timeline and build inputs](review/Timeline.json) · [Independent check of wheel, pinion, lever, cable ends and lift](review/Combined-validation.json) · [Relocated Blender test](review/Portable-open.json)

- The iris clears the rotating coarse-focus cup by at least 1.30 mm in its nominal installed position. Moving the condenser through its 4 mm height range kept the flexible iris sheath at least 1.08 mm from the fixed stand after the mesh allowance. Its sampled minimum bend radius was 24.14 mm and the largest modeled centreline length change was under 0.013 mm. The selected core and housing need endurance and push-force tests through this bend. [Iris sweep](iris/review/fit.json) · [Coupled height and cable check](iris/review/coupled-height.json)
- The condenser mount leaves at least 6.738 mm between the relocated washer and the coarse cup’s full-rotation envelope. An 18 mm straight removal of the disconnected condenser pod clears surrounding hardware in its registered service orientation. [Condenser clearance and installation measurements](condenser/review/clearance.json)
- Two existing electrical branches follow new routes around the fine-focus clutch. They need 4.61 mm and 3.08 mm extra cable respectively. Their closest modeled separations are 1.16 mm and 1.34 mm. Length and connector contacts are measured at both original terminations. Installed cable flex and allowable bend radius require checking against the purchased lead. [Five-contact loom measurements](review/Focus-looms.json)
- An 8 mm-radius fingertip can approach and leave both ends of a 2.35 mm clutch stroke and a 90° handwheel turn at each of the nine stations in the sampled operating poses. The nosepiece clutch is the tightest around the beam linkage, with a 0.321 mm lower bound over its continuous selector travel on the beam subassembly. This is a geometric reach check. Grip force, whole-hand comfort and production tolerances need a physical review. [Nine controls with eyepieces selected](review/Hand-access-350.json) · [Camera selected and iris open](review/Hand-access-495.json) · [Raised condenser](review/Hand-access-1211.json) · [Continuous beam and finger check](beam/review/Nosepiece-hand-access.json)
- At the modeled 63 mm eye spacing, two 18 mm-radius probes approach the eyepieces from 92 to 12 mm in front of the lenses. Across five poses, each keeps over 48.8 mm from retrofit hardware. The USB camera body is the closest part. This checks the viewing corridor at one spacing. Face, glasses and diopter access still need an operator trial. [Binocular access measurement](review/Ocular-access.json)
- The full-assembly check compares rendered triangles to the original workstation, then checks interactions between the three added mechanisms, independent optical settings, condenser heights and six earlier loader positions. Across 23 cases it recovered both earlier coarse-cup clashes in the donor and found no unclassified contacts on the fitted workstation. The smallest continuous lower bound between the three distinct mechanisms is 27.47 mm. The receipt names the intended seats, jaws and terminals. [Combined contact audit](review/Combined-contacts.json)

## Motor capacity

At the 137 reachable iris and selector pulse coordinates, virtual work gives a selector force of 0.295–0.492 N and an iris-lever torque of 9.82–15.42 mN·m **if** the motor can supply 2 mN·m and both transmission stages are 80% efficient. The motor’s 2 mN·m figure is a catalog holding value. The running value at the fitted speed/current, static detent force and cup-slip threshold are unmeasured. Enter a measured torque in the calculation to rescale the estimates. [Per-pulse calculations](review/Load-by-pulse.csv) · [Assumptions](review/Load-envelope.json) · [Motor specifications](https://nmbtc.com/parts/pm15s-020_bi_5v/)

In the loaded native rack, a 0.30 N opposing detent stalled both simulated linkages in the deliberately stronger load case. A weak iris grip also let the spindle reach its destination while the aperture stayed near 95%. The independent downstream readback refused the move. With six pulses of modeled cartridge play, the standard 0–42 pulse selector command missed the camera detent by 0.463 mm and the eyepiece detent by 0.339 mm on reversal. The simulated seat tolerance is 0.10 mm. At the nominal camera coordinate only 0.064 mm of inward error, about 0.53° at the crank, remains before the port falls outside that band. These are fixture results. The dry-slide budget does not cover a motor or transmission redesign. [Native load and backlash checkout](load_checkout/README.md) · [Applied loads, witnesses and faults](load_checkout/review/checkout.json)

In a separately commissioned simulation, the same backlash-loaded selector reached the camera, returned to the eyepieces and reached the camera again. The agent sent one pulse at a time and checked the independent selector seat after the motor released. The three moves took 46, 48 and 48 pulses. Four camera exposures recorded 200, 506, 200 and 506 median counts. The independently measured motor limits of −2 and +46 belong to that simulated cartridge. A physical build needs a distal seat detector, bidirectional measurements and allowance for sensor error and overrun. The modeled 0.20 mm seat width leaves only 0.0285 mm beyond the largest single-pulse displacement. [Public agent run](../../console/review/beam-reference/public-checkout.json) · [Independent commissioning](../../console/review/beam-reference/metrology.json) · [Step size and end-stop clearance](load_checkout/review/beam-seek-bounds.json)

The [shop review package](review/Shop-review.zip) collects the STEP assemblies, individual solids, dimensioned selector drawings, thirteen fit-print meshes, part specifications and the editable cost estimate for the three added interfaces. It includes the original machining notes and verified file checksums.

## Reproduce

From the repository root, use Blender 4.5 LTS, a Python installation with the repo SDK and simulation dependencies, and the standalone numerical tooling listed in the component pages.

```sh
d=triAct/design/remote-linkage
TRIACT_LINKAGE_REVIEW="$d/review/Optical-tour.json" python -m unittest -q triAct.console.test_remote_optics
blender -b --python-exit-code 1 -P "$d/build_workstation.py"
native="$d/review/Linked-workstation.blend"
blender -b "$native" --python-exit-code 1 -P "$d/verify_workstation.py" -- --out "$d/review/Combined-validation.json"
blender -b "$native" --python-exit-code 1 -P "$d/combined_contacts.py" -- --out "$d/review/Combined-contacts.json"
blender -b "$native" --python-exit-code 1 -P "$d/loom_check.py" -- --out "$d/review/Focus-looms.json"
for frame in 350 431 495 803 1211; do
  blender -b "$native" --python-exit-code 1 -P "$d/hand_access.py" -- --frame "$frame" --require-all --out "$d/review/Hand-access-$frame.json"
done
blender -b "$native" --python-exit-code 1 -P "$d/ocular_access.py"
blender -b "$native" --python-exit-code 1 -P "$d/render.py"
blender -b "$native" --python-exit-code 1 -P "$d/detail_views.py" -- --out "$d/review/Details" --preset "$d/review/Details/Detail-views.json"
python "$d/plates.py"
python "$d/optical_figure.py"
python "$d/load_envelope.py"
python "$d/shop_pack.py"
"$d/portable.sh" "$(command -v blender)"
```

To export the 27-second film from the same native file, place its intermediate images in a fresh directory.

```sh
frames=$(mktemp -d)
blender -b "$native" --python-exit-code 1 -P "$d/film.py" -- --out "$frames" --cameras "$d/review/Details/Detail-views.json" > "$frames/blender.log"
python "$d/edit_film.py" --frames "$frames" --blender-log "$frames/blender.log"
```

[Contact sheet from the finished film](review/Optical-film-frames.jpg) · [Film and sensor verification](review/Optical-film.json)

Use the saved camera file to reproduce the detail compositions. The graphics export uses Pillow, Matplotlib and the Noto Sans system font. The isolated-open test uses Linux bubblewrap. Each newly executed native experiment generates fresh operation IDs, so rebuild the Blender file and its receipts together when replacing the camera evidence.
