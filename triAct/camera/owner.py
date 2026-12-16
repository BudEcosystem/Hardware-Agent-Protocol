"""Single physical ToupCam handle and byte-preserving continuous-pull acquisitions."""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


class CameraError(RuntimeError):
    """A physical acquisition was unavailable, incomplete or lacked fresh evidence."""


class ExposureCanceled(CameraError):
    """The trial ended on request, with the default retained or observed restored."""


def load_sdk(directory):
    """Load the first-party wrapper from a directory explicitly selected by the operator."""
    path = Path(directory).resolve() / "toupcam.py"
    if not path.is_file():
        raise CameraError(f"Official SDK wrapper missing at {path}")
    spec = importlib.util.spec_from_file_location("triact_vendor_toupcam", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inventory(sdk):
    return [
        dict(
            camera_id=d.id,
            name=d.displayname,
            model=d.model.name,
            resolutions=[[r.width, r.height] for r in d.model.res],
        )
        for d in sdk.Toupcam.EnumV2()
    ]


class OwnerLock:
    """Cross-process advisory lock independent of the capture output directory."""

    def __init__(self, camera_id, directory):
        key = hashlib.sha256(camera_id.encode()).hexdigest()
        self.path = directory / (key + ".lock")
        self.file = None

    def acquire(self):
        if self.file:
            raise CameraError("Camera owner already active")
        self.path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        f = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                if f.seek(0, os.SEEK_END) == 0:
                    f.write(b"0")
                    f.flush()
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            f.close()
            raise CameraError("Camera already owned by another TriAct endpoint") from exc
        self.file = f

    def release(self):
        if self.file:
            self.file.close()
            self.file = None


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def advanced(previous, current):
    """Allow the 32-bit SDK sequence to wrap. Every available clock must advance."""
    if previous is None:
        return True
    old_seq, old_time = previous
    seq, stamp = current
    if (seq is None) != (old_seq is None) or (stamp is None) != (old_time is None):
        raise CameraError("SDK frame identity flags changed during streaming")
    return (seq is None or 0 < ((seq - old_seq) & 0xFFFFFFFF) < 0x80000000) and (
        stamp is None or stamp > old_time
    )


class Notifications:
    """One per native handle. Old callbacks cannot signal a reopened stream."""

    def __init__(self):
        self.ready = threading.Condition()
        self.image = False
        self.fault = ""

    def wait(self, deadline, cancel=None):
        with self.ready:
            while not self.image and not self.fault:
                if cancel and cancel():
                    raise ExposureCanceled("Exposure trial canceled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.ready.wait(min(remaining, .05) if cancel else remaining)
            if self.fault:
                raise CameraError(self.fault)
            if not self.image or time.monotonic() >= deadline:
                raise CameraError("Timed out waiting for a fresh identified frame")
            self.image = False


class CameraOwner:
    def __init__(
        self,
        sdk,
        camera_id,
        output,
        *,
        exposure_us=10_000,
        resolution=0,
        timeout_s=5.0,
        serial=None,
        lock_dir=None,
    ):
        if not isinstance(camera_id, str) or not camera_id.strip():
            raise ValueError("Choose the exact SDK camera ID reported by list")
        if not 0 < timeout_s <= 60 or not 0 < exposure_us <= 0xFFFFFFFF or resolution < 0:
            raise ValueError("Invalid exposure, resolution index or acquisition timeout")
        self.sdk, self.camera_id, self.output = sdk, camera_id, Path(output).resolve()
        self.exposure_us, self.resolution, self.timeout_s = exposure_us, resolution, timeout_s
        self.expected_serial = serial
        self.lock = OwnerLock(camera_id, Path(lock_dir or Path.home() / ".triact" / "camera-locks"))
        self.io = threading.RLock()
        self.handle = self.notes = self.last_stamp = None
        self.identity = {}
        self.layout = {}
        self.exposure_limits = {}
        self.restored_actual = None
        self.epoch = self.last_frame_id = ""
        self.connection = "closed"

    def __enter__(self):
        with self.io:
            self.lock.acquire()
            try:
                self.output.mkdir(exist_ok=True, parents=True)
                self._open()
            except BaseException:
                self.__exit__(None, None, None)
                raise
        return self

    def __exit__(self, *_):
        with self.io:
            try:
                self._retire("closed")
            finally:
                self.lock.release()

    def _retire(self, status):
        handle, self.handle = self.handle, None
        self.notes = None
        self.connection = status
        if handle is not None:
            try:
                handle.Stop()
            except Exception:
                pass  # A disconnected or never-started handle can already have stopped.
            finally:
                handle.Close()

    def _retire_faulted(self, notes):
        with self.io:
            if self.notes is notes:
                self._retire("disconnected")

    def _event(self, code, notes):
        # Called from vendor threads. Never stop, close, pull or reconfigure here.
        s = self.sdk
        fatal = code in (
            s.TOUPCAM_EVENT_DISCONNECTED,
            s.TOUPCAM_EVENT_ERROR,
            s.TOUPCAM_EVENT_NOFRAMETIMEOUT,
            s.TOUPCAM_EVENT_NOPACKETTIMEOUT,
        )
        with notes.ready:
            if fatal and not notes.fault:
                notes.fault = f"Camera stream failed (SDK event 0x{code:04x})"
            elif code == s.TOUPCAM_EVENT_IMAGE:
                notes.image = True
            else:
                return
            notes.ready.notify_all()
        if fatal:
            threading.Thread(target=self._retire_faulted, args=(notes,), daemon=True).start()

    def _open(self):
        s = self.sdk
        matches = [d for d in inventory(s) if d["camera_id"] == self.camera_id]
        if len(matches) != 1:
            raise CameraError("Exact selected SDK camera ID is absent or ambiguous")
        h = s.Toupcam.Open(self.camera_id)
        if not h:
            raise CameraError("SDK could not open the selected camera; check its other owners")
        self.handle = h
        try:
            serial = h.SerialNumber()
            if not serial or (self.expected_serial and self.expected_serial != serial):
                raise CameraError("Selected camera serial number missing or changed")
            self.expected_serial = serial
            version = s.Toupcam.Version()
            self.identity = dict(
                camera_id=self.camera_id,
                serial=serial,
                model=matches[0]["model"],
                firmware=h.FwVersion(),
                sdk_version=version.decode("ascii") if isinstance(version, bytes) else version,
            )
            if self.resolution >= len(matches[0]["resolutions"]):
                raise CameraError("Resolution index unavailable")
            h.put_Option(s.TOUPCAM_OPTION_DUMP_CFG, 0)
            h.put_eSize(self.resolution)
            h.put_Option(s.TOUPCAM_OPTION_RAW, 1)
            max_bits = h.MaxBitDepth()
            if max_bits > 8:
                h.put_Option(s.TOUPCAM_OPTION_BITDEPTH, 1)
            fourcc, bits = h.get_RawFormat()
            pattern = int(fourcc).to_bytes(4, "little").decode("ascii")
            if pattern not in {"YYYY", "RGGB", "BGGR", "GRBG", "GBRG"} or bits not in (
                8,
                10,
                12,
                14,
                16,
            ):
                raise CameraError(f"Unsupported raw sensor layout {pattern!r}/{bits}")
            if bits != max_bits or h.get_Option(s.TOUPCAM_OPTION_RAW) != 1:
                raise CameraError("SDK did not select unprocessed maximum-depth raw mode")
            # Refuse packed RAW, HDR and ISP source formats, for which the same Bayer code
            # and nominal depth would not by themselves establish the buffer layout.
            pixel_format = h.get_Option(s.TOUPCAM_OPTION_PIXEL_FORMAT)
            if pixel_format != getattr(s, f"TOUPCAM_PIXELFORMAT_RAW{bits}"):
                raise CameraError("Selected SDK pixel format is not unpacked sensor RAW")
            # V4 raw pull delivers a byte/word per pixel. Configure padding side explicitly.
            if 8 < bits < 16:
                h.put_Option(s.TOUPCAM_OPTION_ZERO_PADDING, 0)
                if h.get_Option(s.TOUPCAM_OPTION_ZERO_PADDING) != 0:
                    raise CameraError("SDK did not confirm high-order zero padding")
            h.put_Option(s.TOUPCAM_OPTION_UPSIDE_DOWN, 0)
            h.put_Option(s.TOUPCAM_OPTION_ROTATE, 0)
            h.put_HFlip(0)
            h.put_VFlip(0)
            width, height = h.get_FinalSize()
            if (
                (width, height) != h.get_Resolution(self.resolution)
                or min(width, height) <= 0
                or width * height > 100_000_000
            ):
                raise CameraError("SDK final frame geometry differs from selected resolution")
            self.layout = dict(
                width=width,
                height=height,
                valid_bits=bits,
                storage_bits=8 if bits == 8 else 16,
                fourcc=pattern,
                byte_order=sys.byteorder,
                row_order="SDK upside_down=0",
                row_padding_bytes=0,
                resolution_index=self.resolution,
                sdk_pixel_format=pixel_format,
                valid_bit_alignment="lsb",
            )
            lo, hi, _ = h.get_ExpTimeRange()
            self.exposure_limits = dict(min_us=lo, max_us=hi, default_us=self.exposure_us)
            if not lo <= self.exposure_us <= hi:
                raise CameraError(f"Requested exposure outside device range [{lo}, {hi}] us")
            h.put_AutoExpoEnable(0)
            h.put_ExpoTime(self.exposure_us)
            if h.get_AutoExpoEnable() != 0:
                raise CameraError("Camera did not disable auto exposure")
            if h.get_ExpoTime() != self.exposure_us:
                raise CameraError("SDK did not confirm the fixed exposure setting")
            self.restored_actual = None
            h.put_RealTime(1)
            self.notes = Notifications()
            self.epoch = uuid4().hex
            self.last_stamp = None
            h.StartPullModeWithCallback(self._event, self.notes)
            self.connection = "streaming"
        except BaseException:
            self._retire("disconnected")
            raise

    def _pull(self, deadline, cancel=None):
        s, h, notes = self.sdk, self.handle, self.notes
        size = self.layout["width"] * self.layout["height"] * (self.layout["storage_bits"] // 8)
        buf = ctypes.create_string_buffer(size)
        info = s.ToupcamFrameInfoV4()
        while True:
            if cancel and cancel():
                raise ExposureCanceled("Exposure trial canceled")
            notes.wait(deadline, cancel)
            try:
                h.PullImageV4(buf, 0, 0, -1, info)
            except s.HRESULTException as exc:
                if (exc.hr & 0xFFFFFFFF) == s.E_PENDING:
                    continue  # Callback may precede a flush or coalesce with a pull.
                raise
            v = info.v3
            if (v.width, v.height) != (self.layout["width"], self.layout["height"]):
                raise CameraError("SDK returned inconsistent frame geometry")
            seq = v.seq if v.flag & s.TOUPCAM_FRAMEINFO_FLAG_SEQ else None
            stamp = v.timestamp if v.flag & s.TOUPCAM_FRAMEINFO_FLAG_TIMESTAMP else None
            if seq is None and stamp is None:
                raise CameraError("SDK frame has neither sequence nor timestamp evidence")
            if advanced(self.last_stamp, (seq, stamp)):
                self.last_stamp = (seq, stamp)
                return buf, v

    def _flush(self):
        with self.notes.ready:
            self.notes.image = False
        self.handle.put_Option(self.sdk.TOUPCAM_OPTION_FLUSH, 3)

    def _identified_exposure(self, requested, *, expected=None, departure_actual=None, cancel=None):
        """Find two consecutive, advancing frames at the same actual exposure."""
        self._flush()
        deadline = time.monotonic() + self.timeout_s
        barrier = None
        discarded = 0
        h = self.handle
        while True:
            if cancel and cancel():
                raise ExposureCanceled("Exposure trial canceled")
            buf, frame = self._pull(deadline, cancel)
            configured = h.get_ExpoTime()
            if h.get_AutoExpoEnable() != 0 or configured != requested:
                raise CameraError("Manual exposure configuration changed during acquisition")
            if not (frame.flag & self.sdk.TOUPCAM_FRAMEINFO_FLAG_EXPOTIME):
                raise CameraError(
                    "Per-frame SDK exposure metadata unavailable for a verified trial"
                )
            try:
                actual = h.get_RealExpoTime()
            except Exception as exc:
                raise CameraError(
                    "SDK cannot supply actual exposure readback for a verified trial"
                ) from exc
            direction_matches = (
                departure_actual is None
                or (actual - departure_actual) * (requested - self.exposure_us) > 0
            )
            if (
                actual > 0
                and frame.expotime == actual
                and direction_matches
                and (expected is None or actual == expected)
            ):
                if barrier is not None and barrier[0] == actual:
                    seq, stamp = self.last_stamp
                    return (
                        buf,
                        frame,
                        dict(
                            configured_exposure_us=configured,
                            real_exposure_us=actual,
                            frame_exposure_us=frame.expotime,
                            barrier_sequence=barrier[1],
                            barrier_device_timestamp_us=barrier[2],
                            sequence=seq,
                            device_timestamp_us=stamp,
                            discarded_frames=discarded,
                        ),
                    )
                barrier = (actual, *self.last_stamp)
            else:
                # A fresh sequence number by itself cannot identify which exposure integrated it.
                barrier = None
            discarded += 1

    def _metadata(self, operation_id, requested, frame, barrier, request_utc, start):
        h = self.handle
        reported = h.get_ExpoTime()
        has_exposure = bool(frame.flag & self.sdk.TOUPCAM_FRAMEINFO_FLAG_EXPOTIME)
        has_gain = bool(frame.flag & self.sdk.TOUPCAM_FRAMEINFO_FLAG_EXPOGAIN)
        seq, stamp = self.last_stamp
        meta = dict(
            **self.identity,
            **self.layout,
            operation_id=operation_id,
            stream_epoch=self.epoch,
            request_utc=request_utc,
            pull_utc=utc_now(),
            elapsed_ms=(time.monotonic() - start) * 1000,
            sequence=seq,
            device_timestamp_us=stamp,
            frame_flags=frame.flag,
            barrier_sequence=barrier[0],
            barrier_device_timestamp_us=barrier[1],
            requested_exposure_us=requested,
            configured_exposure_us=reported,
            exposure_us=frame.expotime if has_exposure else reported,
            exposure_source="frame_info" if has_exposure else "configured_readback",
            gain_pct=frame.expogain if has_gain else h.get_ExpoAGain(),
            gain_source="frame_info" if has_gain else "configured_readback",
        )
        self._stream_healthy()
        return meta

    def _stream_healthy(self):
        with self.notes.ready:
            if self.notes.fault:
                raise CameraError(self.notes.fault)

    def capture(self, operation_id):
        with self.io:
            if not self.lock.file:
                raise CameraError("Camera endpoint has no ownership lease")
            request_utc, start = utc_now(), time.monotonic()
            try:
                if self.handle is None:
                    self._open()
                if self.restored_actual is None:
                    self._flush()
                    deadline = start + self.timeout_s
                    self._pull(deadline)
                    barrier = self.last_stamp
                    buf, frame = self._pull(deadline)
                else:
                    # After a trial, ordinary captures on that handle require the proved
                    # default until reopening the stream and reapplying its configuration.
                    buf, frame, witness = self._identified_exposure(
                        self.exposure_us, expected=self.restored_actual
                    )
                    barrier = (witness["barrier_sequence"], witness["barrier_device_timestamp_us"])
                meta = self._metadata(
                    operation_id, self.exposure_us, frame, barrier, request_utc, start
                )
                if self.restored_actual is not None and meta["configured_exposure_us"] != self.exposure_us:
                    raise CameraError("Fixed exposure readback changed following restoration")
            except Exception as exc:
                self._retire("disconnected")
                if isinstance(exc, CameraError):
                    raise
                raise CameraError(f"SDK acquisition failed: {exc}") from exc
            return self._publish(buf, meta)

    def capture_at_exposure(self, operation_id, exposure_us, cancel=None):
        """Publish a trial only after the fixed default is observed again on new SDK frames."""
        with self.io:
            if not self.lock.file:
                raise CameraError("Camera endpoint has no ownership lease")
            if type(exposure_us) is not int or not 0 < exposure_us <= 0xFFFFFFFF:
                raise CameraError("Exposure must be a positive integer number of microseconds")
            limits = self.exposure_limits
            if self.handle is not None and not limits["min_us"] <= exposure_us <= limits["max_us"]:
                raise CameraError("Exposure is outside this camera's selected range")
            request_utc, start = utc_now(), time.monotonic()
            try:
                if self.handle is None:
                    self._open()
                limits = self.exposure_limits
                if not limits["min_us"] <= exposure_us <= limits["max_us"]:
                    raise CameraError("Exposure is outside this camera's selected range")
                _, _, initial = self._identified_exposure(
                    self.exposure_us, expected=self.restored_actual, cancel=cancel
                )
                default_actual = initial["real_exposure_us"]
                if cancel and cancel():
                    raise ExposureCanceled("Canceled before changing the witnessed default exposure")
                try:
                    self.handle.put_ExpoTime(exposure_us)
                    buf, frame, requested = self._identified_exposure(
                        exposure_us,
                        departure_actual=default_actual
                        if exposure_us != self.exposure_us
                        else None,
                        expected=default_actual if exposure_us == self.exposure_us else None,
                        cancel=cancel,
                    )
                    barrier = (
                        requested["barrier_sequence"],
                        requested["barrier_device_timestamp_us"],
                    )
                    meta = self._metadata(
                        operation_id, exposure_us, frame, barrier, request_utc, start
                    )
                    if meta["configured_exposure_us"] != exposure_us:
                        raise CameraError(
                            "Configured exposure changed after the verified trial frame"
                        )
                finally:
                    # Even a failed setter can have partially applied. Restore independently
                    # of cancellation. Never publish the trial pixels on recovery failure.
                    try:
                        self.handle.put_ExpoTime(self.exposure_us)
                        _, _, restored = self._identified_exposure(
                            self.exposure_us, expected=default_actual
                        )
                        self._stream_healthy()
                        self.restored_actual = default_actual
                    except Exception as exc:
                        raise CameraError(
                            f"Could not verify fixed exposure restoration: {exc}"
                        ) from exc
                if cancel and cancel():
                    raise ExposureCanceled("Exposure trial canceled after default restoration")

                meta.update(
                    default_exposure_us=self.exposure_us,
                    restored_exposure_us=default_actual,
                    exposure_trial=dict(
                        initial=initial,
                        requested=requested,
                        restored=restored,
                        restored_utc=utc_now(),
                    ),
                )
            except ExposureCanceled:
                # Any applied override has passed the independent restoration check in finally.
                raise
            except Exception as exc:
                self._retire("disconnected")
                if isinstance(exc, CameraError):
                    raise
                raise CameraError(f"SDK exposure trial failed: {exc}") from exc
            return self._publish(buf, meta)

    def _publish(self, buf, meta):
        frame_id = uuid4().hex
        root = self.output / "frames"
        root.mkdir(exist_ok=True)
        result = dict(
            frame_id=frame_id,
            raw=f"frames/{frame_id}/sensor.raw",
            metadata=f"frames/{frame_id}/frame.json",
            sha256=hashlib.sha256(buf).hexdigest(),
        )
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=root) as staging:
            ready = Path(staging) / "frame"
            ready.mkdir()
            (ready / "sensor.raw").write_bytes(buf)
            (ready / "frame.json").write_text(
                json.dumps({**result, **meta}, indent=2) + "\n", encoding="utf-8"
            )
            ready.rename(root / frame_id)
        self.last_frame_id = frame_id
        for name in (
            "width",
            "height",
            "valid_bits",
            "sequence",
            "device_timestamp_us",
            "exposure_us",
            "exposure_source",
            "stream_epoch",
            "serial",
            "fourcc",
        ):
            result[name] = meta[name]
        if "exposure_trial" in meta:
            for name in (
                "requested_exposure_us",
                "configured_exposure_us",
                "default_exposure_us",
                "restored_exposure_us",
            ):
                result[name] = meta[name]
        return result
