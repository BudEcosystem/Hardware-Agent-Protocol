# Qubo Camera Studio (`qubo_studio`)

Local web dashboard, low-latency video+audio stream relay, recorder, and full hardware controller for your **Qubo Smart Cam 360 3MP (`HCP01` / `cam3602K3MP14`)**, running on **`http://127.0.0.1:8765`** without needing to switch Wi-Fi networks.

## Quick Start

```bash
/home/bud/Desktop/bud/hms/qubo_studio/start.sh
```

Then open **http://127.0.0.1:8765** in your browser.
Session tokens are stored locally with `0600` permissions in `~/.qubopy_session.json` (shared with the `qubopy` CLI).

## Architecture Overview

```
[Qubo Cam360 3MP on Asianet_2.4G-10B901 (192.168.1.4)]
        │  Outbound TLS MQTT + Wowza RTSPS push
        ▼
[Qubo Cloud: srvcapp.platform.quboworld.com / mqtt.platform.quboworld.com / wowza.platform.quboworld.com]
        │  Authenticated REST + MQTT (8883) + RTSPS (443)
        ▼
[Qubo Camera Studio Backend on Asianet_5G-10B901 (192.168.1.5 -> 127.0.0.1:8765)]
  ├── session.py         -> Email+Password & Phone+OTP login, ~/.qubopy_session.json (0600)
  ├── camera_manager.py  -> Device discovery, shadow sync, PTZ/audio/vision controls, presets, MQTT
  ├── rtsp_ingest.py     -> Direct TLS RTSPS client + HEVC-in-H.264-RTP & AAC-hbr depacketizer
  ├── stream_relay.py    -> Dual-pipe FFmpeg H.264+AAC fMP4 muxer, multi-viewer fan-out, snapshots, MP4 capture
  └── server.py          -> FastAPI REST + WebSocket API + static dark-mode Studio UI
        │  WS /ws/stream (fMP4 MSE), WS /ws/events (MQTT), HTTP /api/*
        ▼
[Local Browser at http://127.0.0.1:8765]
```

## Key Technical Discovery (HEVC-in-H.264-RTP)

The `Cam360 3MP` (`HCP01`) firmware sends **2304×1296 H.265/HEVC** NAL units wrapped inside **H.264 RTP FU-A** packets alongside dummy H.264 SPS/PPS headers (`0x67`/`0x68`), while Wowza's SDP declares `a=rtpmap:97 H264/90000`. Standard `ffmpeg` and `vlc` fail with `data partitioning is not implemented`.

`qubo_studio/rtsp_ingest.py` handles this natively by:
- Opening RTSPS over TLS (`port 443`, TCP interleaved),
- Auto-detecting HEVC VPS (`0x40 0x01`, note `0x40 & 0x1F == 0`) / SPS (`0x42 0x01`) / PPS (`0x44 0x01`),
- Stripping dummy `0x67`/`0x68` NALs and reassembling RFC 6184 FU-A slices into Annex-B HEVC,
- Unpacking RFC 3640 `AAC-hbr` (16 kHz mono) audio packets into ADTS frames,
- Piping both elementary streams via dual OS pipes (`pipe:<v_fd>`, `pipe:<a_fd>`) into FFmpeg with `-use_wallclock_as_timestamps 1` to output browser-compatible **H.264 Baseline (`avc1.42c01f`) + 44.1 kHz AAC (`mp4a.40.2`)** fragmented MP4.

## Running Tests

```bash
cd /home/bud/Desktop/bud/hms/qubo_studio
./.venv/bin/pytest -v
```
