# Commissioning the two physical UVC readers

The hardware reader uses one identified USB camera for the AX07 factory iris lever and one for the AX08 port selector. A successful measurement archives two original, full-resolution MJPEG frames together with their connection, settings and buffer times. **The native transport passed on a private device double. Physical frame timing, lens settings and metrological error still require measurements on the fitted cameras.** The tested host exposed no V4L2 video node. [Transport test receipt](tests/transport-receipt.json) · [Mount and target geometry](../design/distal-reader/README.md)

## Identify the two cameras

Use Linux with `uvcvideo`, V4L2 development headers, a C11 compiler, make, FFmpeg with its native MJPEG decoder, and the project's Python environment with Pillow, NumPy, OpenCV and BHMS. The operator account needs access to both cameras and a private writable state directory. Run from the repository root. The environment variables below identify actual devices and work directories chosen at installation.

```sh
make -C triAct/distal_reader BUILD="$PWD/build/distal-uvc"
helper="$PWD/build/distal-uvc/uvc-burst"
mkdir -p "$survey"
python3 -m triAct.distal_reader.template "$survey/profile.json"
python3 -m triAct.distal_reader identify "$iris_video" --helper "$helper" > "$survey/iris-inventory.json"
python3 -m triAct.distal_reader identify "$beam_video" --helper "$helper" > "$survey/beam-inventory.json"
```

Set `survey` to a fresh working directory and `iris_video` / `beam_video` to the intended video nodes before running this block. Trace each cable to its physical mount. `identify` opens a read-only descriptor. The helper reads the current format, frame interval, and the supported named controls with their minimum, maximum, step, flags and current value. An inventory can show a default preview size or automatic mode. The vendor lists 3264 × 2448 MJPEG at 30 fps for the UB0240. The full-resolution 15 fps B0197 is a different camera. [Arducam UB0240 datasheet, p. 2](https://www.uctronics.com/download/Amazon/UB0240_8MP_Auto-Focus_UVC_Camera_Datasheet.pdf) · [V4L2 control queries](https://docs.kernel.org/userspace-api/media/v4l/vidioc-queryctrl.html)

## Register measured settings

For each station in the hardware profile, set `mount_id`, `camera.path`, and copy the entire `identity` object and `helper_sha256` from its own inventory. Set a stable instrument `reader_uid`. Keep the separate USB port and video interface identities. A camera without a verified unique serial is bound to the current boot, USB device number and USB connection timestamp. An unplug, reconnection or reboot requires new enrollment for that camera. Only set `unique_serial:true` inside its identity after independently confirming the serial is unique to that physical unit. The physical port check remains active in either case.

| Camera field | What to enter |
| --- | --- |
| `frame_interval` | `[1,30]` seconds. The registered image shape is `[2448,3264]` in height, width order. |
| `focus`, `exposure_100us`, `gain` | Measured fixed values for that instrument, light level and focus distance. Exposure is in 100 µs units, from 1 through 333 at this frame rate. |
| `processing_controls` | One integer per available additional named control in the inventory. Include `sharpness` and `zoom_absolute` whenever advertised. The five separately handled names are `focus_auto`, `exposure_auto`, `focus`, `exposure_100us` and `gain`. All other advertised names in this inventory belong in this map. Gain/white balance and other automatic switches must be off when available. Set the local measured values for contrast, manual white balance and other fixed controls. A read-only value must exactly match its observed value. |
| `settle_ms` | Measured time after setting the mode, exposure and focus and starting the stream until successive target observations stabilize. Accepted 0–3000 ms. |
| `pipeline_ms` | An upper bound on exposure-to-timestamp and delivery lag under actual host load, measured using a timed optical transition and the monotonic capture time. Accepted 1–1000 ms. |
| `cadence_tolerance_us` | Largest admitted difference between successive capture times and 33,333.333 µs, measured on this camera and host across anticipated load. Accepted 1–16,000 µs. |

Use another operator-controlled capture during characterization, then release exclusive camera use before running `record`. Choose exposure and fixed processing values that retain the fiducial edges under both approaches and normal illumination. Observe focus settling from a cold stream start. Record an independently timed light transition in view to characterize both stamp offset and delivery lag, including whether the driver timestamps start or end of exposure. Repeat after thermal warm-up and under intended USB traffic on both ports. The configured bounds, two fresh frames and subsequent vision step must fit the five-second BHMS action. Unrecognized vendor-side image processing and gain changes within the physical device require independent stability checks. Any measured configuration change requires new held-out qualification. [Linux UVC frame-interval implementation](https://github.com/torvalds/linux/blob/master/drivers/media/usb/uvc/uvc_v4l2.c) · [V4L2 frame-period negotiation](https://docs.kernel.org/userspace-api/media/v4l/vidioc-g-parm.html) · [V4L2 buffer timestamps](https://docs.kernel.org/userspace-api/media/v4l/buffer.html)

Complete the optical intrinsics and distortion, target geometry/ROI, surveyed fitted mount errors, independent gauge uncertainty, allowed domains, held-out checkpoints and limits in the same profile. Compare the fitted dimensions and measured tag locations with the artwork. Inspect the measured working and usable domains, including their endpoints. Preserve the gauge, date, direction, mounting conditions and settings alongside the raw evidence. [Fitted geometry and survey](../design/distal-reader/README.md) · [Registration template](template.py) · [Physical survey validation](acquisition.py)

## Record, qualify and serve

At each enrolled check position, approach from each direction and measure the actual distal part with an independent gauge. Use millimetres for `beam_path` and degrees for `iris_pct`. The command below captures one held-out position. Set `control`, `reference`, `reference_error`, `direction`, `gauge_id` and a unique `record_name` for that observation. `direction` is `1` or `-1`. Repeat through the separate beam and iris tables with at least three declared positions per station, including both usable endpoints.

```sh
python3 -m triAct.distal_reader record "$survey/profile.json" \
  --helper "$helper" --control "$control" --reference "$reference" \
  --reference-error "$reference_error" --direction "$direction" \
  --gauge-id "$gauge_id" --out "$survey/records/$record_name"
python3 -m triAct.distal_reader qualify "$survey/profile.json" \
  "$survey/records" --out "$survey/qualified"
python3 -m triAct.distal_reader serve "$survey/qualified/registration.json" \
  --helper "$helper" --samples "$survey/live-samples" \
  --state-dir "$survey/service-state" --transport "unix:$survey/distal.sock"
```

After all individual acquisitions, run `qualify` once, then `serve`. Register that endpoint and its own measured uncertainty and calibration identity with the installed console. A fresh challenge on `measure` is required for every observation. Missing frames, unsupported settings, saturation and ambiguous geometry cause refusal. Keep the state directory across service restarts. It retains consumed challenges and both JPEG digests of every accepted capture. The independent gauge plus the camera qualification establishes the error bound for that instrument. [Controller registration and guard conditions](../console/INSTALLED-DISTAL.md) · [Held-out qualification](commission.py)

## What the transport verifies

The production path opens the enrolled video descriptor, traces its sysfs USB parent, verifies the bound executable and obtains an exclusive advisory lock. The native helper verifies `uvcvideo`, a USB bus and streaming capture capability. It programs and reads back progressive native MJPEG and the negotiated frame period, disables automatic operation and verifies every supplied fixed control both before and after capture. Unexpected format rounding, new or missing supported controls, changed readback, mid-stream unplug and driver errors invalidate the entire burst.

At least the first two dequeued frames are discarded. Frame times must follow the challenge and the registered settling and pipeline interval. The selected pair must be consecutive in sequence, have qualified monotonic timestamps, and match the measured cadence. Python checks the native JPEG shape. A pipe-only, strict FFmpeg decode checks scan integrity and exactly two decoded frames, while the archived bytes remain the camera payload. Equal JPEGs, even two genuine exposures of a perfectly static noiseless scene, produce refusal. The timing and byte checks assume a trusted kernel, capture helper and camera firmware. Physical motion-to-image latency, lens stability, working distance, lighting and target accuracy remain instrument measurements. [Native helper](uvc_burst.c) · [Python capture checks](uvc.py) · [V4L2 queue/dequeue semantics](https://docs.kernel.org/userspace-api/media/v4l/vidioc-qbuf.html)

## Reproduce the transport test

```sh
TRIACT_UVC_RECEIPT=/tmp/triact-uvc-proof.json \
  make -C triAct/distal_reader BUILD=/tmp/triact-uvc-build PYTHON=python3 test
```

This compiles the production helper and a second binary from the same capture logic linked to the test's in-memory device operations. The second binary accepts only the structured regular-file JPEG corpus and has no kernel video passthrough. The production build has no runtime switch for the test backend. The receipt records both executable hashes, the sources, two original JPEG digests, decoded geometry and measured intervals. Fault cases include stale time, cadence drift, control changes, malformed entropy, replay after restart, USB identity disagreement and unplug. [Reproducible transport tests](test_uvc.py) · [Native device double](tests/uvc_fake.c) · [Checked receipt](tests/transport-receipt.json)
