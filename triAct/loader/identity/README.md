# Independent slide identity at the parked stage

A fixed camera reads the mark on the left end of a seated glass reference. The collector asks the existing loader which shelf supplied that glass, obtains two fresh camera exposures, and decodes the slide UID independently from each exposure. A full cassette audit pairs each registered occupied shelf with its physical UID and returns the glass before indexing the next shelf. Operators can register positional aliases such as `shelf-01` through `shelf-06` without typing a single printed UID. An empty registered shelf is skipped. Its contents have no optical witness.

[Editable workstation](review/Slide-identity.blend) · [Station overview](review/station-layout.png) · [Example native-resolution camera view](review/9A01M4X7.png) · [Six physical-size printable labels](review/labels/tokens.json)

## Marks and optics

The design uses the reviewed 75 × 25 × 1 mm glass envelope. Place the square upright at the center of the frosted left end, 11.5 mm from the left edge and 12.5 mm from either long edge. The modeled stage field is 20 × 24.2 mm. The QR and its white margin occupy 12.2767 mm square. The glass CAD reserves 0.020 mm above its frosted face for a direct, opaque white and black mark. Thickness, adhesion and contrast must be checked on a real coupon. A qualifying white-ended slide can supply the quiet-zone background. Measure any substitute glass, printed coating or film against the rack and gripper. Commercial frosted glass is available at the nominal carrier dimensions, and commercial frosted marking fields are commonly about 20 mm. [Glass dimensions](https://dynarex.com/products/whats-new/labchoice/4174-microscope-slides-frosted-white-corner-grounded) · [Marking field](https://www.marienfeld-superior.com/information-about-our-microscope-slides.html)

Each version-1, level-M QR has 21 × 21 active modules with a four-module quiet zone on all sides. Each module spans 0.42333 mm, or five dots at 300 dpi and ten at 600 dpi. Print the individual SVG at 100% and gauge the outer square. The payload encodes namespace `T1`, a random eight-character Crockford-base32 UID (40 bits) and four uppercase hex digits of CRC-16/CCITT-FALSE over the prefix and UID. Enrollment rejects duplicate UIDs. These labels identify the marked glass. Copying or moving the same mark to a different glass defeats a distinction between the copies. [QR sizing and margins](https://www.qrcode.com/en/howto/code.html) · [Version and capacity](https://www.qrcode.com/en/about/version.html)

The candidate dedicated reader is a ToupTek C3CMOS04100KPA color USB3 C-mount camera with 2.9 µm pixels and 2688 × 1536 native resolution. The series mechanical drawing gives a 29 × 29 × 30 mm housing. Edmund Optics #59-870 is a 16 mm C-mount lens with a 33 mm diameter, 40.5 mm length and 100 mm minimum object working distance. The model uses a 7.795 mm active sensor width, the lens entrance-pupil offset and an ideal perspective projection. The modeled front is 126.22 mm from the mark at 52.77° from the glass normal. Verify lens orientation, distortion, field tilt and depth of field across all four corners against the installed lens. The series-level drawing, plug, cable bend radius, released 8-bit raw Bayer mode and focus settings need confirmation on the purchased unit. [ToupTek camera and mechanical outline](https://www.touptekphotonics.com/Microscopy/C3CMOS/C3CMOS04100KPA) · [Edmund lens specification](https://www.edmundoptics.com/p/16mm-c-series-fixed-focal-length-lens/16525/)

The camera arm fixes to the bench in front of the left loader. Its 56 × 50 mm foot has four Ø5.5 mm holes on a 40 × 34 mm rectangle. A split clamp surrounds the square housing. Two lighting positions clear the axis for opposed, cross-polarized incident light. Specify a bench attachment, cable restraints, clamping and lighting after measuring the actual parts. Reflected glare, vibration and occluding hands or implements must be included in the optical qualification. The six-level rack places glass immediately above neighboring markings, so the fixed reader observes each glass after a handoff in the common stage pose.

The complete 12.277 mm quiet-zone-to-3 mm-aperture cone clears the installed workstation at that pose. The swept check covers the registered cassette, comb, transfer structure, driven parts and glass across six 7.5 mm shelf positions. Each component is enclosed using its actual mesh and the Bézier translation bounds, full driven-rotation envelopes, 37.5 mm of lift, 3.75 mm of gate movement and 0.1 mm added clearance reserve. The 25 reader parts clear all 176 moving bodies by at least 13.42 mm across 4,400 box pairs. The limiting pair is the lens and cassette shell. The study does not model an operator's hand, cable motion, mount deflection or refraction through oil. The intended target is the dry, opaque marked end of geometric reference glass. [Static fit and projection](review/station-fit.json) · [Swept clearances](review/reader-travel.json) · [Baseline six-slot certificate](../../design/magazine-travel/review/registered-travel.json)

## Run the fixture

From the repository root, use Linux, Python 3.11 or later, a native C compiler, Make, the local Python BHMS SDK, NumPy and OpenCV's QR encoder/decoder. The fixture reuses the repository's camera SDK double. Run into a fresh directory to preserve the previous audit journal.

```sh
python -m pip install -e sdk/python numpy opencv-python-headless
python -m triAct.loader.identity.fixture --out /tmp/slide-id-demo
python -m unittest -v triAct.loader.identity.test_identity
```

The fixture launches the carrier, loader and pod C processes, drives independent contact inputs as the loader requests motion, and supplies separately rendered camera pixels for the material that lands. The loader only receives shelf aliases. The camera receives 8-bit image values at 1344 × 768 with deterministic low-amplitude acquisition noise. The decoder never receives the fixture's identity mapping or a slot selection as input. `camera/frames/<id>/` contains each unmodified sensor plane and its SDK metadata. `six-slot-observations.json` contains all observations and terminal transfer receipts. The full-resolution Blender renders can also be decoded independently. The archived run includes all twelve untouched 8-bit sensor planes and their original camera metadata. [Native run archive](review/native-cassette.zip) · [Independent pixel and custody recheck](review/native-check.json)

```sh
python -m triAct.loader.identity.verify --archive triAct/loader/identity/review/native-cassette.zip
```

A simulated optical or contact witness is marked `fixture-pixels`.

## Commission and operate

1. Generate the SVG marks. Stage a set of distinct, single-sided marks in the registered cassette. Keep the material number on the printed glass independent of its shelf. Start the carrier as described in the loader documentation. The native loader still requires a witnessed configuration with one positional alias or empty string per shelf, its existing physical reconcile input and the normal park contacts. [Loader registration](../README.md)

   ```sh
   python -m triAct.loader.identity labels --count 6 --out ./glass-marks
   ```

2. Start the dedicated label camera endpoint on a separate socket and store. Enumerate the installed camera ID, bind the serial, focus the fixed lens and lock exposure and gain. Preserve the existing trinocular camera for measurement. [Camera SDK installation and raw format](../../camera/README.md)

   ```sh
   python -m triAct.camera list --sdk-dir /opt/touptek
   python -m triAct.camera serve --sdk-dir /opt/touptek --camera-id "$LABEL_CAMERA_ID" \
     --serial "$LABEL_CAMERA_SERIAL" --output ./label-camera-store \
     --transport unix:/run/triact/label-camera.sock
   ```

3. Copy the profile example and replace its demonstration values. Survey the raw QR active-area corners on a known glass in the actual parked pose, ordered top-left, top-right, bottom-right, bottom-left in the **printed symbol**. Bind the physical camera serial/SDK ID, native shape, stand, mount, qualification, commissioned axis UID/boot/pulse positions, cassette registration and current loader boot. Select a corner tolerance from repeated physical registrations across every shelf, bounded by 7% of the shortest projected edge. Record practical acceptance for focus, dynamic range, light angles, print thickness and registration. A camera, mount, resolution, dry objective, axis home or loader change requires a new applicable qualification. `fixture=false` requires measured spindle evidence and controller-reported loader contacts. [Profile shape and nonphysical placeholder values](profile.example.json)

4. Audit from the fully returned state, or observe a single seated glass. To compare a later observation with the completed audit supply its map. A workcell agent should observe again immediately following the relevant load and bind the resulting revision to any subsequent operation.

   ```sh
   python -m triAct.loader.identity audit --profile ./label-station.json --key register-rack-A-001 --out ./rack-A.json
   python -m triAct.loader.identity observe --profile ./label-station.json --map ./rack-A.json --out ./observation.json
   python -m triAct.loader.identity serve --profile ./label-station.json --transport unix:/run/triact/slide-identity.sock
   ```

The standalone strict BHMS endpoint is `slide-identity`; its `observe(challenge)` action accepts a unique 32-character lowercase hex nonce and returns `slide_uid`, `source_slot`, camera serial, nonce, station and service epochs, host boot, expiry and the complete `receipt_json`. This read-only action observes whichever registered glass is already parked. The CLI audit alone can issue the existing leased, revision-checked `triact-loader/transfer_slide` calls. Local collectors use `observe_stage(config, challenge=..., expected_uid=...)`, `validate_live(receipt, challenge, requested_at_ns)` and optionally `match_map(live, mapping)`. The receiver must already trust the profile, local camera storage and BHMS services. The observation stays live for 500 ms after the final custody check on the same host boot. Persisted results are historical evidence. [Host collector](collector.py) · [Observer endpoint](endpoint.py)

During an observation the host leases the seated-stage loader, dedicated camera, both focus drives, stage X/Y and turret. It pins raw park contacts, complementary slot/stage occupancy, braked gate, spindle readbacks, boot, registration, custody epoch and revision before, between and after camera operations. Two fresh exposures must have separate operation IDs and sensor sequence/timestamps past their own acquisition barriers, matching camera settings, matching raw hashes against their individual files and agreeing UIDs and location. A fresh unique nonce is consumed even on refusal. Camera acquisition precedes decoding. On each exposure the decoder searches the entire sensor directly and through a calibrated affine view of that entire sensor. It checks canonical modules and the quiet zone from the original pixels. Minimum projected cell thickness is 3.5 px/module, maximum projected aspect ratio 2.4, normalized 95th-black to 5th-white difference at least 70/255 with at least 12% local modulation of raw sensor full scale, at most three module classification mismatches, and frame-to-frame corner drift at most 2.5 px. Undecodable extra detected candidates, multiple codes, unrecognized namespaces, CRC failure, wrong surveyed location or poor modulation refuse the observation. Camera eyes cannot distinguish codes outside their field or below qualified resolution. [OpenCV QR detector](https://docs.opencv.org/4.x/de/dc3/classcv_1_1QRCodeDetector.html)

The audit journals intent before each load/read/return and prevents replay of an audit key. A bad mark, duplicate UID or wrong expected UID leaves the glass seated. An interrupted transfer requests stop, preserves its pending record and requires witnessed custody reconciliation. A new audit cannot override an unresolved pending record within the same registration, loader boot and custody epoch. Rack removal, reboot or changed registration invalidates the previous map. Empty aliases remain unverified; the map claims only the glass actually read by the camera.

## Installed agent sessions

The installed console can use the same independent observer. Add this optional object to the instrument profile and use the same native loader and five axis commissions in both profiles. Relative profile paths resolve against the instrument profile. The label and trinocular cameras each require their own camera serial, SDK ID, service socket and frame store.

```json
"slide_identity": {
  "endpoint": "unix:/run/triact/slide-identity.sock",
  "profile": "label-station.json"
}
```

Open an installed cassette session, load by registered shelf alias and call `read_slide_identity` with a run ID, fresh command key and reason. Both HTTP and MCP return `slide_identity.slide_uid`, the positional `slot_alias`, source slot, optical station/cassette/axis identities, observed revision and two `source_images`. MCP returns the first acquisition as an image. The browser trace links both images. The console rechecks the separate instrument and observer registrations, fresh nonce/host boot/expiry, service epoch, live custody and all five station coordinates. Before saving the observation, it independently rereads and decodes the camera's original sensor files. Agent memory records the result under `slide.identity`. Reusing the same command key or recalling memory returns historical evidence. A new command key acquires two more exposures. The microscope measurement camera retains its own image sequence. [Installed control guide](../../console/OPERATING.md) · [End-to-end installed HTTP/MCP exercise](../../console/test_slide_identity.py)

## Reproduce the CAD

```sh
blender -b -t 3 --python-exit-code 1 -P triAct/loader/identity/fit.py
blender -b -t 2 --python-exit-code 1 -P triAct/loader/identity/travel_fit.py
```

The saved assembly opens in its layout view. The `Slide identity station` collection contains the fixed hardware, stage print, banked prints and the calibrated label camera. The build regenerates the native optical projections and source-bound fit certificates. The render is an ideal pinhole observation of the held glass. Physical reflectance, lens blur, print wear and automated transfer reliability remain to be measured in the assembled stand.

### Loading a requested UID

The installed action `find_and_load_slide` searches the registered cassette by the mark on the glass. The latest applicable observation from this scope, camera, mounting station and cassette can nominate a shelf, including a reading from an earlier cassette enrollment. The selector then physically loads that candidate, obtains two independent camera exposures and verifies the live loader revision, registered source alias, five parked axis readbacks and fixed camera identity. An unmatched, uniquely read slide is returned to its source before another load. The returned `loaded` result means the matched glass was seated at the reported revision. A later move ends that custody claim.

The `slide.search` history records inspected slots and links their source acquisitions. The most recent terminal search journal is under the station's audit directory. A pending transfer or rejected mark persists there after interruption. The search does not attempt a blind return, try other shelves past an unreadable mark or establish that unvisited glass has a different UID. With all six shelves occupied a complete no-match search makes six loads and six same-shelf returns. The external test first re-enrolls the cassette with two source captures exchanged, uses the earlier six-shelf audit to prioritize shelf 04, then verifies the requested physical mark on shelf 02. Fixture contacts and projected label images exercise the native control chain; physical glass handling and optical qualification still require the assembled instrument. [Action and failure recovery](../../console/OPERATING.md) · [Reproducible stdio MCP integration exercise](../../console/test_slide_selection.py)

The saved fixture run includes the previous sighting, terminal custody and contact bits, replay receipt, no-match search, unreadable-glass stop and the external session trace. Each of its eighteen archived 8-bit PNGs decodes to the reported mark and reproduces the original sensor-plane SHA-256. The matched exposure is also available separately. [Installed search evidence and all exposures](review/installed-selection.zip) · [Matched shelf 02 exposure](review/selection-matched.png)

To reproduce the archive with the documented native fixtures and MCP dependencies installed, run from the repository root.

```sh
TRIACT_SELECTION_PROOF=/tmp/installed-selection.zip python -m unittest -v triAct.console.test_slide_selection
```
