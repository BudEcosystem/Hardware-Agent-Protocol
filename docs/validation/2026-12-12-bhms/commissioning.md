# Commissioning a simulated device with BHMS

Use [the sensor fixture](../../../sdk/python/tests/test_discovery_transport.py) to exercise the Python gateway's discovery extension. It creates its own trust root, local WSS server and temporary gateway state. The UDP test redirects the multicast address to a private loopback port. No LAN scan, live equipment or external credentials are required.

```bash
(cd sdk/python && PYTHONPATH="$PWD/src" python3 -m pytest -q -rs tests/test_discovery*.py tests/test_scpi_discovery.py tests/test_gateway_extension_policy.py)
```

The TLS cases require `cryptography`, available with `pip install -e 'sdk/python[discovery]'`. Check the pytest skip count. The transport fixture exposes a simulated temperature probe, a reset action and an event. The read result is 24.5 °C. The [recovery fixture](../../../sdk/python/tests/test_discovery_recovery.py) runs the gateway CLI in a disposable child process, kills that process after approval and reconnects to the same simulated instrument through a fresh process. The [serial fixture](../../../sdk/python/tests/test_discovery_compact.py) needs Linux, CMake and a C compiler. It builds native C simulators and creates its own directory of pseudo-terminal links.

## Choose how to expose the device

| Available interface | Integration path | Existing implementation |
| --- | --- | --- |
| The device can run a BHMS server | Serve a description, observations, actions and events directly. Advertise a WSS endpoint or register its URL with the operator. | [Python sensor fixture](../../../sdk/python/tests/test_discovery_transport.py), [TypeScript guide](../../bhms/guides/typescript.md) |
| Firmware can speak the compact binding | Use the MCU endpoint on a dedicated local link. Supply a gateway sidecar describing resources, units and bounds. | [C SDK](../../../sdk/c/README.md), [Arduino guide](../../bhms/guides/arduino.md) |
| The instrument already uses another protocol | A host driver translates it to BHMS. Only expose operations that the driver can implement and reconcile. | [Instrument guide](../../bhms/guides/wrap-an-instrument.md), [SimLab adapters](../../../simlab/src/simlab/adapters/) |
| Only manual controls are available | An independently verified retrofit must provide actuation and sensing. Keep unsupported operations unavailable. | [SimLab](../../../simlab/README.md) tests a simulated manual knob and slip |

A gateway can expose a common API without installing a full server on every MCU. Discovery of a serial path alone gives no description of the connected hardware, its permissions or its behavior.

## Verify setpoints before using the next instrument

For a measured Compact action, inspect `verifiedBy` and `compact.checks`
in the full description. The [filter example](../../../sdk/c/tests/host/filter.sidecar.json)
requires a wavelength within ±0.5 nm of the admitted argument and a true
lock signal. Confirm how the board acquires each reading, whether it can
take a sample on demand and how the uncertainty compares with the tolerance.
The gateway cannot tell if firmware echoes a command as a measurement.

Deploy a gateway that understands the checks and match the sidecar digest
to the firmware. Use `require_verified: true` on `bhms_invoke` and only
advance on a completed operation with a verified effect. On `UNVERIFIED`,
stop that branch, retain the measurements and inspect the device state
before deciding on recovery. The action may already have occurred.
Without checks, obtain separate evidence of agreement for any step that
depends on reaching a target. See the [transmission experiment](README.md#checking-a-measured-wavelength-before-sampling).

For a program, check the [step grammar](../../../spec/bhms/08-programs.md#82-program-format)
and put `"require": {"effect": "verified"}` on each `invoke` that must
succeed before sampling. This needs `bhmsProgram` version `2027-01-15`
or later. Test a failed measurement with simulators and verify the next
instrument receives no command. Review the new program digest before
granting access. The [program experiment](README.md#requiring-verification-in-a-multi-instrument-program)
shows the effect of omitting this field.

Before granting access to a registered program that passes measurements
between devices, compare their units. In the program, record a
`descriptionDigests` map covering every referenced device. Validate it under
the runner's policy. A new description may require a new conversion or
a different instrument. Keep the old key for looking up work already done.
The [unit change experiment](README.md#replaying-a-program-after-an-instrument-changes-units)
demonstrates why a verified setting alone cannot establish that the workflow
selected the right quantity.

## Operator and agent access

Use a gateway URL for ongoing service. For example, point the operator CLI at the gateway's Unix socket. Set `CANDIDATE` to the ID returned by discovery. Verify the physical assignment or TLS public key independently before supplying `FINGERPRINT`.

```bash
export BHMS_URL=unix:/run/bhms/lab.sock
bhms discover
bhms discover --cached --inspect "$CANDIDATE"
bhms commission "$CANDIDATE" --as lab --fingerprint "$FINGERPRINT" --tier guest-read --remember
bhms ls --json
bhms unmount lab
```

`discover` prints JSON. `--cached` skips scanning. Inspection can contact a WSS candidate or send an identity query to an assigned SCPI instrument. Commissioning and removal ask for confirmation. The CLI defaults to `guest-read`. Use `commissioned-bounded` with a separate policy for operations such as `invoke:lab/bench-rig/set_level`. Omit `--remember` for a session-only grant. A TOML file in place of the URL runs a private gateway that exits when the command finishes, so CLI commissioning with a file needs `--remember`. Removal revokes access. It gives no assurance about physical motion or output state.

For a model-facing client use a separate, restricted principal. Keep the operator credential and `discovery:commission` off the model host session. An application that holds commissioning authority can answer an elicitation itself. The form records an explicit decision by that principal and cannot independently attest that a human was present.

With `AgentBridge(client, discovery_tool=True)` or `bhms mcp "$BHMS_URL" --discovery-tool`, the optional `bhms_candidates` tool lists up to 50 candidate IDs, source types, statuses and Compact, BLE or SCPI profile availability at a time. Use `{"scan":true}` to refresh configured sources and `{"offset":50}` for the next cached page. A partial scan can include `unavailableSources`. Untrusted candidate IDs are data. The projection omits names, TXT records, network addresses, paths, fingerprints and approval data. It has no commissioning or removal operation. Use `bhms_find` for mounted devices.

Gateway-local extension handlers enforce their own scopes. An [extension forwarded to another server](../../../sdk/python/tests/test_gateway_extension_policy.py) uses the gateway's upstream identity. The Python gateway checks the calling principal before forwarding. It permits specific descriptive methods with read access, including discovery list, scan and inspection with `discovery:read`. Other forwarded extension methods require an administrator. Attach a scoped handler locally when a non-administrator needs an effectful extension. Guest mounts also block generic extension forwarding.

## Bluetooth LE instruments

Run the [eight-light experiment](run_ble_lab.py) with the [audit instructions](README.md#reproduce-from-the-repository-root) to test without a radio. It uses [Bumble](https://google.github.io/bumble/) and virtual Bluetooth controllers. The [CLI test](../../../sdk/python/tests/test_ble_discovery.py) substitutes a virtual controller for the configured port and exercises the commands below. USB and serial HCI hardware still need qualification.

For a supervised deployment on Linux, install `pip install -e 'sdk/python[ble]'` in the gateway environment. Use a dedicated local HCI controller that no other process owns. Choose its correct USB index or a serial HCI path such as `serial:/dev/ttyACM0,115200`. Assign a unique, stable random address to the central. The example values and [optical tile profile](../../../examples/bhms/ble/optical-tile.json) describe the simulator. Replace them with settings and a reviewed profile for the instrument. Paths are relative to the TOML file.

```toml
[gateway]
state_dir = "state"

[discovery.ble]
hci = "usb:0"
address = "F0:00:00:00:00:01"
bonds = "bonds"
profiles = ["optical-tile.json"]
scan_ms = 1500
timeout_ms = 3000
```

Run these commands locally as the gateway user with the service stopped. Each TOML command uses the controller exclusively for its lifetime.

1. Run `bhms discover gateway.toml`. A passive scan looks for connectable devices advertising exactly one configured service. Copy `ble.address` into `ADDR`, preserving the `/P` suffix for a public address. Static random addresses have no suffix. Verify the physical assignment. The advertisement alone proves no identity. Unmounted records expire after 30 seconds or disappear on a successful scan that no longer sees them.
2. Put the instrument into its pairing mode. Run `bhms ble-pair gateway.toml "$ADDR"`. Compare all six digits on both displays before accepting on both sides. This local command requires authenticated LE Secure Connections with numeric comparison. The gateway exposes no remote pairing operation. A private directory (0700) holds the bond files (0600). Keep it and its parent under operator control. The command refuses to overwrite a bond. If either side loses its record, revoke the old grant and follow the instrument's procedure for removing the old bond before pairing again.
3. Run `bhms discover gateway.toml` again. Check `ble.paired`, `ble.address`, `ble.service`, `ble.deviceId` and `ble.profileDigest`. Set `CANDIDATE` to the candidate ID and `PIN` to `ble.bindingFingerprint` after verifying the selection. This value binds the controller setting, local and remote addresses and profile digest to the bond key. Commissioning checks the encrypted connection, service and required read and write properties. The approval journal contains no bond key.

```bash
bhms commission gateway.toml "$CANDIDATE" --as light0 --fingerprint "$PIN" --tier commissioned-bounded --remember
bhms read gateway.toml light0/tile illuminance --fresh --json
```

4. Restart the service for continuing agent access. Use a restricted principal with `read`, `lease` and the specific invoke scope such as `invoke:light0/tile/set_level`. Configure narrower bounds where appropriate. After a link loss, check every operation under the affected lease, including operations on other instruments. Reconcile any uncertain write using its original operation key and independent readback. Obtain a fresh lease before resuming. Removing a mount revokes its grant. Local bond removal and clearing the instrument's bond are separate operations.

The serial HCI option on Linux uses `/proc/self/fd` to open the locked terminal. Its advisory lock coordinates cooperating bridges. Keep the controller exclusively assigned even while the gateway is offline. Recheck the USB index or serial port after reconnecting hardware. A changed port setting changes the binding fingerprint.

**Profile limits.** The [adapter](../../../sdk/python/src/bhms/gateway/ble.py) accepts one local JSON profile per advertised service. Use uppercase 16-bit or 128-bit UUIDs. Map each field to a single characteristic with a one-byte boolean (0 or 1) or a bounded integer encoding (`u8`, `i8`, `u16le`, `i16le`, `u32le`, `i32le`). A numeric reading is the wire value times `scale` in the declared unit. A write must be exactly representable and within bounds. An optional `require_true` names a passive boolean sampled immediately before the write. A write response acknowledges receipt. Verify the resulting effect separately.

Reads default to transactions requiring a lease and an invoke grant. Set `passive` only for a read without side effects. Give `max_sample_age_ms` only when the instrument supplies a defensible upper bound on sample age at read time. Zero means sampled on read. Without a bound, even a successful fresh request cannot prove a maximum age. The current profile excludes rotating private addresses, Just Works and passkey-only pairing, unsolicited notifications, long values and writes without response.

## Assign a Modbus TCP unit

Use the [register profile example](../../bhms/guides/wrap-an-instrument.md#modbus-tcp)
for a unit whose register addresses and semantics are already known. The Python
gateway can load it as an upstream with `type = "modbus-tcp"`. The gateway
sends a passive register read on startup and during health checks. Confirm
with the equipment owner that this read is repeatable and free of side
effects before starting it. Keep `read_only = true` until the monitored
value, scaling, signedness and unit match an independent reference.
The [timer trial](README.md#integrating-light-with-modbus-tcp) uses
twelve unit IDs on one simulated endpoint and a separate counter server.

## Connect an SCPI instrument

The [mixed laboratory experiment](run_legacy_lab.py) starts a SimLab balance and a HiFi resistor meter on separate ephemeral loopback ports per station. It defaults to four stations. The gateway selects the [balance](../../../examples/bhms/scpi_profiles/balance.json) and [meter](../../../examples/bhms/scpi_profiles/meter.json) profiles from a common list. Run the experiment at the repository root with the Python SDK, SimLab and its test dependencies installed.

```bash
PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD" python3 docs/validation/2026-12-12-bhms/run_legacy_lab.py
```

The following TOML illustrates a dedicated TCP endpoint and a separate serial line. The paths are relative to the gateway configuration. Replace the sample addresses with assignments from the operator. The JSON profiles in this example apply only to the simulators.

```toml
[discovery]
scpi_profiles = ["balance.json", "meter.json"]
usb_serial_dir = "by-id"

[[discovery.scpi]]
id = "bench"
host = "127.0.0.1"
port = 5025
timeout_ms = 1000

[[discovery.scpi]]
id = "rack"
by_id = "usb-SCPI"
baud = 9600
```

1. Assign only dedicated SCPI endpoints. This adapter supports line-oriented ASCII with an LF or CRLF reply of at most 1,024 bytes. The serial path uses a by-id link to a local terminal. Avoid hardware where opening the port, changing its settings or probing can cause a reset or other unsafe effect.
2. Use `bhms discover` to list the configured candidates without sending SCPI traffic. Run `bhms discover --cached --inspect scpi-bench` to send `*IDN?`. Compare `untrustedIdentity` with independent records. A missing or ambiguous driver cannot be commissioned. For a previously unknown model review the instrument documentation and install a suitable local profile, then restart discovery.
3. Check the displayed `candidate.scpi.deviceId` and `profileDigest`. Supply `candidate.scpi.bindingFingerprint` to `bhms commission`. An approval binds the endpoint and settings, the full identity including serial number and firmware, the selected profile and any configured TLS mode and key pin. Changing these requires fresh approval. On restart a conflicting profile suspends the mount. A live identity mismatch leaves the instrument unavailable.
4. For a fresh reading with `readEffect: transaction`, give the principal `read`, `lease` and the matching invoke permission, for example `invoke:scpi-a0/meter/resistance`. A guest mount cannot consume a sample. Each profile command also requires a lease and its own invoke scope. Check the output of `bhms describe` for units, resource names and bounds.
5. After any uncertain write, query the current state and reconcile before acting again. Reusing the original operation key retrieves the existing result. An automatic retry under a fresh key could repeat the effect.

On a restart, inspect the upstream status before sending a command.
The adapter distinguishes a timeout, a malformed identity, a changed
identity and an endpoint verification failure. A changed identity calls
for independent verification of the instrument. If many independent peers
time out together, check host scheduling and storage delays too. The
[64-balance trial](README.md#restoring-64-instruments-on-a-slow-host)
shows how a delay during journal startup affected otherwise healthy peers.

**Transport identity.** Plain TCP and serial rely on operator control of the path. Anyone who can impersonate the instrument can return the same identity. Use TLS for a network instrument or trusted local adapter supporting it. Add this table immediately after the TCP entry, replacing the example public key pin and local paths. The server certificate must cover the configured IP. Supplying both client files enables mutual TLS. Omit both for server authentication only. The discovery extra supplies `cryptography`. When TLS ends at an adapter, its downstream device assignment still requires independent verification.

```toml
[discovery.scpi.tls]
ca_file = "lab-ca.pem"
spki = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
client_cert = "instrument-client.pem"
client_key = "instrument-client.key"
```

**Profile contract.** Define one exact manufacturer and model per local JSON file. Give the device a unique local name, ID and capability list. The gateway validates generated descriptions at startup. A property defines a single query, a boolean or a bounded numeric quantity with units, and the evidence it can supply. Mark a query `passive` only after verifying that it cannot trigger acquisition, consume a sample or change state. The default is transactional. A boolean accepts only `0` or `1`. Malformed, non-finite and out-of-range readings are invalid. Review model-specific error sentinels separately.

Actions accept one fixed command header and optionally a bounded numeric argument named `value`. An optional `require_true` names a passive boolean checked under the same lock immediately before dispatch. The device state can still change between that check and the command. A successful `*OPC?` and empty error queue provide reported completion. Lost replies, timeouts and nonzero errors after dispatch leave the outcome unknown. The adapter consumes the error queue entry, so only use point-to-point links. There is no physical stop procedure. For hazardous operations, shared buses, binary transfers, additional acknowledgement rules or dedicated hardware interlocks, use an instrument-specific adapter.

## Connect a local Compact instrument

The following profile matches a family of identical simulated boards. Install a reviewed [sidecar](../../../sdk/c/tests/host/bench.sidecar.json) beside the gateway TOML. The test creates the `by-id` directory and links automatically. For a dedicated Linux USB line, the default directory is `/dev/serial/by-id`.

```toml
[gateway]
state_dir = "state"

[discovery]
usb_serial_dir = "by-id"

[[discovery.compact]]
by_id = "usb-Bud_Bench_*"
sidecar = "bench.sidecar.json"
baud = 115200
# require_session_tag = true   # enable for firmware with tagged v3 support
```

Use either an exact basename or a nonempty prefix with one trailing `*`. Profiles cannot overlap. The gateway loads and validates sidecars at startup. A matching profile proposes a binding, and each board still needs separate approval. Unsupported paths and unmatched devices remain passive. No serial command runs during enumeration or inspection. Clients cannot choose a driver, program, port or speed in the commissioning request.

1. Check `candidate.compact.deviceId`, `baud` and `descriptionDigest` against the installed firmware and the line assignment. The `bindingFingerprint` is `local-usb:` followed by the SHA-256 hex digest of the compact ASCII JSON array `[absoluteByIdPath,baud,descriptionDigest]`. When `require_session_tag = true`, confirm `candidate.compact.requireSessionTag` and append the string `"require_session_tag"` as a fourth array member before hashing. Use the reported value in `--fingerprint` or `expectedFingerprint`.
2. After approval, the bridge rechecks the symlink and character device, takes an advisory lock and negotiates a Compact HELLO. It checks the version, nonce, eight-byte description digest prefix, epoch, replay capacity, active capacity and promised stop support. The device appears only after the gateway has loaded its description and any requested grant has committed.
3. A remembered grant follows the same by-id link if the terminal is renumbered. A changed path, description digest, speed or tag requirement suspends the grant after restart. Remove that grant and review the new candidate. An absent terminal is retried with backoff. A conflicting HELLO keeps the device unavailable. A changed link while approval is pending needs a fresh scan and approval.

**Trust limit.** Neither a USB serial number nor the Compact digest proves board identity. Use only operator-owned point-to-point lines and a protected link directory. An advisory lock coordinates cooperating bridges. It cannot exclude arbitrary readers or identify a replacement that presents the same by-id name and firmware layout. If physical continuity is uncertain, detach the link and re-identify the board before reconnecting. Use an authenticated device server when the link is shared or remote.

With `require_session_tag = true`, every connection must negotiate the v3 tag. Rebuild the board with the [current C library](../../../sdk/c/README.md#reject-commands-delayed-across-a-restart) before enabling it. The gateway refuses an older endpoint under this profile. A tag is temporary. Its actual value changes on reconnect and stays out of the approval fingerprint. The [simulator study](README.md#commands-in-transit-during-a-reboot) includes the failure case with older firmware.

Before using a measurement to drive another instrument, check the board's boot counter and the sensor's `readEffect`. Compare the entire observation epoch. A reset can repeat the numeric boot value. If the gateway reports a reset or a history gap, discard the old reading and check the device again. Reconcile a consuming read before asking for another sample. See the [24-device reset trial](README.md#relaying-measurements-through-a-board-reset).

## Follow a network device through the gateway

1. **Declare the endpoint.** The [extension](../../../sdk/python/src/bhms/extensions/discovery.py) accepts a local registry file. Each entry under `servers` has an `id`, `url` and `spkiFingerprint`. Alternatively the server can use `advertise_mdns(instance, host, port, spki_fingerprint)` while its WSS listener is running. The responder answers queries for `_bhms._tcp.local` on configured IPv4 or IPv6 links. Network scanning is disabled by default.
2. **Establish trust independently.** Configure the gateway's `DiscoveryExtension` with a verifying TLS context, an operator-provided token mapping keyed by SPKI fingerprint and the selected discovery source. Attach the extension before starting the gateway. The fingerprint format is `sha256:` followed by 64 lowercase hexadecimal digits. The gateway checks the actual TLS peer's public key. UDP candidates use the responder's IP address, so the test certificate includes the matching IP. Credentials stay local.
3. **Inspect in quarantine.** Call `candidates/scan`, then `candidates/inspect` with the returned `candidateId`. The probe can be inspected without appearing in the agent catalog. Candidate names, manual text and other advertised metadata are untrusted.
4. **Authorize the mount.** A commissioning principal requests `candidates/commission` with the candidate ID, upstream name, trust tier and expected fingerprint. The normal flow asks the operator to confirm against a trusted record. The response is bound to the submitting principal and the exact request, including the endpoint and candidate generation. If the endpoint or requested privileges change, start approval again. The fixture simulates the operator.
5. **Confirm limits.** A `guest-read` mount allows the probe read and refuses reset. Use an independently scoped gateway policy for access to readings, streams, software stop and permitted actions. The other trust tier names alone do not define those permissions. Verify the qualified ID and controller capabilities after commissioning. For the fixture's `meter` namespace the probe is `meter/probe`.
6. **Remove and recover.** `upstreams/remove` takes the `upstreamName` and revokes the startup grant before detaching. The device pin remains recorded. Session-only mounts need a new approval after restart. Rejection blocks an uncommissioned candidate for the current session.

The advertised capability key is `io.bhms/discovery.v1`. All six extension RPCs use the prefix `io.bhms.discovery.v1/`, with a dot before `discovery`. Reading the candidate list, scanning and inspection require read access or `discovery:read`. Commissioning, rejection and removal require administration or `discovery:commission`.

| RPC suffix | Primary input | Expected effect |
| --- | --- | --- |
| `candidates/list` | Empty object | Return known candidates |
| `candidates/scan` | Empty object | Refresh from configured sources |
| `candidates/inspect` | `candidateId` | Read candidate metadata without mounting |
| `candidates/commission` | `candidateId`, `upstreamName`, `trustTier`, optional `expectedFingerprint`, `remember` and `followAddress` | Request approval and mount a pinned server or approved Compact, BLE or SCPI binding |
| `candidates/reject` | `candidateId` | Block an uncommissioned candidate |
| `upstreams/remove` | `upstreamName` | Remove a discovery-managed mount |

## Reconnect approved devices across gateway restarts

The Python gateway accepts an optional [discovery configuration](../../bhms/reference/gateway-config.md). The following template illustrates a single registry entry. The fixture above generates its own real certificate and local configuration. For deployment replace both example fingerprints with the same independently verified SHA-256 SPKI fingerprint. The certificate must cover the endpoint hostname or IP. Store the bearer in the named environment variable or use a local `token_file` in place of `token_env`.

```toml
[gateway]
listen = ["stdio"]
state_dir = "state"

[discovery]
registry = "servers.json"
ca_file = "lab-ca.pem"
enable_udp_mdns = false

[[discovery.credentials]]
spki = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
token_env = "LAB_METER_TOKEN"
```

The companion `servers.json` contains public configuration only.

```json
{"servers": [{
  "id": "bench",
  "url": "wss://meter.local:8765",
  "spkiFingerprint": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
}]}
```

Start the configured gateway with `python3 -m bhms.gateway gateway.toml` from the agent host. Check for `rememberCommission` in the extension capability. Send the following parameters to `io.bhms.discovery.v1/candidates/commission` after inspection.

```json
{
  "candidateId": "bench",
  "upstreamName": "lab",
  "trustTier": "guest-read",
  "expectedFingerprint": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "remember": true
}
```

The operator confirms the displayed identity, namespace, access tier and restart choice. The client repeats the same request with the elicitation response in `_meta`. Changing `remember` after approval invalidates that approval. A committed reply includes `candidate.remembered: true`. Omission defaults to the current session only. Network persistence requires a disk-backed gateway, a bearer credential and a pinned WSS endpoint at the root or `/bhms`. Local callbacks and passive USB records cannot be persisted as network mounts.

The journal stores the public key fingerprint, server name, URL, source, namespace, tier, grant ID and a digest of the approved identity and control contracts. With event support it also records a cursor. The grant omits the token, raw discovery packet and approval response. Keep the state directory private and use the same gateway ID and directory across restarts. The configured credential is looked up by key each time the gateway starts. A missing credential mapping or a changed registry entry suspends the grant. An explicit credential entry pointing to an unset variable or unreadable file is a configuration error. A conflicting static namespace is also a configuration error.

**Check the inventory before granting access.** Inspect and approve as the same operator on the running gateway. Inspection reads all inventory pages. If the server identity, scope set or listed descriptions change before approval, inspect again. Without prior inspection, the first approved connection establishes the baseline. A guest mount refuses requests that consume samples, including fresh transactional property reads. Authorized software stop remains separate.

**After an outage**, the gateway retries with backoff. A fixed WSS grant can reconnect only to its approved URL. Before publishing devices, it checks the TLS peer, server name and epoch, reported principal and scopes, event support, device set and control contracts. For servers with retained events, it also checks for replacements through the live subscription handshake. If the server has no events, the gateway cannot detect a swap behind an otherwise unchanged interface. Review physical continuity independently.

**After a suspension**, check `restoreError` and verify the equipment. A reported replacement, missing event history or an older fixed-address grant saved without the binding requires removal and fresh approval. Keep the existing journal. Remove the old namespace with `upstreams/remove`, inspect and commission the intended peer again. A fresh grant cannot resume old leases or streams, repeat commands or cancel old operations. For a fixed endpoint with matching identity, inventory, scope, tier and complete history, a previous unknown operation may be resolved from a matching final receipt.

The [four-channel experiment](README.md#instrument-replacement-during-a-measurement) shows both gateways handling the same outage. The [TypeScript host](serve_identity_lab.mjs) supplies its own reviewed WSS configuration and assigns a fresh namespace to a replacement.

## Follow an approved server when its network address changes

For a UDP-discovered WSS server, replace the registry entry in the template with the settings below.
Keep the CA and credential mapping. Select local links explicitly. These example values refer to
Linux loopback. Use the [mobility fixture](../../../sdk/python/tests/test_discovery_mobility.py)
to run the simulation with private UDP ports.

```toml
[discovery]
ca_file = "lab-ca.pem"
enable_udp_mdns = true
mdns_ipv4_interfaces = ["127.0.0.1"]
mdns_ipv6_interfaces = ["lo"]
```

IPv4 takes local source addresses, IPv6 takes local interface names. Supply up to 16 distinct
entries per family. If both lists are empty, the gateway uses the default IPv4 route. Setting
only the IPv6 list selects IPv6 alone. On the device server, `advertise_mdns` accepts corresponding
`ipv4_interfaces` and `ipv6_interfaces` options. Link-local IPv6 addresses need a receiving
interface. The URL includes its zone, for example `wss://[fe80::1%25lo]:8765`.

1. **Scan and inspect.** Check `mdnsFamilies` and `followAddress` in the gateway capability.
   Each scan gives each selected link half a second and up to 128 packets. The gateway builds the
   WSS URL from the numeric responder address and advertised service port. The certificate must
   cover each address used. A candidate with `udpMdns: true` can have up to eight routes. Two
   live keys for one unapproved ID cause `identityConflict: true` and block inspection and approval.
2. **Confirm the allowed behavior.** The default keeps the original endpoint fixed. To permit
   rediscovery, use `bhms commission "$CANDIDATE" --as lab --fingerprint "$FINGERPRINT" --tier guest-read --follow-address --remember`
   or send `followAddress: true` on both commissioning requests. The CLI refreshes short-lived
   records during review. Expiry, an identity conflict or a changed endpoint invalidates the challenge.
   `--remember` independently controls restart persistence.
3. **Handle a disconnection.** The gateway tries the verified address first, then looks for the
   same ID and public key on configured links. A new connection must pass TLS and SPKI checks and
   report the same server name, epoch, principal, scopes and device controls. The device server
   needs readable retained events. The gateway checks for replacements since its saved cursor.
   It records the new address before making a remembered mount available, then emits
   `discovery.address_changed`. A restart with scanning disabled still tries that saved address.
4. **Resume work explicitly.** A lost connection invalidates leases that cover the affected device,
   including multi-device leases. Open streams again and acquire fresh leases. Queued commands
   fail before dispatch. Check operations already in flight by their original keys and reconcile
   unknown effects. A reported `device.replaced` or a gap in retained history suspends this grant.
   Inspect the equipment independently, remove the suspended grant and commission it again.
   A mismatched server stays unavailable. Public keys never rotate automatically.

One-shot replies from this responder have a lifetime of at most ten seconds under
[RFC 6762 §6.7](https://www.rfc-editor.org/rfc/rfc6762#section-6.7). The cache uses the shortest
component lifetime, capped at 120 seconds. A zero-lifetime announcement shortens an existing
entry to at most one second so a live responder can renew it, following
[§10.1](https://www.rfc-editor.org/rfc/rfc6762#section-10.1). The gateway checks expiry on scans
and candidate access. An expired advertisement cannot revoke an already approved mount.
Within that half-second scan the gateway can join service (SRV), metadata (TXT) and pointer
(PTR) records from separate replies. It requires the same service name, responder, interface
and scan. A scan retains at most 256 pending services per link. After 200 ms it requests
missing SRV and TXT records for live BHMS pointers, following
[DNS-SD service resolution](https://www.rfc-editor.org/rfc/rfc6763.html#section-5). These
questions use distinct IDs on the configured discovery link. A response must match its
question and advertising peer. The gateway never queries a hostname supplied in the reply.
The single follow-up round has a limit of 32 questions per link and shares the original
128-packet receive budget. Devices that reply late or exceed the limit can require another
scan. An incomplete or ambiguous
pair cannot supply an endpoint. Complete replies with conflicting keys still trigger the
gateway's identity check. A new scan starts with no pending fragments. The gateway does not
continuously monitor LAN traffic.

The gateway can authenticate a server and check reported continuity. A device server must still
detect physical replacement, change the digest and emit `device.replaced` under
[BHMS-DEV-001](../../../spec/bhms/04-devices.md). Silent replacement behind an unchanged server
cannot be ruled out through discovery alone.

## Qualify the adapter

Before exposing an action to an agent, check the description against the device. Record units, range, shared resources, side effects of reads, completion evidence and the behavior on communication loss. Test denied actions, conflicting leases, duplicate keys, stale observations, missing frames and power cuts with the simulator. Compare outcomes with independent readback. When an effect is unknown, reconcile the original operation before attempting another one.

The [audit](README.md) describes the exact limits of the simulator evidence, including the mandatory inspection items still open.
