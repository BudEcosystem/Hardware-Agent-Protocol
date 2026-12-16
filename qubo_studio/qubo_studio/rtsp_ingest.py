"""Async RTSPS-over-TLS client & RTP depacketizer for Qubo Wowza live streams.

Qubo's Cam360 3MP (HCP01) and similar models wrap H.265/HEVC NAL units inside
H.264 RTP packets (RFC 6184 FU-A) while Wowza's SDP advertises `H264/90000`
with dummy H.264 SPS/PPS headers. Standard `ffmpeg`/`vlc` RTSP clients fail to
decode those streams (`data partitioning is not implemented`).

This module connects directly over TLS, depacketizes both video (auto-detecting
HEVC-in-H264, native H.265, or native H.264) and RFC 3640 AAC-hbr audio into
clean Annex-B + ADTS elementary streams ready for real-time `ffmpeg` muxing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
import struct
import time
import urllib.parse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

LOGGER = logging.getLogger("qubo_studio.rtsp_ingest")

ADTS_FREQ_INDEX: dict[int, int] = {
    96000: 0,
    88200: 1,
    64000: 2,
    48000: 3,
    44100: 4,
    32000: 5,
    24000: 6,
    22050: 7,
    16000: 8,
    12000: 9,
    11025: 10,
    8000: 11,
    7350: 12,
}


def make_adts_header(frame_len: int, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Build a 7-byte MPEG-4 ADTS header for an AAC-LC frame."""
    freq_idx = ADTS_FREQ_INDEX.get(sample_rate, 8)
    aac_len = frame_len + 7
    ch = max(1, min(7, channels))
    return bytes(
        [
            0xFF,
            0xF1,
            (1 << 6) | (freq_idx << 2) | ((ch >> 2) & 0x01),
            ((ch & 0x03) << 6) | ((aac_len >> 11) & 0x03),
            (aac_len >> 3) & 0xFF,
            ((aac_len & 0x07) << 5) | 0x1F,
            0xFC,
        ]
    )


@dataclass
class SdpTrack:
    media: str  # "video" | "audio"
    control: str
    codec: str  # e.g. "H264", "H265", "MPEG4-GENERIC"
    clock_rate: int = 90000
    channels: int = 1


def parse_sdp_tracks(sdp_text: str) -> dict[str, SdpTrack]:
    """Parse video and audio track metadata from an RTSP SDP description."""
    tracks: dict[str, SdpTrack] = {}
    current: SdpTrack | None = None

    for raw_line in sdp_text.splitlines():
        line = raw_line.strip()
        if line.startswith("m="):
            parts = line[2:].split()
            media = parts[0].lower() if parts else ""
            if media in ("video", "audio"):
                current = SdpTrack(
                    media=media,
                    control="",
                    codec="",
                    clock_rate=90000 if media == "video" else 16000,
                    channels=1,
                )
                tracks[media] = current
            else:
                current = None
        elif current is not None:
            if line.startswith("a=control:"):
                current.control = line.split(":", 1)[1].strip()
            elif line.startswith("a=rtpmap:"):
                # e.g. a=rtpmap:96 mpeg4-generic/16000/1
                rest = line.split(":", 1)[1].strip()
                if " " in rest:
                    enc = rest.split(" ", 1)[1]
                    ep = enc.split("/")
                    current.codec = ep[0].upper()
                    if len(ep) >= 2 and ep[1].isdigit():
                        current.clock_rate = int(ep[1])
                    if len(ep) >= 3 and ep[2].isdigit():
                        current.channels = int(ep[2])
    return tracks


def _resolve_track_url(base_url: str, orig_url: str, control: str) -> str:
    if control.startswith(("rtsp://", "rtsps://")):
        return control
    if base_url:
        return f"{base_url.rstrip('/')}/{control.lstrip('/')}"
    if "?" in orig_url:
        path, qs = orig_url.split("?", 1)
        return f"{path.rstrip('/')}/{control.lstrip('/')}?{qs}"
    return f"{orig_url.rstrip('/')}/{control.lstrip('/')}"


class VideoDepacketizer:
    """Depacketizes RFC 6184 (H.264 or HEVC-in-H.264) or RFC 7798 (HEVC) RTP payloads."""

    def __init__(self, sdp_codec: str = "H264") -> None:
        self._sdp_is_hevc = sdp_codec.upper() in ("H265", "HEVC")
        self._fu_buf = bytearray()
        self._detected_codec: str | None = "hevc" if self._sdp_is_hevc else None
        self._probe_nals: list[bytes] = []

    @property
    def detected_codec(self) -> str | None:
        return self._detected_codec

    def feed_rtp_payload(self, payload: bytes) -> list[bytes]:
        """Return list of Annex-B prefixed NAL units (or empty while probing)."""
        if not payload:
            return []

        raw_nals: list[bytes] = []
        if self._sdp_is_hevc:
            raw_nals.extend(self._depacketize_hevc(payload))
        else:
            raw_nals.extend(self._depacketize_h264(payload))

        if not raw_nals:
            return []

        out: list[bytes] = []
        for nal in raw_nals:
            if not nal:
                continue
            if self._detected_codec is None:
                self._probe_nals.append(nal)
                self._try_detect_codec()
                if self._detected_codec is not None:
                    for buffered in self._probe_nals:
                        filtered = self._filter_nal(buffered)
                        if filtered is not None:
                            out.append(b"\x00\x00\x00\x01" + filtered)
                    self._probe_nals.clear()
            else:
                filtered = self._filter_nal(nal)
                if filtered is not None:
                    out.append(b"\x00\x00\x00\x01" + filtered)
        return out

    def _try_detect_codec(self) -> None:
        # Check for HEVC VPS (0x40 0x01) / SPS (0x42 0x01) / PPS (0x44 0x01)
        for nal in self._probe_nals:
            if len(nal) >= 2 and nal[0] in (0x40, 0x42, 0x44) and nal[1] == 0x01:
                self._detected_codec = "hevc"
                LOGGER.info("Auto-detected HEVC video wrapped in H.264 RTP stream")
                return
            # Standard H.264 IDR (NAL type 5) without prior HEVC VPS
            if (nal[0] & 0x1F) == 5:
                self._detected_codec = "h264"
                LOGGER.info("Auto-detected native H.264 RTP video stream")
                return
        if len(self._probe_nals) >= 12:
            self._detected_codec = "h264"

    def _filter_nal(self, nal: bytes) -> bytes | None:
        # When HEVC is wrapped in H.264 RTP, drop dummy H.264 SPS (0x67) & PPS (0x68)
        if self._detected_codec == "hevc" and not self._sdp_is_hevc:
            if nal[0] in (0x67, 0x68):
                return None
        return nal

    def _depacketize_h264(self, pay: bytes) -> list[bytes]:
        nal_type = pay[0] & 0x1F
        if nal_type not in (24, 25, 26, 27, 28, 29):
            # Includes nal_type == 0, which is HEVC VPS (0x40 & 0x1F == 0)!
            return [pay]
        if nal_type == 24:  # STAP-A
            nals: list[bytes] = []
            pos = 1
            while pos + 2 <= len(pay):
                size = struct.unpack(">H", pay[pos : pos + 2])[0]
                pos += 2
                if pos + size <= len(pay):
                    nals.append(pay[pos : pos + size])
                pos += size
            return nals
        if nal_type == 28 and len(pay) >= 2:  # FU-A
            fu_ind, fu_hdr = pay[0], pay[1]
            start = (fu_hdr & 0x80) != 0
            end = (fu_hdr & 0x40) != 0
            reconstructed = (fu_ind & 0xE0) | (fu_hdr & 0x1F)
            if start:
                self._fu_buf = bytearray([reconstructed])
                self._fu_buf.extend(pay[2:])
            elif self._fu_buf:
                self._fu_buf.extend(pay[2:])
            if end and self._fu_buf:
                completed = bytes(self._fu_buf)
                self._fu_buf = bytearray()
                return [completed]
        return []

    def _depacketize_hevc(self, pay: bytes) -> list[bytes]:
        if len(pay) < 2:
            return []
        nal_type = (pay[0] >> 1) & 0x3F
        if nal_type == 49 and len(pay) >= 3:  # RFC 7798 FU
            fu_hdr = pay[2]
            start = (fu_hdr & 0x80) != 0
            end = (fu_hdr & 0x40) != 0
            orig_type = fu_hdr & 0x3F
            b0 = (pay[0] & 0x81) | (orig_type << 1)
            b1 = pay[1]
            if start:
                self._fu_buf = bytearray([b0, b1])
                self._fu_buf.extend(pay[3:])
            elif self._fu_buf:
                self._fu_buf.extend(pay[3:])
            if end and self._fu_buf:
                completed = bytes(self._fu_buf)
                self._fu_buf = bytearray()
                return [completed]
            return []
        if nal_type == 48:  # Aggregation Packet (AP)
            nals: list[bytes] = []
            pos = 2
            while pos + 2 <= len(pay):
                size = struct.unpack(">H", pay[pos : pos + 2])[0]
                pos += 2
                if pos + size <= len(pay):
                    nals.append(pay[pos : pos + size])
                pos += size
            return nals
        return [pay]


def depacketize_aac_hbr(payload: bytes, sample_rate: int, channels: int) -> bytes:
    """Unpack RFC 3640 AAC-hbr RTP payload into ADTS-framed AAC bytes."""
    if len(payload) < 4:
        return b""
    au_hdr_bits = struct.unpack(">H", payload[:2])[0]
    au_hdr_bytes = (au_hdr_bits + 7) // 8
    au_count = au_hdr_bits // 16
    pos = 2 + au_hdr_bytes
    if pos > len(payload):
        return b""

    out = bytearray()
    for i in range(au_count):
        hdr_off = 2 + i * 2
        if hdr_off + 2 > len(payload):
            break
        au_hdr = struct.unpack(">H", payload[hdr_off : hdr_off + 2])[0]
        au_size = au_hdr >> 3
        if au_size <= 0 or pos + au_size > len(payload):
            break
        out.extend(make_adts_header(au_size, sample_rate=sample_rate, channels=channels))
        out.extend(payload[pos : pos + au_size])
        pos += au_size
    return bytes(out)


async def stream_rtsp_over_tls(
    url: str,
    *,
    on_codec_detected: Callable[[str, bool], Awaitable[None]],
    on_video_bytes: Callable[[bytes], Awaitable[None]],
    on_audio_bytes: Callable[[bytes], Awaitable[None]],
    stop_event: asyncio.Event,
    read_timeout: float = 15.0,
) -> int:
    """Connect to an RTSPS/RTSP URL over TCP interleaved and deliver elementary streams.

    Returns total media bytes received before EOF or stop.
    """
    parsed = urllib.parse.urlparse(url)
    use_tls = parsed.scheme.lower() == "rtsps"
    host = parsed.hostname or ""
    port = parsed.port or (443 if use_tls else 554)
    ssl_ctx = ssl.create_default_context() if use_tls else None

    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, ssl=ssl_ctx), timeout=12.0
    )

    cseq = 1
    session_id = ""
    total_bytes = 0

    async def send_rtsp(method: str, target: str, extra_headers: str = "") -> tuple[str, bytes, bytes]:
        nonlocal cseq, session_id
        req = (
            f"{method} {target} RTSP/1.0\r\n"
            f"CSeq: {cseq}\r\n"
            f"User-Agent: QuboStudio/1.0\r\n"
            f"{extra_headers}\r\n"
        )
        cseq += 1
        writer.write(req.encode("ascii"))
        await writer.drain()

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = await asyncio.wait_for(reader.read(4096), timeout=10.0)
            if not chunk:
                raise ConnectionError(f"RTSP server closed connection during {method}")
            buf.extend(chunk)
            if len(buf) > 131072:
                raise ConnectionError("RTSP response header too large")

        sep = buf.index(b"\r\n\r\n")
        head_text = bytes(buf[:sep]).decode("utf-8", errors="replace")
        rest = bytearray(buf[sep + 4 :])

        status_line = head_text.splitlines()[0] if head_text else ""
        if " 200 " not in status_line:
            raise RuntimeError(f"RTSP {method} failed: {status_line}")

        content_len = 0
        for line in head_text.splitlines()[1:]:
            lower = line.lower()
            if lower.startswith("content-length:"):
                content_len = int(line.split(":", 1)[1].strip())
            elif lower.startswith("session:"):
                session_id = line.split(":", 1)[1].strip().split(";")[0]

        while len(rest) < content_len:
            chunk = await asyncio.wait_for(reader.read(4096), timeout=10.0)
            if not chunk:
                break
            rest.extend(chunk)

        return head_text, bytes(rest[:content_len]), bytes(rest[content_len:])

    try:
        desc_hdr, sdp_bytes, _ = await send_rtsp("DESCRIBE", url, "Accept: application/sdp\r\n")
        content_base = ""
        for line in desc_hdr.splitlines():
            if line.lower().startswith("content-base:"):
                content_base = line.split(":", 1)[1].strip()

        tracks = parse_sdp_tracks(sdp_bytes.decode("utf-8", errors="replace"))
        if "video" not in tracks:
            raise RuntimeError("RTSP SDP contains no video track")

        audio_track = tracks.get("audio")
        video_track = tracks["video"]
        audio_ch: int | None = None
        video_ch: int = 0

        next_ch = 0
        if audio_track and audio_track.control:
            audio_ch = next_ch
            t_url = _resolve_track_url(content_base, url, audio_track.control)
            await send_rtsp(
                "SETUP",
                t_url,
                f"Transport: RTP/AVP/TCP;unicast;interleaved={next_ch}-{next_ch + 1}\r\n",
            )
            next_ch += 2

        video_ch = next_ch
        v_url = _resolve_track_url(content_base, url, video_track.control or "trackID=2")
        sess_hdr = f"Session: {session_id}\r\n" if session_id else ""
        await send_rtsp(
            "SETUP",
            v_url,
            f"{sess_hdr}Transport: RTP/AVP/TCP;unicast;interleaved={next_ch}-{next_ch + 1}\r\n",
        )

        _, _, extra = await send_rtsp(
            "PLAY", url, f"Session: {session_id}\r\nRange: npt=0.000-\r\n"
        )

        depack = VideoDepacketizer(sdp_codec=video_track.codec)
        codec_announced = False
        pending_audio: list[bytes] = []
        buf = bytearray(extra)
        last_keepalive = time.monotonic()

        while not stop_event.is_set():
            now = time.monotonic()
            if now - last_keepalive >= 25.0 and session_id:
                last_keepalive = now
                ka = (
                    f"GET_PARAMETER {url} RTSP/1.0\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Session: {session_id}\r\n\r\n"
                )
                cseq += 1
                writer.write(ka.encode("ascii"))
                with contextlib.suppress(Exception):
                    await writer.drain()

            if len(buf) < 4:
                chunk = await asyncio.wait_for(reader.read(32768), timeout=read_timeout)
                if not chunk:
                    break
                buf.extend(chunk)
                continue

            if buf[0] != 0x24:
                # Skip interleaved RTSP response text (e.g. GET_PARAMETER 200 OK)
                idx = buf.find(b"$")
                if idx == -1:
                    buf.clear()
                else:
                    del buf[:idx]
                continue

            ch = buf[1]
            pkt_len = struct.unpack(">H", buf[2:4])[0]
            if len(buf) < 4 + pkt_len:
                chunk = await asyncio.wait_for(reader.read(32768), timeout=read_timeout)
                if not chunk:
                    break
                buf.extend(chunk)
                continue

            pkt = bytes(buf[4 : 4 + pkt_len])
            del buf[: 4 + pkt_len]
            if len(pkt) <= 12:
                continue

            # Parse RTP header (version, padding, extension, CSRC)
            csrc_cnt = pkt[0] & 0x0F
            has_ext = (pkt[0] >> 4) & 1
            off = 12 + csrc_cnt * 4
            if has_ext and len(pkt) >= off + 4:
                ext_words = struct.unpack(">H", pkt[off + 2 : off + 4])[0]
                off += 4 + ext_words * 4
            pad = pkt[-1] if (pkt[0] & 0x20) else 0
            end = len(pkt) - pad if pad else len(pkt)
            if off >= end:
                continue
            payload = pkt[off:end]

            if audio_ch is not None and ch == audio_ch and audio_track is not None:
                adts = depacketize_aac_hbr(
                    payload, sample_rate=audio_track.clock_rate, channels=audio_track.channels
                )
                if adts:
                    total_bytes += len(adts)
                    if codec_announced:
                        await on_audio_bytes(adts)
                    else:
                        pending_audio.append(adts)
                        if len(pending_audio) > 40:
                            pending_audio.pop(0)

            elif ch == video_ch:
                nals = depack.feed_rtp_payload(payload)
                if nals:
                    if not codec_announced and depack.detected_codec is not None:
                        codec_announced = True
                        await on_codec_detected(depack.detected_codec, audio_ch is not None)
                        for a_chunk in pending_audio:
                            await on_audio_bytes(a_chunk)
                        pending_audio.clear()
                    joined = b"".join(nals)
                    total_bytes += len(joined)
                    await on_video_bytes(joined)

        return total_bytes
    finally:
        if session_id:
            with contextlib.suppress(Exception):
                td = f"TEARDOWN {url} RTSP/1.0\r\nCSeq: {cseq}\r\nSession: {session_id}\r\n\r\n"
                writer.write(td.encode("ascii"))
                await asyncio.wait_for(writer.drain(), timeout=1.0)
        with contextlib.suppress(Exception):
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
