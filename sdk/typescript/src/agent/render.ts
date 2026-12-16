import { measurementQuality } from "../quality.js";
import { STREAM_EXTENSION } from "../stream-support.js";
import type { BhmsError } from "../errors.js";
import type { BudgetState, DeviceDescription, DeviceStop, DeviceSummary, Observation, Operation, ProgramInfo } from "../generated/types.js";
import { budgetMatches } from "../server/budgets.js";
import type { AgentToolResult } from "./index.js";

const uncertain = "outcome unknown — check before retrying";
const clean = (s: string) => s.replace(/[\x00-\x1f\x7f\s]+/gu, " ").trim();
const cut = (s: string, n: number) => s.length <= n ? s : s.slice(0, Math.max(0, n - 1)).replace(/\s+\S{0,12}$/, "") + "…";
function quote(s: string, available = 62): string {
  const text = clean(s).replaceAll('"', "'");
  const limit = Math.min(60, available - 2);
  if (limit < 1) return "";
  if (text.length <= limit) return '"' + text + '"';
  const prefix = text.slice(0, limit - 1);
  return '"' + (text[limit - 1] === " " ? prefix : prefix.replace(/\S+$/, "")).trimEnd() + '…"';
}
function line(body: string, tail = ""): string {
  const suffix = tail ? " " + clean(tail) : "";
  let head = cut(clean(body), 200 - suffix.length);
  if (head.endsWith("…") && head.split('"').length % 2 === 0) {
    head = head.slice(0, head.lastIndexOf('"')).trimEnd() + "…";
  }
  return head + suffix;
}

export function refusal(error: BhmsError, example?: string): AgentToolResult {
  const reason = quote(error.message);
  const tip = error.hint ? " Next: " + quote(error.hint) : "";
  const result: AgentToolResult = {
    content: [{ type: "text", text: line("Refused: " + error.bhmsCode + " " + reason + tip, error.mayHaveActed ? uncertain : "") }],
    structuredContent: { error: error.toOperationError() }, isError: true,
  };
  if (example) result.content.push({ type: "text", text: "Example: " + example });
  return result;
}

function reading(p: string, obs: Observation): string {
  const value = obs.value;
  const shown = value == null || ["invalid", "unknown"].includes(obs.quality) ? "unusable"
    : typeof value === "string" ? quote(value)
    : typeof value === "object" ? "see data"
    : String(value) + (obs.unit && obs.unit !== "1" ? " " + obs.unit : "");
  const age = obs.ageMs == null ? "age unknown" : String(obs.ageMs) + " ms old";
  return clean(p + "=" + shown + " (" + obs.evidence + ", " + obs.quality + ", " + age + ")");
}

function signature(d: DeviceDescription, budgets: BudgetState[]): string {
  const constraints = budgets.flatMap(b => {
    const covered = Object.keys(d.actions).filter(a => budgetMatches(b, d.deviceId, a));
    if (!covered.length) return [];
    const window = b.windowMs ? " per " + b.windowMs + " ms" : " in total";
    return [clean(["budget", b.id, covered.join(","), b.quantity, b.remaining, b.unit, "left of", b.total, b.unit,
      window, b.resetsAt ? "next frees " + b.resetsAt : ""].join(" "))];
  });
  const actions = Object.entries(d.actions).map(([name, a]) => {
    const required = (a.input as { required?: string[] }).required ?? [];
    const params = Object.entries(a.input.properties ?? {}).map(([k, v]) => {
      const s = v as Record<string, unknown>;
      const bounds = [s.minimum != null ? "min=" + s.minimum : "", s.maximum != null ? "max=" + s.maximum : ""];
      return clean([k + (required.includes(k) ? "" : "?"), s.type, s["x-bhms-unit"], ...bounds].join(" "));
    });
    return clean("action " + name + "(" + params.join(", ") + ") effect=" + a.effect + " repeat=" + a.idempotency
      + " lease=" + a.requiresLease + " cancel=" + a.cancel + " evidence=" + a.completionEvidence + " max=" + a.maxDurationMs + " ms"
      + (a.compact?.checks?.length ? " checks=" + a.compact.checks.map(c =>
        c.property + "=" + (c.argument ?? String(c.equals)) + (c.tolerance == null ? "" : "±" + c.tolerance)).join(",") : "")
      + (a.requiresFresh?.length ? " fresh=" + a.requiresFresh.map(r =>
        (r.deviceId ? r.deviceId + "/" : "") + r.property + "<=" + r.maxAgeMs + "ms").join(",") : ""));
  });
  const props = Object.entries(d.properties).map(([name, p]) => {
    const s = p.schema as Record<string, unknown>;
    return clean(["property", name, s.type, s["x-bhms-unit"], p.evidence, p.readEffect].join(" "));
  });
  const streams: string[] = [];
  const ext = d.extensions?.[STREAM_EXTENSION];
  for (const kind of ["sources", "sinks"]) {
    const channels = ext?.[kind];
    if (!channels || typeof channels !== "object" || Array.isArray(channels)) continue;
    const names = Object.keys(channels).filter(n => /^[a-z][a-z0-9_]{0,63}$/.test(n)).sort();
    if (names.length) streams.push("stream " + kind + ": " + names.slice(0, 8).join(", ") +
      (names.length > 8 ? " (see structured description)" : ""));
  }
  const full = [...actions, ...props, ...streams, "stop: " + d.safety.stop + " (" + d.safety.stopEvidence + ")", ...constraints].join("\n");
  if (full.length <= 1200) return full;
  const short = Object.entries(d.actions).map(([k, a]) => "action " + k + "(" + Object.keys(a.input.properties ?? {}).join(", ") + ")");
  const names = [...short, ...Object.keys(d.properties).map(k => "property " + k), ...streams].join("\n");
  const tail = ["(elided details, see structured description)", ...constraints].join("\n");
  return cut(names, Math.max(0, 1199 - tail.length)) + "\n" + tail;
}

export function present(name: string, args: Record<string, unknown>, data: Record<string, unknown>, budgets: BudgetState[] = [], moreDevices = false): AgentToolResult {
  let summary = name + " result in structured content";
  let block: string | undefined;
  let failed = false;
  if (data.operation) {
    const op = data.operation as Operation;
    failed = ["failed", "rejected", "canceled", "unknown"].includes(op.state);
    const unknown = op.state === "unknown" || op.error?.mayHaveActed;
    const unkeyed = op.keyOrigin === "server" && (name === "bhms_invoke" || name === "bhms_run_program");
    const effect = op.kind === "program" && op.effect === "none" && op.state === "completed"
      ? "action effect none, reads can consume samples" : "effect " + op.effect;
    const quality = op.state === "completed" ? measurementQuality(op.result) : undefined;
    const warning = quality && quality !== "valid" ? quality + " quality, do not use as measurement" : "";
    const suffix = [data.replayed ? "replayed" : "", op.state, effect, warning, op.error?.bhmsCode,
      unknown ? uncertain : "", unkeyed ? "(not retry-safe: no operation_key)" : ""].filter(Boolean).join(" ");
    const cancel = name === "bhms_cancel" && op.cancel ? " cancel " + op.cancel.state : "";
    const detail = !failed && op.state !== "completed" ? " wait with bhms_operation" : "";
    const cause = op.error && ["failed", "rejected"].includes(op.state)
      ? quote(op.error.message, 198 - suffix.length - cancel.length - Math.min(36, op.operationId.length)) : "";
    const outcome = [suffix + cancel + detail, cause].filter(Boolean).join(" ");
    summary = line(op.operationId, outcome);
    if (cause && op.error?.hint) {
      const tip = quote(op.error.hint, 200 - summary.length - 7);
      if (tip && tip !== '"…"') summary += " Next: " + tip;
    }
  } else if (name === "bhms_read") {
    const observations = (data.observations ?? (data.observation ? { [String(args.property)]: data.observation } : {})) as Record<string, Observation>;
    const requested = (args.properties ?? [args.property]) as string[];
    failed = requested.some(p => !Object.hasOwn(observations, p)) || Object.keys(data.errors ?? {}).length > 0;
    const warning = failed ? "Incomplete read. Check for consumed samples before retrying. " : "";
    summary = warning + cut(clean(String(args.device_id)), 40);
    const ordered = Object.entries(observations).sort((a, b) => Number(a[1].quality === "valid") - Number(b[1].quality === "valid"));
    for (const [p, obs] of ordered) {
      const sample = " " + reading(p, obs);
      if (summary.length + sample.length > 188) { summary += " … see data"; break; }
      summary += sample;
    }
  } else if (name === "bhms_candidates") {
    summary = line(String((data.candidates as unknown[]).length) + " of " + data.total +
      " untrusted candidate IDs. Only bhms_find lists mounted devices.");
  } else if (name === "bhms_lease" && args.op === "status") {
    summary = data.active ? "Session lease active." : data.leaseId ?
      "Session lease no longer confirmed. Review outstanding effects before continuing." : "No active session lease.";
  } else if (name === "bhms_find") {
    const devices = data.devices as DeviceSummary[];
    const programs = (data.programs ?? []) as ProgramInfo[];
    const hints = [];
    const counts = [];
    if (data.totalDevices != null) {
      counts.push("0 devices match, " + (moreDevices ? "at least " : "") + data.totalDevices + " devices exist");
      hints.push("bhms_find with no arguments lists everything");
      if (data.totalDevices && args.capability) hints.push("Try text alone without a capability filter");
    } else if (!args.program_cursor || args.cursor) counts.push(devices.length + " devices");
    if (data.programs) counts.push(programs.length + (programs.length === 1 ? " program" : " programs"));
    if (data.nextCursor) hints.push("nextCursor → cursor");
    if (data.nextProgramCursor) hints.push("nextProgramCursor → program_cursor");
    const entries = [...programs.map(p => "program " + quote(p.name)), ...devices.map(d => d.deviceId + " " + quote(d.name))];
    summary = line(counts.join(", ") + ". " + entries.join(", "), hints.join(". "));
  } else if (name === "bhms_describe" && args.program_digest) {
    const info = data.info as ProgramInfo;
    summary = line("Saved program " + quote(info.name) + ", effect " + info.effect + ". Review steps and input before running.");
  } else if (name === "bhms_describe") {
    const d = data.description as DeviceDescription;
    summary = line(d.deviceId + " " + quote(d.name), "signature below");
    block = signature(d, budgets);
  } else if (name === "bhms_manual") {
    const sections = data.sections as { id: string; content?: string }[];
    const live = sections.find(s => s.id === "enforced_constraints")?.content ?? "";
    const actions = [...live.matchAll(/^- `([a-z][a-z0-9_]*)`: effect=/gm)].map(m => quote(m[1]));
    const details = actions.length ? " Actions " + actions.join(", ") : "";
    summary = line("Manual " + sections.map(s => quote(s.id)).join(", ") + details, data.stale ? "stale" : "");
  } else if (name === "bhms_stop") {
    const stops = data.stops as DeviceStop[];
    const reported = new Set(stops.map(s => s.deviceId));
    const requested = new Set((args.device_ids ?? []) as string[]);
    // A target may bring additional stopCoupledWith devices into the reply.
    const incomplete = reported.size !== stops.length || (!args.all && [...requested].some(id => !reported.has(id))) ||
      stops.some(s => s.outcome === "confirmed" && !["reported", "measured"].includes(s.evidence));
    failed = incomplete || !stops.length || stops.some(s => s.outcome !== "confirmed");
    const ordered = [...stops].sort((a, b) => Number(a.outcome === "confirmed") - Number(b.outcome === "confirmed"));
    summary = line(incomplete ? "Incomplete stop response." : "stop: " + ordered.map(s => s.deviceId + " " + s.outcome).join(", "),
      failed ? "check state with bhms_read" : "");
  } else if (args.dry_run) {
    failed = (data.admitted ?? data.wouldAdmit) !== true;
    summary = failed ? "Preview refused" : "Preview admitted";
  }
  const result: AgentToolResult = { content: [{ type: "text", text: summary }], structuredContent: data };
  if (block) result.content.push({ type: "text", text: block });
  if (failed) result.isError = true;
  return result;
}
