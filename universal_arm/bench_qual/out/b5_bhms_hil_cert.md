# BHMS Hardware-in-the-Loop Commissioning Certificate (`tendobrick-arm`)

- **Device Class (`BHMS-CNF-005`):** `simulated`
- **Overall Result:** **PASSED** (`passed=10`, `warning=1`, `failed=0`, `skipped=0`)
- **Generated At:** `2026-12-16T03:10:28.343476Z`
- **Reviewer:** `automated-hil`
- **Canonical Digest (`reportDigest`):** `sha256:d60075ea0cda769fabbeaea36c597cee758a9c93f2117c6760c00def95bf7a78`

## IQ / OQ / PQ Qualification Matrix

| Phase | Check | Status | Duration | Requirements | Summary |
|---|---|---|---:|---|---|
| **IQ** | `iq_discovery_and_version` | `passed` | 0.5 ms | `BHMS-LIF-022`, `BHMS-CNF-001`, `BHMS-CNF-007` | negotiated protocol 2027-01-15 on tendobrick-arm-server |
| **IQ** | `iq_transport_security` | `passed` | 0.0 ms | `BHMS-TRN-021`, `BHMS-SEC-004`, `BHMS-SEC-007` | loopback-bound transport (ws://127.0.0.1); use WSS/TLS before exposing off-host |
| **IQ** | `iq_device_description_and_digest` | `passed` | 2.8 ms | `BHMS-CNF-006`, `BHMS-DEV-051` | device tendobrick-arm (18 props, 8 actions); digest match=True |
| **IQ** | `iq_manual_and_pinning` | `passed` | 3.9 ms | `BHMS-SEC-042` | manual provenance=operator-commissioned, sections=['enforced_constraints', 'overview'], stale=False |
| **IQ** | `iq_os_clock_and_rt_profile` | `warning` | 0.4 ms | `BHMS-OBS-003`, `BHMS-CNF-003` | kernel=7.0.0-44-generic (PREEMPT_DYNAMIC), clock=ntp_utc_ns synced=True unc=1007.00ms |
| **OQ** | `oq_fresh_observations_and_challenge` | `passed` | 1.3 ms | `BHMS-DEV-031`, `BHMS-DEV-051` | read 10 fresh properties (push-only honest refusals=0) in 1.2ms; challengeEcho=True, clockMeta=True |
| **OQ** | `oq_hazardous_dry_run_guard` | `passed` | 1.6 ms | `BHMS-OPS-036` | dryRun preflight checked 1 hazardous/irreversible action(s) with ZERO physical actuation |
| **OQ** | `oq_lease_exclusivity_and_fencing` | `passed` | 1.2 ms | `BHMS-AUTH-015` | acquired/renewed/released ['tendobrick-arm'] (fence=3) in 1.2ms |
| **OQ** | `oq_stop_latency_and_quiescence` | `passed` | 2.0 ms | `BHMS-AUTH-027`, `BHMS-AGT-033`, `BHMS-SEC-042` | 3 software stop trials: p50=0.51ms max=0.61ms (bound=500.0ms); software stop != physical E-stop (BHMS-SEC-042) |
| **PQ** | `pq_live_stream_soak_and_cleanup` | `passed` | 2033.8 ms | `BHMS-EVT-031`, `BHMS-EVT-032`, `BHMS-TRN-050` | source=wrist_camera: 29 frames in 2.0s (14.26 fps), sha256_ok=True, dropped=0 |
| **PQ** | `pq_realtime_control_plane` | `passed` | 8.8 ms | `BHMS-LIF-071` | channel=joint_impedance (250.0 Hz): 20 zero-fsync frames, p50=0.32ms |

## Mandatory Human Physical Sign-Offs (Never Replaced by Software)

- [ ] **`BHMS-SEC-042`**: Independent physical E-stop / hardware safety interlock verified by equipment owner (`requires_human_signoff`)
- [ ] **`BHMS-SEC-050`**: Physical cable/network ownership and device identity verified on site (`requires_human_signoff`)
