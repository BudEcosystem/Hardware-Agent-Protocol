# Gemko trinocular camera over BHMS

One local service owns the ToupCam SDK handle and serves device `camera-1`. A BHMS client can capture a raw frame independently of the actuator bus. The Gemko dossier identifies the installed camera as the ToupTek UCMOS03100KPA and records three preview resolutions. The endpoint discovers the available sizes, sensor layout and valid bit depth from the selected device. [Gemko camera record](../TriAct_Micro_AF_CONTEXT.md#55-camera--touptek-ucmos03100kpa)

## Install and capture

From the repository root, install the local Python SDK into an active Python 3.11+ environment with `python -m pip install -e sdk/python`. Download ToupTek's ToupCamSDK for the host. This implementation follows release **60.33015.20261024** and its bundled `python/toupcam.py`, `inc/toupcam.h` and `doc/en.html`. [Official download center](https://www.touptekphotonics.com/download/?category=SDK) · [Referenced SDK archive](https://www.touptekphotonics.com/downloads/beta/toupcamsdk.20261024.zip)

Place the vendor's `python/toupcam.py` together with the matching native library in a directory outside this repository. The official wrapper searches its own directory first.

| Host | Library from the SDK archive |
| --- | --- |
| macOS | `mac/libtoupcam.dylib` |
| Windows x64 | `win/x64/toupcam.dll`. Choose the corresponding ARM64 or x86 build for that Python architecture. |
| Linux x64 | `linux/x64/libtoupcam.so`. The SDK also provides ARM variants and the USB permissions file `linux/udev/99-toupcam.rules`. |

Close ImageView or another camera owner. With the beam selector on the photo port and a geometric target in view, run the following on macOS or Linux. Keep using the same output directory to retain the BHMS operation journal and frame history.

```sh
python -m triAct.camera list --sdk-dir /path/to/toup-runtime
mkdir -p "$HOME/.triact"
python -m triAct.camera serve --sdk-dir /path/to/toup-runtime \
  --camera-id 'EXACT_ID_FROM_LIST' --output "$HOME/triact-camera-data" \
  --exposure-us 10000 --resolution 0 \
  --transport "unix:$HOME/.triact/camera.sock"
```

From another terminal in the same environment:

```sh
python -m triAct.camera snap "unix:$HOME/.triact/camera.sock" --key gauge-frame-001
```

Each *new* exposure request needs a new operation key. Retrying a request with its original key retrieves its recorded outcome. On the first successful capture, record the reported `serial`; pass `--serial` on future server starts to pin that physical unit. A process always enforces the original serial on every reconnect. `--resolution` indexes the list for this camera. The defaults are index 0 and a fixed 10,000 µs requested exposure. Frames may arrive more slowly at full resolution or long exposures. Set `--timeout` to allow for the flush and at least two new frames, up to 60 seconds.

On Windows use the same `list`, `serve` and `snap` subcommands with a loopback transport. For example, in one PowerShell session set `$env:BHMS_TOKEN` to a local random credential, start `serve ... --transport tcp://127.0.0.1:8734`, and give the client the same environment token when invoking `snap tcp://127.0.0.1:8734 --key gauge-frame-001`. A direct agent may also launch the same `serve` command as a BHMS stdio child on any supported host. The native library and lock stay in the server process. Additional clients connect to the running listener.

## Device contract

`devices/describe("camera-1")` returns the validated BHMS schemas and the physical manufacturer, model, serial and camera firmware. The three read-only properties have `reported` evidence.

| BHMS entry | Value |
| --- | --- |
| `camera_id` | The exact opaque SDK enumeration ID. |
| `connection` | `streaming`, `disconnected` or `closed`. Use `fresh: true` to read the current state. This reports native handle state. Fresh pixels require a successful capture. |
| `last_frame_id` | Most recent frame published by this process. Initially an empty string. |
| `capture({})` | Relative acquisition, effect `none`, reported completion. Returns `frame_id`, relative `raw` and `metadata` paths, `sha256`, `width`, `height`, `valid_bits`, `fourcc`, `serial`, `stream_epoch`, nullable `sequence` and `device_timestamp_us`, and `exposure_us` with `exposure_source`. |

Frames are stored on the acquisition host under `OUTPUT/frames/<id>/sensor.raw` and `frame.json`. Both files become visible together by directory rename. The SHA-256 covers exactly the raw payload. There is no demosaicing, color conversion, contrast scaling, compression or preview quantization. The driver requests vendor RAW mode 1, refuses packed or processed formats, and accepts unpacked Bayer or monochrome at the device's maximum supported depth among 8, 10, 12, 14 and 16 bits. Each row is tightly packed. Eight-bit frames use one byte per sample and higher depths use native-endian 16-bit words with valid bits at the low end. The sidecar records byte order, SDK Bayer FourCC, orientation, dimensions and depth. Vendor Bayer coordinates and the optical image orientation still require verification on the actual stand.

For example, `numpy` can read the original frame as an array without a color conversion:

```python
import hashlib
import json
from pathlib import Path

import numpy as np

root = Path.home() / "triact-camera-data"
meta = json.loads((root / capture["metadata"]).read_text())  # capture is the snap result
payload = (root / meta["raw"]).read_bytes()
assert hashlib.sha256(payload).hexdigest() == meta["sha256"]
dtype = "u1" if meta["storage_bits"] == 8 else ("<u2" if meta["byte_order"] == "little" else ">u2")
pixels = np.frombuffer(payload, dtype=dtype).reshape(meta["height"], meta["width"])
```

The sidecar also retains the BHMS operation ID, SDK version, camera firmware, request and pull UTC timestamps, host monotonic elapsed time, SDK sequence/time flags, the discarded barrier's identifiers, requested and configured exposure, and gain. When present, exposure and gain come directly from the SDK's per-frame fields. Otherwise the sources are explicitly marked `configured_readback`. Camera timestamps are reported in microseconds in their own clock domain. The host timestamps bracket the request and pull. They do not establish wall-clock exposure start or shutter synchronization.

## Freshness and failure behavior

The owner selects latest-frame streaming and flushes both the camera and the SDK queues at each request. It discards the first positively identified frame after the flush, then pulls a frame that advances beyond that barrier. Every identifier supplied must advance, including against the prior successful pull in the same stream. The 32-bit sequence may wrap. Equal scene pixels can legitimately have distinct frame identities. A repeated or regressing frame, including one with an advancing sequence and a regressing device clock, cannot satisfy the request. The endpoint fails a capture when neither identifier is available or the set of reported identifiers changes. A software receipt timestamp alone cannot prove a new exposure.

SDK callbacks only signal the acquisition code. Timeout, disconnect, incompatible camera identity or invalid metadata prevents publication. Stop and Close execute outside the callback. Fatal idle callbacks also retire the handle. The next **new** capture tries the same enumerated ID and pinned serial, reapplies acquisition settings, creates a new stream epoch and establishes a new barrier. If the OS changes the opaque ID after replugging, enumerate again and restart with the verified serial. A per-user OS file lock serializes TriAct servers for an ID across separate output directories. SDK exclusive open arbitrates with other applications. On normal exit the handle and lock are released. An unresponsive native library call may require process termination. Keep a stable operation key across a client transport failure.

## Per-acquisition manual exposure

Read the BHMS property `camera-1.exposure_limits` for the selected camera's minimum, maximum and the owner's fixed default in integer microseconds. Invoke `capture_at_exposure` with one integer argument, `exposure_us`, and a durable operation key. A Python client using the local helper can acquire a trial as follows.

```python
import asyncio
from pathlib import Path
from triAct.camera.endpoint import snap

target = "unix:" + str(Path.home() / ".triact" / "camera.sock")
capture = asyncio.run(snap(target, "gauge-exposure-01", exposure_us=20000))
print(capture["requested_exposure_us"], capture["exposure_us"], capture["restored_exposure_us"])
```

The SDK distinguishes the programmed duration (`get_ExpoTime`) from the realized duration (`get_RealExpoTime`). Sensor timing and mains-flicker compensation can change the realized value. The output reports the actual duration of the retained frame. An assay needing a particular timing tolerance can compare that value with its requested duration. [ToupTek SDK, exposure-time API and V4 frame flags](https://www.touptekphotonics.com/downloads/beta/toupcamsdk.20261024.zip)

The owner flushes both queues and observes three successive states. First it measures the fixed exposure. It then programs the trial, waits for two consecutive advancing frames with matching flagged exposure times and retains the second. Finally it programs the fixed default again and requires two advancing frames at its original measured duration. At every checkpoint auto exposure must be disabled, the configuration must equal the requested setting, and the frame time must equal SDK actual time. Mismatches restart the two-frame check. A different request must change the effective exposure in the requested direction. A camera that quantizes two requests to the same duration cannot verify a transition between them. The configured timeout applies to each state and must allow at least two integrations of the longest requested duration.

The usual raw artifact paths, digest and identifiers accompany four top-level fields in both the result and sidecar. `requested_exposure_us` and `configured_exposure_us` describe the trial request and register readback. `default_exposure_us` is the owner's fixed programmed duration. `restored_exposure_us` is the effective duration measured on restored frames. The sidecar's `exposure_trial.initial`, `requested` and `restored` records each contain `configured_exposure_us`, `real_exposure_us`, `frame_exposure_us`, the barrier and accepted frame sequence/timestamp, and `discarded_frames`. The UTC restoration time is retained in `exposure_trial.restored_utc`.

The owner holds the same camera lock through restoration. Cancellation of an active trial requests restoration and suppresses publication if it arrives before completion. A failed setter can already have changed the camera, so it also triggers restoration. If the default cannot be witnessed, the trial fails and the handle is retired. A subsequent capture reopens the pinned device and checks its fixed configuration. On a successfully restored stream, subsequent ordinary captures check the effective default. A new stream supports the existing ordinary `capture` fallback to configured readback when per-frame exposure metadata is unavailable. The manual action requires the exposure flag and actual-exposure readback.

## Verification and remaining hardware work

```sh
python -m unittest -v triAct.camera.test_camera
TRIACT_TOUPCAM_SDK=/path/to/toup-runtime python -m unittest -v triAct.camera.test_camera
```

The SDK double exercises strict BHMS discovery and capture, replay of durable keys, two-process ownership, stale and repeated frames, sequence wrap, disconnect recovery and byte-exact eight- and twelve-bit data. Exposure trials additionally inject stale integrations before and after configuration, missing flags, indistinguishable or reversed exposure changes, a partially applied setter and restoration timeout. A strict BHMS client cancels an in-flight trial and checks that the fixed setting returned and the earlier artifact remains the last published. The optional SDK test loads the first-party library for its version and exercises the wrapper's callback, writable buffer, exposure accessors and V4 metadata conversion against memory-only doubles. All twelve tests passed with the 2026-10-24 Linux x64 SDK. They use no physical USB device.

Qualification on the actual Gemko UCMOS03100KPA remains open for USB enumeration, maximum raw depth and geometry, frame-identity flags, delivered pixel orientation, exposure readback, sustained capture and reconnect behavior. The dossier's RGB preview does not establish those raw acquisition capabilities. A host on which the SDK cannot establish them will report a failure.
