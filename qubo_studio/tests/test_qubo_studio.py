"""End-to-end tests for Qubo Camera Studio backend, stream relay, captures, and controls."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from qubopy.devices import QuboCamera
from qubopy.models import DeviceModelInfo, DeviceShadow

from qubo_studio.camera_manager import parse_ptz_string
from qubo_studio.rtsp_ingest import VideoDepacketizer, depacketize_aac_hbr, parse_sdp_tracks
from qubo_studio.server import create_app
from qubo_studio.session import SessionManager
from qubo_studio.stream_relay import StreamRelay


def _make_mock_camera() -> tuple[QuboCamera, AsyncMock]:
    mock_client = AsyncMock()
    mock_client.auth = AsyncMock()
    mock_client.auth.device_id = "mobile-test-01"
    mock_client.update_shadow_attribute = AsyncMock(return_value={"status": "SUCCESS"})
    mock_client.send_command = AsyncMock(return_value={"status": "SUCCESS"})
    mock_client.get_device_shadow = AsyncMock(
        return_value=DeviceShadow(
            device_uuid="cam-qubo-1",
            reported={
                "camera_enabled": True,
                "night_mode": "auto",
                "ptz_position": "10,-20",
                "motion_tracking": False,
                "siren": False,
                "ip_address": "192.168.1.4",
                "wifi_ssid": "Asianet_2.4G-10B901",
                "signal_strength": "-52",
                "sd_card_status": "statusOk",
                "sd_available_storage": "24000",
                "sd_total_storage": "64000",
            },
            raw={
                "services": [
                    {
                        "service": "cameraFunction",
                        "attributes": {"state": {"value": "enable"}},
                    },
                    {
                        "service": "panTiltControl",
                        "attributes": {"horizontalVerticalPostion": {"value": "10,-20"}},
                    },
                    {
                        "service": "audioControl",
                        "attributes": {"microphone": {"value": "enable"}, "speakerVolume": {"value": "80"}},
                    },
                ]
            },
        )
    )
    mock_client.get_device_storage = AsyncMock(return_value={"status": "statusOk"})
    mock_client.get_camera_rtsp_support = AsyncMock(
        return_value=type("RtspInfo", (), {"is_supported": False, "stream_url": None, "username": None})()
    )
    mock_client.get_device_events = AsyncMock(return_value=[])
    mock_client.get_ooi_events = AsyncMock(return_value=[])

    info = DeviceModelInfo(
        uuid="cam-qubo-1",
        deviceId="cam-qubo-1",
        name="Living Room Qubo",
        model="HCP02A",
        type="Camera",
        unitUUID="unit-1",
        entityUUID="entity-1",
    )
    shadow = DeviceShadow(
        device_uuid="cam-qubo-1",
        reported={
            "camera_enabled": True,
            "night_mode": "auto",
            "ptz_position": "10,-20",
            "motion_tracking": False,
            "siren": False,
            "ip_address": "192.168.1.4",
            "wifi_ssid": "Asianet_2.4G-10B901",
            "signal_strength": "-52",
            "sd_card_status": "statusOk",
            "sd_available_storage": "24000",
            "sd_total_storage": "64000",
        },
        raw={
            "services": [
                {
                    "service": "cameraFunction",
                    "attributes": {"state": {"value": "enable"}},
                },
                {
                    "service": "audioControl",
                    "attributes": {"microphone": {"value": "enable"}, "speakerVolume": {"value": "80"}},
                },
            ]
        },
    )
    cam = QuboCamera(info, mock_client, shadow)
    return cam, mock_client


def test_parse_ptz_string() -> None:
    assert parse_ptz_string("0,-181") == (0, -181)
    assert parse_ptz_string("45, 30") == (45, 30)
    assert parse_ptz_string("") == (0, 0)


def test_rtsp_ingest_hevc_in_h264_and_aac() -> None:
    sdp = (
        "v=0\r\n"
        "m=audio 0 RTP/AVP 96\r\n"
        "a=rtpmap:96 mpeg4-generic/16000/1\r\n"
        "a=control:trackID=1\r\n"
        "m=video 0 RTP/AVP 97\r\n"
        "a=rtpmap:97 H264/90000\r\n"
        "a=control:trackID=2\r\n"
    )
    tracks = parse_sdp_tracks(sdp)
    assert tracks["audio"].clock_rate == 16000
    assert tracks["audio"].channels == 1
    assert tracks["video"].control == "trackID=2"

    # Simulate Qubo Cam360 3MP sequence: dummy H264 SPS/PPS, HEVC VPS/SPS/PPS, FU-A IDR
    dp = VideoDepacketizer(sdp_codec="H264")
    assert dp.feed_rtp_payload(bytes.fromhex("67640016acd9")) == []
    assert dp.feed_rtp_payload(bytes.fromhex("68ebe3cb22c0")) == []
    vps_out = dp.feed_rtp_payload(bytes.fromhex("40010c01ffff0140"))
    assert dp.detected_codec == "hevc"
    # Dummy 0x67/0x68 must be dropped; HEVC VPS (0x40 0x01) must be preserved
    assert len(vps_out) == 1
    assert vps_out[0] == b"\x00\x00\x00\x01" + bytes.fromhex("40010c01ffff0140")

    # FU-A start (0x3c 0x86 -> reconstructed 0x26) + end (0x3c 0x46)
    assert dp.feed_rtp_payload(bytes.fromhex("3c8601af3e")) == []
    idr_out = dp.feed_rtp_payload(bytes.fromhex("3c46deadbeef"))
    assert len(idr_out) == 1
    assert idr_out[0] == b"\x00\x00\x00\x01" + bytes.fromhex("2601af3edeadbeef")

    # AAC-hbr RFC 3640: 1 AU of 4 bytes -> 16-bit au_hdr_bits=16, au_hdr=(4<<3)=0x0020
    aac_rtp = bytes.fromhex("0010002011223344")
    adts = depacketize_aac_hbr(aac_rtp, sample_rate=16000, channels=1)
    assert len(adts) == 7 + 4
    assert adts[:2] == b"\xff\xf1"
    assert adts[7:] == bytes.fromhex("11223344")


def test_session_manager_permissions_and_persistence(tmp_path: Path) -> None:
    sess_file = tmp_path / ".qubopy_session.json"
    mgr = SessionManager(session_path=sess_file)
    assert mgr.get_status()["authenticated"] is False

    mgr.save_session_dict(
        {"accessToken": "header.e30.sig", "refreshToken": "ref-123", "uuid": "u-1", "email": "a@b.com"}
    )
    mode = stat.S_IMODE(os.stat(sess_file).st_mode)
    assert mode == 0o600

    st = mgr.get_status()
    assert st["authenticated"] is True
    assert st["has_refresh_token"] is True
    assert st["email"] == "a@b.com"

    mgr.clear_session()
    assert mgr.get_status()["authenticated"] is False


@pytest.mark.asyncio
async def test_stream_relay_demo_video_audio_snapshot_and_recording(tmp_path: Path) -> None:
    relay = StreamRelay(captures_dir=tmp_path)
    q = relay.subscribe()
    try:
        await relay.start_demo(quality="low")
        ready = await relay.wait_for_init(timeout=12.0)
        assert ready, "StreamRelay failed to produce fMP4 init segment"

        # Wait for a few fragments to arrive
        got_mime = False
        got_init = False
        frag_count = 0
        deadline = asyncio.get_event_loop().time() + 10.0
        while asyncio.get_event_loop().time() < deadline and frag_count < 2:
            kind, payload = await asyncio.wait_for(q.get(), timeout=5.0)
            if kind == "mime":
                got_mime = True
                assert "avc1." in str(payload)
                assert "mp4a.40.2" in str(payload)
            elif kind == "init":
                got_init = True
                assert isinstance(payload, bytes) and b"ftyp" in payload and b"moov" in payload
            elif kind == "frag":
                frag_count += 1
                assert isinstance(payload, bytes) and b"moof" in payload and b"mdat" in payload

        assert got_mime and got_init and frag_count >= 2
        st = relay.get_status()
        assert st["has_audio"] is True
        assert st["state"] == "streaming"

        # Test JPEG snapshot extraction
        snap = await relay.capture_snapshot(label="test_snap")
        snap_path = tmp_path / snap["filename"]
        assert snap_path.exists()
        assert snap_path.read_bytes()[:2] == b"\xff\xd8"  # valid JPEG SOI

        # Test MP4 video+audio recording capture
        rec = await relay.start_recording(label="test_rec")
        assert rec["filename"].endswith(".mp4")
        await asyncio.sleep(2.5)
        saved = await relay.stop_recording()
        mp4_path = tmp_path / saved["filename"]
        assert mp4_path.exists() and mp4_path.stat().st_size > 1024

        # Verify captured MP4 has BOTH H.264 video and AAC audio using ffprobe
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name",
                "-of",
                "json",
                str(mp4_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        streams = json.loads(probe.stdout)["streams"]
        codec_types = {s["codec_type"] for s in streams}
        assert "video" in codec_types
        assert "audio" in codec_types
    finally:
        relay.unsubscribe(q)
        await relay.stop()


def test_api_camera_controls_presets_and_ws_stream(tmp_path: Path) -> None:
    app = create_app(
        session_path=tmp_path / "session.json",
        captures_dir=tmp_path / "captures",
        presets_path=tmp_path / "presets.json",
    )
    cam, mock_client = _make_mock_camera()

    with TestClient(app) as client:
        # Inject mock camera into manager to verify all control endpoints
        app.state.cam_mgr._client = mock_client
        app.state.cam_mgr._devices = [cam]
        app.state.cam_mgr._ptz_cache[cam.device_id] = (10, -20)

        # Devices endpoint
        r = client.get("/api/devices")
        assert r.status_code == 200
        cams = r.json()["cameras"]
        assert len(cams) == 1
        assert cams[0]["network"]["lan_ip"] == "192.168.1.4"
        assert "audioControl" in cams[0]["services"]

        # PTZ relative nudge & absolute move
        r = client.post(f"/api/cameras/{cam.device_id}/ptz", json={"dx": 25, "dy": 10})
        assert r.status_code == 200
        assert r.json()["x"] == 35 and r.json()["y"] == -10

        r = client.post(f"/api/cameras/{cam.device_id}/ptz", json={"x": 0, "y": 0})
        assert r.status_code == 200
        assert r.json()["x"] == 0 and r.json()["y"] == 0

        # Presets CRUD
        r = client.post(
            f"/api/cameras/{cam.device_id}/presets", json={"name": "Desk", "x": 40, "y": -15}
        )
        assert r.status_code == 200
        assert len(r.json()["presets"]) == 1

        # Privacy, Night Mode, Motion Tracking, Siren, Dynamic Audio Attribute
        assert client.post(f"/api/cameras/{cam.device_id}/privacy", json={"enabled": True}).status_code == 200
        assert client.post(f"/api/cameras/{cam.device_id}/night-mode", json={"mode": "true"}).status_code == 200
        assert client.post(f"/api/cameras/{cam.device_id}/motion-tracking", json={"enabled": True}).status_code == 200
        assert client.post(f"/api/cameras/{cam.device_id}/siren", json={"enabled": True}).status_code == 200
        assert (
            client.post(
                f"/api/cameras/{cam.device_id}/attribute",
                json={"service": "audioControl", "attribute": "speakerVolume", "value": "90"},
            ).status_code
            == 200
        )

        # Demo stream via API + WebSocket fMP4 receive
        assert client.post("/api/stream/start", json={"mode": "demo", "quality": "low"}).status_code == 200
        with client.websocket_connect("/ws/stream") as ws:
            mime_msg = json.loads(ws.receive_text())
            assert mime_msg["type"] == "mime"
            init_bytes = ws.receive_bytes()
            assert b"ftyp" in init_bytes and b"moov" in init_bytes
            frag_bytes = ws.receive_bytes()
            assert b"moof" in frag_bytes and b"mdat" in frag_bytes

        assert client.post("/api/stream/stop").status_code == 200
