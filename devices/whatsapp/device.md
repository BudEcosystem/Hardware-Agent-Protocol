---
bhmsManual: device.md/1.0
deviceId: whatsapp
title: "WhatsApp Guardian Alert Dispatcher (whatsapp) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: irreversible
capabilities: [bhms.notify.whatsapp, bhms.notify.alert]
resources: [whatsapp/outbound]
ttlMs: 60000
cacheScope: private
---

# WhatsApp Guardian Alert Dispatcher (`whatsapp`)

## overview
`whatsapp` is a native BHMS v0.4 multi-channel alert dispatcher (mounted on the Guardian Gateway as `notify/whatsapp`). It records every alert durably in a local outbox directory (`alerts/wa-<ms>-<hex>.json` with atomic fsync write) and dispatches text alerts over the highest-priority configured external channel:

1. **Meta WhatsApp Cloud API** (`whatsapp_cloud_api`) when `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, and `WHATSAPP_TO_NUMBER` are set (text body up to 4096 chars).
2. **Twilio WhatsApp** (`twilio_whatsapp`) when `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_WHATSAPP_TO` are set (text body up to 1600 chars).
3. **HTTP Webhook** (`webhook`) when `ALERT_WEBHOOK_URL` is set (`snapshotPath` is stripped from the outbound JSON body).
4. **Local Outbox** (`local_whatsapp_outbox`) when `local_only=True` or no external credentials are configured.

External providers receive **text only**—any `snapshot_path` stays strictly local in the outbox JSON record. A provider HTTP acknowledgement is **not** proof of recipient receipt, and a local outbox record alone never establishes remote delivery.

- **Device Kind:** `native`
- **Capabilities:** `bhms.notify.whatsapp`, `bhms.notify.alert`
- **Exclusive Resources:** `whatsapp/outbound`
- **Events:**
  - `notify.alert_dispatched` (`{alertId, channel, severity, ruleId, message, status?}`): Emitted whenever an alert is recorded/dispatched.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `active_channel` | `string` | `reported` | `none` | Active configured channel (`whatsapp_cloud_api`, `twilio_whatsapp`, `webhook`, or `local_whatsapp_outbox`). |
| `alerts_sent` | `1` (`integer`) | `reported` | `none` | Total alerts dispatched/loaded in this session. |

## startup
1. Inspect `enforced_constraints` via `manuals/read` to verify your scopes and any cumulative alert budgets.
2. Read `active_channel` and `alerts_sent` via `bhms_read` to confirm whether external delivery is configured or running in `local_whatsapp_outbox` mode.
3. No session lease is required (`requiresLease=false` on all actions), though `send_alert` targets resource `whatsapp/outbound`.
4. Before sending an irreversible outbound notification (`send_alert`), verify the underlying physical/visual event first and run `dry_run=true` preflight if verifying schema/policy admission.

## workflows
### Dispatching a Verified Alert
<!-- bhms:block actions=[send_alert] -->
1. Send an alert ONLY after verifying a genuine user-requested event (never spam on unverified false positives or manual test triggers).
2. Supply a deterministic `operation_key` unique to that specific event/trigger so retries cannot create duplicate outbound messages.
3. Call `send_alert(message=..., severity="info"|"warning"|"critical", rule_id=..., snapshot_path=...)`:
   - `message` (`1..2000` chars): concise, factual description of what was verified and any action taken.
   - `severity`: `"info"`, `"warning"` (default), or `"critical"`.
   - `rule_id` (`1..80` chars, default `"general"`): identifies the originating monitoring rule and keys per-rule rate limiting (`min_interval_s`, default `1.0 s`).
   - `snapshot_path` (`0..500` chars, default `""`): optional local capture path stored in the local outbox only (never transmitted to external providers).
4. Inspect the returned `channel` and `status`:
   - External HTTP success returns `channel` (`whatsapp_cloud_api` | `twilio_whatsapp` | `webhook`) and `status="HTTP <code >"`.
   - Local-only mode returns `channel="local_whatsapp_outbox"`, `status="delivered_to_outbox"`.
   - Per-rule rate-limited calls return `channel="local_whatsapp_outbox"`, `status="rate_limited"`.
   - External transport failures return `channel="local_whatsapp_outbox"`, `status="external_outcome_unknown:<ExceptionType>"`.
<!-- /bhms:block -->

### Inspecting Recent Dispatched Alerts
<!-- bhms:block actions=[list_alerts] -->
- Call `list_alerts()` (`effect="none"`, `idempotency="idempotent"`, `maxDurationMs=2000`) to retrieve `{count, alertsJson}` containing the last 20 dispatched alert records before deciding whether an alert has already been sent.
<!-- /bhms:block -->

## troubleshooting
- **`status` starts with `external_outcome_unknown:` (or operation returns `state="unknown"`):** The server fsynced an explicit `external_outcome_unknown` record before calling the external provider, and the provider call failed or timed out after the request may have left the host. **NEVER blindly repeat `send_alert` with a new `operation_key`**—inspect `list_alerts()` and `bhms_operation(operation_key=...)`, and report the uncertain delivery status to the operator.
- **`status == "rate_limited"`:** Another external alert for the same `rule_id` was attempted within `min_interval_s`. Wait for the interval to elapse rather than changing `rule_id` to bypass throttling.
- **`active_channel == "local_whatsapp_outbox"` when remote delivery was expected:** External env vars (`WHATSAPP_*`, `TWILIO_*`, or `ALERT_WEBHOOK_URL`) are missing or the server started with `local_only=True`. Do not claim remote WhatsApp delivery succeeded.
- **`INVALID_ARGUMENT` / `OUT_OF_RANGE`:** Ensure `message` is `1..2000` chars, `severity ∈ {"info", "warning", "critical"}`, `rule_id` is `1..80` chars, and `snapshot_path` is `<= 500` chars.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe`), inspect `list_alerts()`, and check server reachability before retrying with the original `operation_key`.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence="reported"`, `stopMaxDurationMs=1000`, `onDisconnect="unknown"`, `stopLockout=false`).
- **Behavior on `bhms_stop`:** Runs the commissioned no-op `on_stop` hook, cancels any queued/in-flight operations, and revokes any leases. Already-transmitted external WhatsApp/Twilio/webhook messages cannot be recalled because `send_alert` has `effect="irreversible"`.
- **Safe Shutdown:** Verify pending alerts via `list_alerts()` and avoid issuing new `send_alert` calls during shutdown.
