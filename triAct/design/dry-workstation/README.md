# Dry workstation with cassette brake and fixed slide reader

The editable assembly puts the steel cassette brake, fixed label camera and left-side service tray on the same Gemko workstation as the right-side hub. Frame 164 shows the loaded cassette at its neutral service position. Frame 350 shows a seated slide, open jaws and a withdrawn carriage. The equipment spans 751.5 × 407.5 × 342.8 mm through the modeled motion, including the reader foot. The acquisition camera looks at the printed end of the glass. The microscope camera retains its own image path. [Blender assembly](review/Dry-workstation.blend) · [Product view](review/workstation.png) · [Loader service view](review/loader-service.png)

## Access and motion

| Check on the combined assembly | Evidence |
| --- | --- |
| Six indexed shelves and XY transfer | Full −15 to +22.5 mm lift, 3.75 mm comb, 2.45 mm dog travel, all original transfer curves and the added 162 mm absolute-X withdrawal. Conservative independent motion bounds keep the fixed reader at least 18.98 mm from the moving surfaces and 86.48 mm from the brake assembly. |
| Stage acquisition | Between frames 312 and 350 the jaws remain open while X moves from −12 to −174 mm. The continuous triangle check includes 35 moving members. Three X/Y drive mating candidates are covered by the existing drivetrain evidence. The glass remains registered at (0, −32, 156) mm. |
| Cassette access | With the brake seated at shelf 04 and the carriage in the cassette lane, remove the two register screws and disconnect the cassette actuator. The first 12 mm of upward extraction clears both additions. The 1.6 mm square driver corridors run 52.18 mm from the screws. Continued hand removal and real cable slack need bench measurement. |
| Plug access | The existing tray plugs retain their modeled 8 mm side-entry or 12 mm upward withdrawal. The reader’s USB housing clears the assembly through an additional 14 mm along its camera axis. These sweeps cover the rigid plug bodies. A hand, cable boot and cable flex depend on the selected harness. |
| Optical path | The 3 mm square entrance aperture sees the complete 12.277 mm label including its quiet zone at the registered stage position. The actual saved camera’s 2688 × 1536 rendering decodes to the slot 04 reference UID `2HG6KM71`. The minimum projected module spans 9.71 pixels, with zero incorrect modules in this rendering. |

The numeric results bind to the saved assembly by SHA-256. The full aperture check uses a convex volume, including containment, against 3,203 other evaluated members at acquisition. The conservative box enclosing the aperture and label stays at least 23.19 mm from the brake and shelf motion at every height. The transfer bound uses every Bézier control point, driven motion extrema, all shelf heights and a 0.10 mm allowance. The final withdrawal uses continuous translated triangle surfaces. Intended bearing and belt mates are identified separately. [Combined contact and clearance report](review/composite-fit.json) · [Acquisition image](review/acquisition-through-reader.png) · [Pixel measurement](review/pixel-check.json) · [Original XY mechanics](../xy_motion.py)

## Power and installation

The split-input AX09 card occupies the existing 76 × 36 mm footprint on four M2.5 mounts. Its additional J3 takes separate housekeeping power so the pod can communicate while its drive supply is withdrawn. Pin 1 is at installed (−291.3, 132.4, 44) mm. All four PCB bores align with the deck. The 6 mm axial J3 pull clears the new reader and brake by at least 290.76 mm. The split-card parts and new wiring clear all other equipment by at least 20.74 mm and the moving members by at least 90.68 mm. J1 and J2 retain their existing mates. The original single-input tile remains in the earlier workstation revision. The new collection includes the actual released tray, keyed vertical housing, breakout conductors and splice retention. The electrical release and the port’s measured off-rail response must be checked on hardware. [Split-input card and tray](../../electronics/axis-power-loader/README.md) · [Loader power protocol](../../loader/README.md)

Anchor the label-reader foot to the bench before setting the camera. Recheck the projected target with a calibration slide at the installed illumination and focus. Measure USB lead strain relief, electronics temperatures and access with the actual operator’s gloves. This placement retains the source assembly’s disconnected hub/bench service leads. Their field lengths and bend radii require an installed survey. [Reader source and optical qualification](../../loader/identity/README.md) · [Hub installation layout](../hub-chassis/README.md)

The brake is a spring-applied steel dog. Both contacts and the selected shelf flag must agree during release and landing. The mechanical fit report gives 0.120 mm flank clearance when the cassette is supported 0.120 mm above its seated level. GP26 WAKE establishes holding current at the existing motor phase before the release command. It supplies no commanded lifting displacement. Verify the loaded rack can release and reseat throughout the permitted 100 ms transitions from both approach directions. A mechanism that needs positive unloading requires a separately qualified provision. Test an interrupted move with dummy mass and a guarded catcher before loading glass. [Brake study](../index-brake/README.md) · [Hard permits and contact timing](../../loader/wiring.md#index-brake)

## Rebuild

Use Blender 4.5 LTS with its bundled Python to assemble, inspect and render the model. The pixel check uses Python, NumPy, OpenCV and the repository's label decoder. Run the following from the repository root.

```sh
blender -b --python-exit-code 1 --python triAct/design/dry-workstation/build.py
blender -b --python-exit-code 1 --python triAct/design/dry-workstation/verify.py
blender -b triAct/design/dry-workstation/review/Dry-workstation.blend --python-exit-code 1 --python triAct/design/dry-workstation/render.py
python3 triAct/design/dry-workstation/pixel_check.py
```
