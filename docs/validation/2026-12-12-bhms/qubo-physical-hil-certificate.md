# BHMS Hardware-in-the-Loop Commissioning Certificate (`cam360`)

- **Device Class (`BHMS-CNF-005`):** `physical`
- **Overall Result:** **PASSED** (`passed=11`, `warning=0`, `failed=0`, `skipped=1`)
- **Generated At:** `2026-12-14T22:12:29.076218Z`
- **Reviewer:** `bhms-automated-physical-hil`
- **Canonical Digest (`reportDigest`):** `sha256:346b3a5b533d5c8c4fe3708cc7e5f3fd5fd8759750359608fccc2f867153591a`

## IQ / OQ / PQ Qualification Matrix

| Phase | Check | Status | Duration | Requirements | Summary |
|---|---|---|---:|---|---|
| **IQ** | `iq_discovery_and_version` | `passed` | 0.6 ms | `BHMS-LIF-022`, `BHMS-CNF-001`, `BHMS-CNF-007` | negotiated protocol 2027-01-15 on qubo-cam360-server |
| **IQ** | `iq_transport_security` | `passed` | 0.0 ms | `BHMS-TRN-021`, `BHMS-SEC-004`, `BHMS-SEC-007` | loopback-bound transport (ws://127.0.0.1); use WSS/TLS before exposing off-host |
| **IQ** | `iq_device_description_and_digest` | `passed` | 4.7 ms | `BHMS-CNF-006`, `BHMS-DEV-051` | device cam360 (20 props, 21 actions); digest match=True |
| **IQ** | `iq_manual_and_pinning` | `passed` | 7.0 ms | `BHMS-SEC-042` | manual provenance=operator-commissioned, sections=['enforced_constraints', 'overview'], stale=False |
| **IQ** | `iq_os_clock_and_rt_profile` | `passed` | 0.4 ms | `BHMS-OBS-003`, `BHMS-CNF-003` | kernel=7.0.0-44-generic (PREEMPT_DYNAMIC), clock=ntp_utc_ns synced=True unc=73.50ms |
| **OQ** | `oq_fresh_observations_and_challenge` | `passed` | 5.0 ms | `BHMS-DEV-031`, `BHMS-DEV-051` | read 9 fresh properties (push-only honest refusals=1) in 4.9ms; challengeEcho=True, clockMeta=True |
| **OQ** | `oq_hazardous_dry_run_guard` | `passed` | 13.5 ms | `BHMS-OPS-036` | dryRun preflight checked 2 hazardous/irreversible action(s) with ZERO physical actuation |
| **OQ** | `oq_lease_exclusivity_and_fencing` | `passed` | 2.4 ms | `BHMS-AUTH-015` | acquired/renewed/released ['cam360/ptz'] (fence=5) in 2.4ms |
| **OQ** | `oq_stop_latency_and_quiescence` | `passed` | 1.9 ms | `BHMS-AUTH-027`, `BHMS-AGT-033`, `BHMS-SEC-042` | 3 software stop trials: p50=0.59ms max=0.67ms (bound=3000.0ms); software stop != physical E-stop (BHMS-SEC-042) |
| **OQ** | `oq_safe_motion_replay_and_restore` | `passed` | 3839.5 ms | `BHMS-OPS-036`, `BHMS-LIF-053` | pan_tilt_move moved (2018ms), idempotent replay=True, restored initial state=True |
| **PQ** | `pq_live_stream_soak_and_cleanup` | `passed` | 8148.1 ms | `BHMS-EVT-031`, `BHMS-EVT-032`, `BHMS-TRN-050` | source=video_jpeg: 17 frames in 8.1s (2.09 fps), sha256_ok=True, dropped=0 |
| **PQ** | `pq_realtime_control_plane` | `skipped` | 0.0 ms | `BHMS-LIF-071` | server does not advertise io.bhms/realtime.v1 |

## Mandatory Human Physical Sign-Offs (Never Replaced by Software)

- [ ] **`BHMS-SEC-042`**: Independent physical E-stop / hardware safety interlock verified by equipment owner (`requires_human_signoff`)
- [ ] **`BHMS-SEC-050`**: Physical cable/network ownership and device identity verified on site (`requires_human_signoff`)

## Live Qubo Physical Hardware Evidence

- **Model:** `Qubo Smart Cam 360 3MP (HCP01)` (`cam3602K3MP14`)
- **First Live RTSPS Frame:** `6.42 s` (`960x540`)
- **Wi-Fi RSSI / Ambient Luma:** `-29.0 dBm` / `152.8`
- **PTZ Restored:** `True` (`[95.0, -200.0]` → `[95.0, -200.0]`)
- **Intruder Siren Physically Silent:** `True`
- **Live `ws-binary` JPEG Stream:** `{'framesReceived': 4, 'allValidJpeg': True, 'mediaTypes': ['image/jpeg'], 'avgPayloadBytes': 52140.5, 'monotonicSeqs': True}`
- **Live `AgentBridge` + Manual + Skill + Multimodal Capture E2E:** `{'findOk': True, 'describeOk': True, 'manualOk': True, 'skillToolOk': True, 'catalogSkillLoaded': True, 'readOk': True, 'captureFrameOk': True, 'multimodalImageProjected': True, 'sirenUnleasedBlocked': True, 'sirenDryRunSafe': True}`
