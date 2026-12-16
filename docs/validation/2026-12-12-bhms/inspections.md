# What still needs inspection

The [strict ledger](requirements.csv) leaves 31 rows for review. For each row, the
link points to evidence or code to inspect and the last column names what the
reviewer still needs to establish. The [protocol index](../../../spec/bhms/14-conformance.md)
gives the full text and requirement level. These checks do not change any wire-test
status.

Record the target build, configuration, test inputs, observed results, reviewer and
date alongside each decision. Repeat device-specific checks for each driver and
firmware version. Use simulators and isolated test credentials first.

## Client and transport

| Requirement | Starting evidence | Review before relying on it |
| --- | --- | --- |
| BHMS-LIF-022 | [Discovery and negotiation](../../../sdk/python/tests/test_server_client.py) | Follow a new session from connection through capability selection. For a client that skips discovery, check its handling of an unsupported version. |
| BHMS-LIF-053 | [Lost microscope replies](managed-focus-recovery.json) | Suppress a reply after dispatch. Verify the controller stops dependent work until it obtains the matching outcome. A lookup miss must leave the outcome unresolved. |
| BHMS-LIF-071 | [Extension delegation](../../../sdk/python/tests/test_gateway_extension_policy.py) | For each extension, follow calls from an ordinary user through every gateway. Check resource ownership, scope and the policy in effect at dispatch. |
| BHMS-TRN-013 | [Process launcher](../../../sdk/python/src/bhms/transport/stdio.py) | Launch with the actual host environment. Check the state directory and configured credential source, then restart and verify journal continuity. |
| BHMS-TRN-021 | [Listener startup](../../../sdk/python/tests/test_carrier.py) | Inspect each listener configuration, including wildcard and IPv6 addresses. Verify the host rejects an unprotected remote TCP binding. |
| BHMS-TRN-050 | [Transport tests](../../../sdk/python/tests/test_transports.py) | For every custom transport, trace framing, request metadata, multiplexing, cancellation and close. Run the applicable suite over that transport. |
| BHMS-OPS-036 | [Restart matrix](agent-restart-matrix.json), [Python tests](../../../sdk/python/tests/test_agent_journal.py) and [TypeScript tests](../../../sdk/typescript/test/agent_journal.test.ts) | Review every host's key generation, retention window, local journal permissions and backup policy. Check that restarts use the original journal. Changing the requested target under a saved key must fail. |
| BHMS-ERR-002 | [Error mappings](../../../sdk/python/tests/test_errors.py) | Inspect the client's branching on `data.bhmsCode` for cases sharing a JSON-RPC number. Include uncertainty about effects and the server's retry advice. |

## Instruments and agent control

| Requirement | Starting evidence | Review before relying on it |
| --- | --- | --- |
| BHMS-DEV-031 | [Observation checks](../../../sdk/python/tests/test_observation_integrity.py) | Trace each measured completion to a new acquisition after the effect. Try a stale reading with the desired value and a missing sensor response. |
| BHMS-DEV-035 | [Focus controller](../../../examples/bhms/hifi_lab/focus_experiment.py) and [measurement transfer](README.md#checking-measurements-before-setting-another-instrument) | Check how each numeric result identifies invalid or inconclusive measurements. Exercise an input outside the useful measuring range. |
| BHMS-DEV-050 | [Transactional properties](../../../sdk/python/tests/test_server_observations_events.py) | Observe the driver I/O for a fresh read. Identify consuming, state-changing and exclusive acquisitions. Check required authority and ownership. |
| BHMS-DEV-051 | [Retained observations](../../../sdk/python/tests/test_observation_integrity.py) | Compare each property declaration with its weakest data source, including caches and fallback paths. Check simulated and estimated values retain their labels. |
| BHMS-AUTH-015 | [Policy checks](../../../sdk/python/tests/test_hardening_gateway.py) | Compare every effective action grant with the same principal's stop permissions on the resolved namespaced devices. Review any exceptions. |
| BHMS-AUTH-027 | [Interrupted WAL writes](README.md#stopping-a-measurement-during-a-journal-write) and [Compact controls](../../../sdk/python/tests/test_compact_gateway.py) | Repeat the stalled-write trials on the intended device and gateway storage. Include synchronous SQLite I/O, discovery changes, full durability and Node appends, counters, outcomes and compaction. The [Node trials](node-stop-final.json) exercise action intents only. Report receipt, device dispatch and confirmed quiescence separately. |
| BHMS-CMP-036 | [Transmission experiment](README.md#checking-a-measured-wavelength-before-sampling), [sensor simulator](../../../sdk/c/tests/host/sim_filter.c), [verification tests](../../../sdk/python/tests/test_compact_checks.py) | Verify the sensor's independence, acquisition timing and applicable comparison for every measured action. The [passing wire check](filter-conformance.json) covers simulated readings only. |
| BHMS-CMP-052 | [Link allowance](../../../sdk/python/tests/test_compact_v02.py) | Compare the endpoint duration bound, actual frame lengths, line speed and bridge deadline. Check a result arriving in the allowed transport interval. |
| BHMS-CMP-053 | [Token handling](../../../sdk/python/tests/test_compact_stop_tokens.py) | Review token exhaustion, delayed acknowledgements and the session boundary. Verify an old acknowledgement cannot confirm another stop. |
| BHMS-CMP-061 | [AVR measurements](avr-lab.json) and [delayed telemetry](README.md#delayed-telemetry-on-compact-links) | Inspect each endpoint's read callback. Compare the reported sample age with its acquisition point and check the bridge's treatment of unknown age. |
| BHMS-AGT-033 | [Stop confirmation summaries](../../../sdk/python/tests/test_bridge_core.py) and [four gateway and bridge combinations](stop-fanout-matrix.json) | Check each exposed bridge caps its confirmation wait to the peer limit and describes how to verify a pending result. |

## Deployment and claims

| Requirement | Starting evidence | Review before relying on it |
| --- | --- | --- |
| BHMS-SEC-002 | [Python authority](../../../sdk/python/src/bhms/runtime/authority.py) and [Node authority](../../../sdk/typescript/src/server/authority.ts) | Inspect storage of token verifiers and comparison routines at each boundary. Review logs, traces and reports for accidental credential disclosure using a disposable marker. |
| BHMS-SEC-004 | [Transport requirements](../../../spec/bhms/13-security.md) | Document the trust boundary of each listener, including any proxy and the connection behind it. Verify the actual deployment uses the required protection. |
| BHMS-SEC-007 | [Gateway TLS](../../../sdk/python/tests/test_gateway_tls.py) and [Node pinning](../../../sdk/typescript/test/v03_protocol.test.ts) | Test missing TLS configuration, a wrong host and a changed key in isolation. Check when credentials are presented. |
| BHMS-SEC-042 | [Agent stop behavior](../../../sdk/python/tests/test_bridge_core.py) | Review tool descriptions, generated summaries and operator documentation for claims about software stop. Have the equipment owner verify independent physical protections where required. |
| BHMS-SEC-050 | [Compact installation limits](commissioning.md#connect-a-local-compact-instrument) | Confirm exclusive local ownership of the line and the actual board. A serial path and matching layout cannot attest physical identity. |
| BHMS-CNF-001 | [Runner reports](../../../sdk/python/tests/test_conformance_runner.py) | Check the report names the component under test, its version, negotiated protocol version, profiles and transports. Distinguish a bridge from its upstream simulator. |
| BHMS-CNF-002 | [Index comparison](test_recorded_evidence.py) | Match every required ID to exactly one status in its target report. Check reasons for exclusions and retain failed trials. |
| BHMS-CNF-003 | [Report evidence](profile-evidence.json) | Record the exact implementation revision, schema digest, seed, transport and reproducible invocation. This working tree has unpublished changes. Its base revision cannot identify the tested build by itself. |
| BHMS-CNF-004 | [Claim checks](../../../sdk/python/tests/test_conformance_runner.py) | Inspect claim eligibility separately from the command exit status. A skipped inspection still needs evidence before a profile claim. |
| BHMS-CNF-005 | [Fixture declarations](profile-evidence.json) | Trace every physical or simulated label to the actual target, including nested gateways and emulators. Keep the simulated designation for these experiments. |
| BHMS-CNF-006 | [Python examples](../../../sdk/python/tests/test_schema_examples.py) and [Node examples](../../../sdk/typescript/test/golden.test.ts) | Run the accepted and rejected vectors against the validator shipped with the target. Check rejection reasons against the matching schema revision. |
| BHMS-CNF-007 | [Version tests](../../../sdk/python/tests/test_conformance_versions.py) | Confirm each report covers exactly one version. Review which rows are inapplicable when a peer negotiates an earlier version. |
