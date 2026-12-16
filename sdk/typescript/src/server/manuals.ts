/**
 * First-class BHMS v0.4 Agent Manuals (`manuals/toc` and `manuals/read`) + `device.md/1.0`.
 *
 * Mirrors Python `bhms.runtime.manuals`:
 * - Layer A (`enforced_constraints`, `source: "machine-synthesized"`): generated live from policy, scopes,
 *   narrowed bounds, remaining budgets, lease requirements, safety/stop, and topology coupling.
 * - Layer B (Authored chapters: `overview`, `startup`, `workflows`, `operating_procedures`,
 *   `troubleshooting`, `shutdown_and_stop`, `recovery_and_rearm`, plus custom chapters): parsed from
 *   Markdown (including standardized `device.md/1.0` with optional YAML front-matter), pinned to
 *   `schemaDigest`, and safely filtered to hide unauthorized actions (BHMS-DEV-010) via block directives
 *   (`<!-- bhms:block actions=[...] -->`) and explicit code/call/snake_case matching without clobbering
 *   ordinary English prose.
 */
import { readFileSync } from "node:fs";
import { BhmsError } from "../errors.js";

export const STANDARD_CHAPTERS = [
  "enforced_constraints",
  "overview",
  "startup",
  "workflows",
  "operating_procedures",
  "troubleshooting",
  "shutdown_and_stop",
  "recovery_and_rearm",
] as const;

export const PROVENANCES = ["operator-commissioned", "vendor-signed", "server-declared"] as const;
export const DEVICE_MD_FORMAT = "device.md/1.0";

export type ManualProvenance = (typeof PROVENANCES)[number];
export type ManualFormat = "device.md/1.0" | "legacy";

export interface ManualSection {
  id: string;
  title: string;
  content: string;
  source: "machine-synthesized" | "authored";
  summary?: string;
  references?: Record<string, string[]>;
}

export interface ManualDocument {
  title: string;
  sections: Record<string, ManualSection>;
  provenance: ManualProvenance;
  pinnedSchemaDigest?: string;
  ttlMs: number;
  cacheScope: string;
  format?: ManualFormat;
  frontmatter?: Record<string, unknown>;
}

const HEADING_RE = /^##\s+(.+?)\s*$/;
const BLOCK_OPEN_RE = /^\s*<!--\s*bhms:block\s+([^>]*?)-->\s*$/;
const BLOCK_CLOSE_RE = /^\s*<!--\s*\/bhms:block\s*-->\s*$/;
const FRONTMATTER_RE = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/;
const VALID_PROVENANCES = new Set<string>(PROVENANCES);
const VALID_CACHE_SCOPES = new Set(["private", "public", "none"]);

function isSafeSectionId(id: string): boolean {
  return Boolean(id) && id !== "__proto__" && id !== "constructor" && id !== "prototype";
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function stripQuotes(val: string): string {
  const s = val.trim();
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    return s.slice(1, -1);
  }
  return s;
}

function slugifyHeading(raw: string): [string, string] {
  const cleaned = raw.trim();
  if (cleaned.includes(" — ") || cleaned.includes(" - ") || cleaned.includes(": ")) {
    const sep = /^([A-Za-z0-9_ .-]+?)\s*(?:—|:|-)\s*(.+)$/.exec(cleaned);
    if (sep) {
      const left = sep[1].trim();
      const right = sep[2].trim();
      const slug = left.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
      if (slug) return [slug, right];
    }
  }
  const slug = cleaned.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "section";
  const title = (cleaned.includes(" ") || /[A-Z]/.test(cleaned))
    ? cleaned
    : slug.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  return [slug, title];
}

function parseFrontmatter(text: string): { meta: Record<string, unknown>; body: string } {
  const m = FRONTMATTER_RE.exec(text);
  if (!m) return { meta: {}, body: text };
  const body = text.slice(m[0].length);
  const meta: Record<string, unknown> = {};
  let currentListKey: string | undefined;
  for (const rawLine of m[1].split(/\r?\n/)) {
    const line = rawLine.replace(/\s+$/, "");
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    if ((line.startsWith("  - ") || line.startsWith("- ")) && currentListKey !== undefined) {
      const val = stripQuotes(line.slice(line.indexOf("- ") + 2));
      const existing = meta[currentListKey];
      if (Array.isArray(existing)) existing.push(val);
      continue;
    }
    currentListKey = undefined;
    const colon = line.indexOf(":");
    if (colon < 0) continue;
    const key = line.slice(0, colon).trim();
    if (!key || key === "__proto__" || key === "constructor" || key === "prototype") continue;
    const valStr = line.slice(colon + 1).trim();
    if (!valStr) {
      meta[key] = [];
      currentListKey = key;
      continue;
    }
    if (valStr.startsWith("[") && valStr.endsWith("]")) {
      const inner = valStr.slice(1, -1).trim();
      meta[key] = inner ? inner.split(",").map((x) => stripQuotes(x)).filter(Boolean) : [];
    } else if (valStr.toLowerCase() === "true" || valStr.toLowerCase() === "false") {
      meta[key] = valStr.toLowerCase() === "true";
    } else if (/^-?\d+$/.test(valStr)) {
      meta[key] = Number(valStr);
    } else {
      meta[key] = stripQuotes(valStr);
    }
  }
  return { meta, body };
}

function estTokens(text: string): number {
  return Math.max(1, Math.floor((text.length + 3) / 4));
}

function firstLineSummary(text: string, limit = 160): string {
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim().replace(/^[-*#>\s]+/, "").trim();
    if (line) return line.length <= limit ? line : `${line.slice(0, limit - 1)}…`;
  }
  return "";
}

function tocEntry(sec: ManualSection): Record<string, unknown> {
  return {
    id: sec.id,
    title: sec.title,
    source: sec.source,
    tokensEst: estTokens(sec.content),
    summary: sec.summary || firstLineSummary(sec.content),
  };
}

export function wireManualSection(sec: ManualSection): Record<string, unknown> {
  const out: Record<string, unknown> = {
    id: sec.id,
    title: sec.title,
    source: sec.source,
    tokensEst: estTokens(sec.content),
    content: sec.content,
  };
  if (sec.references && Object.keys(sec.references).length > 0) {
    const filtered = Object.fromEntries(Object.entries(sec.references).filter(([, v]) => v.length > 0));
    if (Object.keys(filtered).length > 0) out.references = filtered;
  }
  return out;
}

export function parseManualMarkdown(
  text: string,
  opts: { title?: string; defaultTitle?: string; provenance?: ManualProvenance; pinnedSchemaDigest?: string; ttlMs?: number; cacheScope?: string } = {},
): ManualDocument {
  const { meta: fm, body: bodyText } = parseFrontmatter(text);
  const rawFmt = typeof fm.bhmsManual === "string" ? fm.bhmsManual : undefined;
  const format: ManualFormat | undefined = rawFmt === DEVICE_MD_FORMAT || rawFmt === "legacy" ? rawFmt : undefined;
  const fmTitle = typeof fm.title === "string" && fm.title.trim() ? fm.title.trim() : undefined;
  let docTitle = opts.title ?? fmTitle ?? opts.defaultTitle ?? "BHMS Agent Manual";
  const hasExplicitTitle = Boolean(opts.title || fmTitle);
  const effProv: ManualProvenance = typeof fm.provenance === "string" && VALID_PROVENANCES.has(fm.provenance)
    ? (fm.provenance as ManualProvenance)
    : (opts.provenance ?? "operator-commissioned");
  const effPin = opts.pinnedSchemaDigest
    ?? (typeof fm.pinnedSchemaDigest === "string" && fm.pinnedSchemaDigest ? fm.pinnedSchemaDigest : undefined);
  const effTtl = opts.ttlMs
    ?? (typeof fm.ttlMs === "number" && Number.isInteger(fm.ttlMs) && fm.ttlMs > 0 ? fm.ttlMs : 60_000);
  const effScope = opts.cacheScope
    ?? (typeof fm.cacheScope === "string" && VALID_CACHE_SCOPES.has(fm.cacheScope) ? fm.cacheScope : "private");

  const sections: Record<string, ManualSection> = Object.create(null) as Record<string, ManualSection>;
  let curId: string | undefined;
  let curTitle = "";
  let buf: string[] = [];

  const flush = (): void => {
    if (!curId || !isSafeSectionId(curId)) return;
    sections[curId] = {
      id: curId,
      title: curTitle || curId.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      content: buf.join("\n").trim(),
      source: "authored",
    };
  };

  let inFence = false;
  for (const line of bodyText.split(/\r?\n/)) {
    const stripped = line.trim();
    if (stripped.startsWith("```")) inFence = !inFence;
    if (!inFence && line.startsWith("# ") && !hasExplicitTitle && !curId) {
      docTitle = line.slice(2).trim();
      continue;
    }
    const m = !inFence ? HEADING_RE.exec(stripped) : null;
    if (m) {
      flush();
      const [slug, title] = slugifyHeading(m[1]);
      curId = slug;
      curTitle = title;
      buf = [];
    } else if (curId) {
      buf.push(line);
    } else if (stripped) {
      curId = "overview";
      curTitle = "System Overview";
      buf = [line];
    }
  }
  flush();
  return {
    title: docTitle,
    sections,
    provenance: effProv,
    pinnedSchemaDigest: effPin,
    ttlMs: effTtl,
    cacheScope: effScope,
    ...(format ? { format } : {}),
    ...(Object.keys(fm).length > 0 ? { frontmatter: fm } : {}),
  };
}

export function loadManualFile(path: string, opts: { provenance?: ManualProvenance; pinnedSchemaDigest?: string } = {}): ManualDocument {
  return parseManualMarkdown(readFileSync(path, "utf8"), opts);
}

export interface ManualSynthContext {
  principalId?: string;
  scopes?: readonly string[];
  budgets?: Array<Record<string, unknown>>;
  topology?: Record<string, unknown>;
  allActionNames?: ReadonlySet<string>;
}

export function synthesizeDeviceConstraints(description: Record<string, unknown>, ctx: ManualSynthContext = {}): ManualSection {
  const did = String(description.deviceId ?? "<device>");
  const lines: string[] = [
    `Target: \`${did}\` (kind=${String(description.deviceKind ?? "native")}, digest=${String(description.digest ?? "n/a")})`,
  ];
  if (ctx.principalId) {
    lines.push(`Caller principal: \`${ctx.principalId}\`; scopes: ${(ctx.scopes ?? []).join(", ") || "none"}`);
  }
  const resources = (description.resources as string[] | undefined) ?? [];
  if (resources.length > 0) lines.push(`Exclusive resources: ${resources.join(", ")}`);

  const actions = (description.actions as Record<string, Record<string, unknown>> | undefined) ?? {};
  const actionKeys = Object.keys(actions).sort();
  if (actionKeys.length > 0) {
    lines.push("Allowed actions & enforced bounds:");
    for (const aname of actionKeys) {
      const aspec = actions[aname];
      const eff = String(aspec.effect ?? "none");
      const lease = aspec.requiresLease ? "lease=REQUIRED" : "lease=optional";
      const maxD = String(aspec.maxDurationMs ?? "?");
      const onLl = String(aspec.onLeaseLoss ?? "finish");
      const boundsDesc: string[] = [];
      const props = ((aspec.input as Record<string, unknown> | undefined)?.properties as Record<string, Record<string, unknown>> | undefined) ?? {};
      for (const [pname, pschema] of Object.entries(props)) {
        const unit = typeof pschema["x-bhms-unit"] === "string" ? pschema["x-bhms-unit"] : "";
        const frame = typeof pschema["x-bhms-frame"] === "string" ? pschema["x-bhms-frame"] : "";
        const parts: string[] = [];
        if (pschema.minimum !== undefined || pschema.maximum !== undefined || pschema.exclusiveMinimum !== undefined || pschema.exclusiveMaximum !== undefined) {
          const lBr = pschema.exclusiveMinimum !== undefined ? "(" : "[";
          const lVal = pschema.exclusiveMinimum ?? pschema.minimum ?? "";
          const rBr = pschema.exclusiveMaximum !== undefined ? ")" : "]";
          const rVal = pschema.exclusiveMaximum ?? pschema.maximum ?? "";
          parts.push(`${lBr}${lVal}..${rVal}${rBr}`);
        }
        if (pschema.multipleOf !== undefined) parts.push(`step=${String(pschema.multipleOf)}`);
        if (Array.isArray(pschema.enum)) {
          const extra = pschema.enum.length > 6 ? ` (+${pschema.enum.length - 6} more)` : "";
          parts.push(`enum=${JSON.stringify(pschema.enum.slice(0, 6))}${extra}`);
        }
        if (unit) parts.push(`unit=${unit}`);
        if (frame) parts.push(`frame=${frame}`);
        if (parts.length > 0) boundsDesc.push(`${pname}: ${parts.join(" ")}`);
      }
      const reqFresh = (aspec.requiresFresh as Array<{ deviceId?: string; property: string; maxAgeMs: number }> | undefined) ?? [];
      const freshTxt = reqFresh.length > 0
        ? `; requiresFresh=${reqFresh.map((r) => `${r.deviceId ? `${r.deviceId}/` : ""}${r.property}<=${r.maxAgeMs}ms`).join(", ")}`
        : "";
      lines.push(`- \`${aname}\`: effect=${eff}, ${lease}, maxDuration=${maxD}ms, onLeaseLoss=${onLl}${boundsDesc.length ? `, bounds=(${boundsDesc.join("; ")})` : ""}${freshTxt}`);
    }
  } else {
    lines.push("Allowed native actions: none (passive/read-only or mediated device).");
  }

  if (ctx.budgets && ctx.budgets.length > 0) {
    lines.push("Active cumulative budgets:");
    for (const b of ctx.budgets) {
      lines.push(`- \`${String(b.id ?? "?")}\` on \`${String(b.action ?? "*")}\` (${String(b.quantity ?? "")}): ${String(b.remaining)} ${String(b.unit ?? "")} remaining of ${String(b.total)} ${String(b.unit ?? "")}`);
    }
  }

  const safety = (description.safety as Record<string, unknown> | undefined) ?? {};
  lines.push(
    `Safety/Stop: stop=${String(safety.stop ?? "unsupported")} (evidence=${String(safety.stopEvidence ?? "none")}, maxDuration=${String(safety.stopMaxDurationMs ?? "n/a")}ms); onDisconnect=${String(safety.onDisconnect ?? "unknown")}.`,
  );
  const topo = ctx.topology ?? (description.topology as Record<string, unknown> | undefined);
  if (topo) {
    for (const edge of ["exclusiveWith", "partOf", "operates", "operatedBy", "observes", "stopCoupledWith"]) {
      if (topo[edge]) lines.push(`Topology \`${edge}\`: ${JSON.stringify(topo[edge])}`);
    }
  }
  const mediation = description.mediation as Record<string, unknown> | undefined;
  if (mediation) {
    if (Array.isArray(mediation.operatedBy)) {
      lines.push(`Mediated/operated by: ${mediation.operatedBy.map((o) => String((o as Record<string, unknown>).deviceId ?? o)).join(", ")}`);
    }
    if (Array.isArray(mediation.observedBy)) {
      lines.push(`Observed/verified by: ${mediation.observedBy.map((o) => String((o as Record<string, unknown>).deviceId ?? o)).join(", ")}`);
    }
  }
  return {
    id: "enforced_constraints",
    title: "Enforced Policy, Bounds & Safety Constraints (Live)",
    content: lines.join("\n"),
    source: "machine-synthesized",
    summary: "Authoritative live scopes, narrowed bounds, remaining budgets, leases, and safety coupling.",
  };
}

function synthesizeAutoChapters(description: Record<string, unknown>): Record<string, ManualSection> {
  const did = String(description.deviceId ?? "<device>");
  const name = String(description.name ?? did);
  const props = Object.keys((description.properties as Record<string, unknown> | undefined) ?? {}).sort();
  const acts = Object.keys((description.actions as Record<string, unknown> | undefined) ?? {}).sort();
  const safety = (description.safety as Record<string, unknown> | undefined) ?? {};
  const caps = (description.capabilities as string[] | undefined) ?? [];

  return {
    overview: {
      id: "overview",
      title: "System Overview",
      source: "machine-synthesized",
      content: [
        `${name} (\`${did}\`): ${String(description.description ?? "BHMS hardware device.")}`,
        `Capabilities: ${caps.join(", ") || "none"}.`,
        `Properties (${props.length}): ${props.join(", ") || "none"}.`,
        `Actions (${acts.length}): ${acts.join(", ") || "none"}.`,
      ].join("\n"),
    },
    shutdown_and_stop: {
      id: "shutdown_and_stop",
      title: "Shutdown & Stop Behavior",
      source: "machine-synthesized",
      content: [
        `Calling \`stop\` on \`${did}\`: stop=${String(safety.stop ?? "unsupported")} (evidence=${String(safety.stopEvidence ?? "none")}, onDisconnect=${String(safety.onDisconnect ?? "unknown")}).`,
        String(safety.summary ?? "Use bhms_stop immediately on unexpected physical behavior, then inspect state via bhms_read."),
      ].join("\n"),
    },
  };
}

/**
 * Filter authored blocks and explicit action references mentioning unauthorized actions without
 * clobbering ordinary English words like `move` or `stop` (BHMS-DEV-010).
 */
export function filterSectionForScope(
  section: ManualSection,
  allowedActions: ReadonlySet<string>,
  allActions?: ReadonlySet<string>,
): ManualSection {
  if (section.source === "machine-synthesized" || !allActions) return section;
  const forbidden = new Set([...allActions].filter((a) => !allowedActions.has(a)));
  if (forbidden.size === 0) return section;
  // Match explicit code/call syntax (backticked action, action(...), /action), or snake_case identifier names.
  const callPatterns = [...forbidden].map((act) => {
    const e = escapeRegExp(act);
    return new RegExp(
      `(?:\`${e}(?:\\([^\`]*\\))?\`|\\b${e}\\s*\\(|/${e}\\b${act.includes("_") ? `|\\b${e}\\b` : ""})`,
    );
  });
  const kept: string[] = [];
  let skipBlock = false;
  for (const line of section.content.split(/\r?\n/)) {
    const openMatch = BLOCK_OPEN_RE.exec(line);
    if (openMatch) {
      const attrs = openMatch[1];
      const actsMatch = /actions\s*=\s*\[([^\]]*)\]/.exec(attrs);
      if (actsMatch) {
        const req = actsMatch[1].split(",").map((a) => stripQuotes(a)).filter(Boolean);
        if (req.some((a) => forbidden.has(a))) skipBlock = true;
      }
      continue;
    }
    if (BLOCK_CLOSE_RE.test(line)) {
      skipBlock = false;
      continue;
    }
    if (skipBlock) continue;
    if (callPatterns.some((re) => re.test(line))) continue;
    kept.push(line);
  }
  const refs = section.references ? { ...section.references } : undefined;
  if (refs?.actions) refs.actions = refs.actions.filter((a) => allowedActions.has(a));
  return { ...section, content: kept.join("\n").trim(), references: refs };
}

/** Render a starter standardized `device.md/1.0` Agent Manual from a `DeviceDescription`. */
export function renderDeviceMd(description: Record<string, unknown>): string {
  const did = String(description.deviceId ?? "device");
  const name = String(description.name ?? did);
  const schemaDig = String(description.schemaDigest ?? description.digest ?? "");
  const caps = (description.capabilities as string[] | undefined) ?? [];
  const resources = (description.resources as string[] | undefined) ?? [];
  const safety = (description.safety as Record<string, unknown> | undefined) ?? {};
  const props = (description.properties as Record<string, Record<string, unknown>> | undefined) ?? {};
  const acts = (description.actions as Record<string, Record<string, unknown>> | undefined) ?? {};
  const hasHazard = Object.values(acts).some((a) => a.effect === "hazardous");
  const safetyTier = hasHazard ? "hazardous" : Object.keys(acts).length > 0 ? "actuated" : "sensor";

  const lines: string[] = [
    "---",
    `bhmsManual: ${DEVICE_MD_FORMAT}`,
    `deviceId: ${did}`,
    `title: "${name} — Agent Operator Manual"`,
    "provenance: operator-commissioned",
  ];
  if (schemaDig) lines.push(`pinnedSchemaDigest: ${schemaDig}`);
  lines.push(
    `safetyTier: ${safetyTier}`,
    `capabilities: [${caps.join(", ")}]`,
    `resources: [${resources.join(", ")}]`,
    "---",
    "",
    `# ${name} (\`${did}\`)`,
    "",
    "## overview",
    String(description.description || `BHMS device \`${did}\`.`),
    "",
    `- **Device Kind:** \`${String(description.deviceKind ?? "native")}\``,
    `- **Capabilities:** ${caps.map((c) => `\`${c}\``).join(", ") || "none"}`,
    `- **Exclusive Resources:** ${resources.map((r) => `\`${r}\``).join(", ") || "none"}`,
    "",
    "### Properties",
  );
  const propKeys = Object.keys(props).sort();
  if (propKeys.length > 0) {
    for (const pname of propKeys) {
      const pspec = props[pname];
      const unit = String((pspec.schema as Record<string, unknown> | undefined)?.["x-bhms-unit"] ?? "");
      lines.push(`- \`${pname}\`${unit ? ` (\`${unit}\`)` : ""}: evidence=\`${String(pspec.evidence ?? "reported")}\`, readEffect=\`${String(pspec.readEffect ?? "none")}\` — ${String(pspec.description ?? "")}`);
    }
  } else {
    lines.push("- None.");
  }

  lines.push("", "## startup", "1. Verify device reachability and read baseline properties with `bhms_read`.");
  if (Object.values(acts).some((a) => a.requiresLease)) {
    lines.push(`2. Acquire a lease on \`${resources.join(", ")}\` before calling leased actions.`);
  }
  lines.push("3. Confirm `enforced_constraints` matches your operational envelope before actuating.");

  lines.push("", "## workflows");
  const actKeys = Object.keys(acts).sort();
  if (actKeys.length > 0) {
    for (const aname of actKeys) {
      const aspec = acts[aname];
      lines.push(`<!-- bhms:block actions=[${aname}] -->`);
      lines.push(`- **\`${aname}\`** (\`effect=${String(aspec.effect)}\`, \`idempotency=${String(aspec.idempotency)}\`, \`requiresLease=${String(aspec.requiresLease)}\`, \`maxDurationMs=${String(aspec.maxDurationMs)}\`): ${String(aspec.description ?? "")}`);
      lines.push("<!-- /bhms:block -->");
    }
  } else {
    lines.push("- Read-only device: inspect properties via `bhms_read` or subscribe via `subscriptions/listen`.");
  }

  lines.push(
    "",
    "## troubleshooting",
    "- `STALE`: re-describe the device (`bhms_describe`) or re-read required fresh properties before retrying.",
    "- `LEASE_CONFLICT` / `LEASE_REQUIRED`: check active leases, wait or acquire the required resources cleanly.",
    "- `unknown` operation outcome: inspect hardware properties via `bhms_read` and reconcile before repeating any non-idempotent command.",
    "",
    "## shutdown_and_stop",
    `- **Stop Support:** \`${String(safety.stop ?? "unsupported")}\` (evidence=\`${String(safety.stopEvidence ?? "none")}\`, maxDurationMs=\`${String(safety.stopMaxDurationMs ?? "n/a")}\`)`,
    `- **On Disconnect:** \`${String(safety.onDisconnect ?? "unknown")}\``,
    `- **Stop Lockout:** \`${String(Boolean(safety.stopLockout))}\``,
    `- **Summary:** ${String(safety.summary ?? "Call bhms_stop immediately on abnormal physical behavior.")}`,
    "",
  );
  return lines.join("\n");
}

/** Validate a `device.md/1.0` document and return a list of issues (empty array means valid). */
export function validateDeviceMd(text: string, description?: Record<string, unknown>): string[] {
  const issues: string[] = [];
  const doc = parseManualMarkdown(text);
  if (doc.format !== DEVICE_MD_FORMAT) issues.push(`frontmatter missing 'bhmsManual: ${DEVICE_MD_FORMAT}'`);
  const fm = doc.frontmatter ?? {};
  if (!fm.deviceId) issues.push("frontmatter missing 'deviceId'");
  for (const reqSec of ["overview", "startup", "workflows", "troubleshooting", "shutdown_and_stop"]) {
    if (!Object.hasOwn(doc.sections, reqSec) || !doc.sections[reqSec].content.trim()) {
      issues.push(`missing or empty required section '## ${reqSec}'`);
    }
  }
  if (description) {
    if (fm.deviceId !== description.deviceId) {
      issues.push(`deviceId mismatch: manual has ${JSON.stringify(fm.deviceId)}, device has ${JSON.stringify(description.deviceId)}`);
    }
    const curSchema = String(description.schemaDigest ?? description.digest ?? "");
    if (doc.pinnedSchemaDigest && curSchema && doc.pinnedSchemaDigest !== curSchema) {
      issues.push(`pinnedSchemaDigest ${doc.pinnedSchemaDigest} does not match current ${curSchema}`);
    }
  }
  return issues;
}

export class ManualStore {
  private serverManual?: ManualDocument;
  private readonly deviceManuals = new Map<string, ManualDocument>();

  constructor(readonly serverName = "bhms") {}

  setServerManual(manual: ManualDocument | string): void {
    this.serverManual = typeof manual === "string"
      ? parseManualMarkdown(manual, { defaultTitle: `${this.serverName} — Agent Manual` })
      : manual;
  }

  setDeviceManual(deviceId: string, manual: ManualDocument | string, opts: { provenance?: ManualProvenance; pinnedSchemaDigest?: string } = {}): void {
    this.deviceManuals.set(
      deviceId,
      typeof manual === "string"
        ? parseManualMarkdown(manual, { defaultTitle: `${deviceId} — Agent Manual`, ...opts })
        : manual,
    );
  }

  getDeviceManual(deviceId: string): ManualDocument | undefined {
    return this.deviceManuals.get(deviceId);
  }

  private pinnedToFor(description: Record<string, unknown>): Record<string, unknown> | undefined {
    const pinnedTo: Record<string, unknown> = {};
    if (description.schemaDigest || description.digest) pinnedTo.schemaDigest = description.schemaDigest ?? description.digest;
    if (description.effectiveDigest || description.digest) pinnedTo.effectiveDigest = description.effectiveDigest ?? description.digest;
    return Object.keys(pinnedTo).length > 0 ? pinnedTo : undefined;
  }

  private buildDeviceSections(description: Record<string, unknown>, ctx: ManualSynthContext): { doc: ManualDocument; sections: Record<string, ManualSection>; stale: boolean } {
    const did = String(description.deviceId);
    const authored = this.deviceManuals.get(did);
    const live = synthesizeDeviceConstraints(description, ctx);
    const auto = synthesizeAutoChapters(description);
    const sections: Record<string, ManualSection> = Object.create(null) as Record<string, ManualSection>;
    sections.enforced_constraints = live;
    const allowed = new Set(Object.keys((description.actions as Record<string, unknown> | undefined) ?? {}));
    let stale = false;
    if (authored) {
      const curSchema = String(description.schemaDigest ?? description.digest ?? "");
      if (authored.pinnedSchemaDigest && curSchema && authored.pinnedSchemaDigest !== curSchema) stale = true;
      for (const [sid, sec] of Object.entries(authored.sections)) {
        if (sid === "enforced_constraints" || !isSafeSectionId(sid)) continue;
        sections[sid] = filterSectionForScope(sec, allowed, ctx.allActionNames);
      }
      for (const [sid, sec] of Object.entries(auto)) {
        if (!Object.hasOwn(sections, sid)) sections[sid] = sec;
      }
      return { doc: authored, sections, stale };
    }
    for (const [sid, sec] of Object.entries(auto)) sections[sid] = sec;
    return {
      doc: { title: `${String(description.name ?? did)} — Agent Manual`, sections, provenance: "operator-commissioned", ttlMs: 60_000, cacheScope: "private" },
      sections,
      stale: false,
    };
  }

  private orderSections(sections: Record<string, ManualSection>): ManualSection[] {
    const out: ManualSection[] = [];
    const seen = new Set<string>();
    for (const k of STANDARD_CHAPTERS) {
      if (Object.hasOwn(sections, k)) { out.push(sections[k]); seen.add(k); }
    }
    for (const [k, s] of Object.entries(sections)) {
      if (!seen.has(k)) out.push(s);
    }
    return out;
  }

  tocDevice(description: Record<string, unknown>, ctx: ManualSynthContext = {}): Record<string, unknown> {
    const { doc, sections, stale } = this.buildDeviceSections(description, ctx);
    const pinnedTo = this.pinnedToFor(description);
    return {
      target: { scope: "device", deviceId: description.deviceId },
      title: doc.title,
      provenance: doc.provenance,
      ...(pinnedTo ? { pinnedTo } : {}),
      stale,
      ttlMs: doc.ttlMs,
      cacheScope: doc.cacheScope,
      ...(doc.format ? { format: doc.format } : {}),
      sections: this.orderSections(sections).map(tocEntry),
    };
  }

  readDevice(description: Record<string, unknown>, sectionIds: string[], ctx: ManualSynthContext = {}): Record<string, unknown> {
    const { doc, sections, stale } = this.buildDeviceSections(description, ctx);
    const missing = sectionIds.filter((s) => !Object.hasOwn(sections, s));
    if (missing.length > 0) {
      throw new BhmsError("INVALID_ARGUMENT", `unknown manual section(s): ${missing.join(", ")}`, {
        field: "sections", bound: Object.keys(sections).sort(), hint: `call manuals/toc to list available sections: ${Object.keys(sections).sort().join(", ")}`,
      });
    }
    const pinnedTo = this.pinnedToFor(description);
    return {
      target: { scope: "device", deviceId: description.deviceId },
      title: doc.title,
      provenance: doc.provenance,
      ...(pinnedTo ? { pinnedTo } : {}),
      stale,
      ttlMs: doc.ttlMs,
      cacheScope: doc.cacheScope,
      ...(doc.format ? { format: doc.format } : {}),
      sections: sectionIds.map((id) => wireManualSection(sections[id])),
    };
  }

  private buildServerSections(devices: Array<Record<string, unknown>>, ctx: ManualSynthContext & { instructions?: string }): { doc: ManualDocument; sections: Record<string, ManualSection> } {
    const lines = [`Server/System: \`${this.serverName}\` exposing ${devices.length} visible device(s).`];
    if (ctx.principalId) lines.push(`Caller principal: \`${ctx.principalId}\`; scopes: ${(ctx.scopes ?? []).join(", ") || "none"}`);
    for (const d of devices.slice(0, 40)) {
      lines.push(`- \`${String(d.deviceId ?? "?")}\` (${String(d.deviceKind ?? "native")}, ${String(d.status ?? "unknown")}): ${String(d.name ?? d.deviceId ?? "?")}`);
    }
    if (devices.length > 40) {
      lines.push(`... and ${devices.length - 40} more visible device(s) (use devices/list or bhms_find to browse all).`);
    }
    if (ctx.budgets && ctx.budgets.length > 0) {
      lines.push("Principal cumulative budgets:");
      for (const b of ctx.budgets) lines.push(`- \`${String(b.id ?? "?")}\` on \`${String(b.action ?? "*")}\`: ${String(b.remaining)} / ${String(b.total)} ${String(b.unit ?? "")}`);
    }
    if (ctx.topology) {
      for (const edge of ["exclusiveWith", "operates", "observes", "stopCoupledWith"]) {
        if (ctx.topology[edge]) lines.push(`System topology \`${edge}\`: ${JSON.stringify(ctx.topology[edge])}`);
      }
    }
    const sections: Record<string, ManualSection> = Object.create(null) as Record<string, ManualSection>;
    sections.enforced_constraints = {
      id: "enforced_constraints",
      title: "System Policy, Visible Devices & Coupling (Live)",
      content: lines.join("\n"),
      source: "machine-synthesized",
      summary: "Live system-wide principal scopes, visible devices, budgets, and physical coupling.",
    };
    if (this.serverManual) {
      for (const [sid, sec] of Object.entries(this.serverManual.sections)) {
        if (sid !== "enforced_constraints" && isSafeSectionId(sid)) sections[sid] = sec;
      }
      return { doc: this.serverManual, sections };
    }
    sections.overview = {
      id: "overview",
      title: "System Overview",
      source: "machine-synthesized",
      content: ctx.instructions || `BHMS system \`${this.serverName}\` serving ${devices.length} device(s). Call manuals/toc with deviceId for device-specific procedures.`,
    };
    return {
      doc: { title: `${this.serverName} — System Agent Manual`, sections, provenance: "operator-commissioned", ttlMs: 60_000, cacheScope: "private" },
      sections,
    };
  }

  tocServer(devices: Array<Record<string, unknown>>, ctx: ManualSynthContext & { instructions?: string } = {}): Record<string, unknown> {
    const { doc, sections } = this.buildServerSections(devices, ctx);
    return {
      target: { scope: "server", serverName: this.serverName },
      title: doc.title,
      provenance: doc.provenance,
      stale: false,
      ttlMs: doc.ttlMs,
      cacheScope: doc.cacheScope,
      ...(doc.format ? { format: doc.format } : {}),
      sections: this.orderSections(sections).map(tocEntry),
    };
  }

  readServer(devices: Array<Record<string, unknown>>, sectionIds: string[], ctx: ManualSynthContext & { instructions?: string } = {}): Record<string, unknown> {
    const { doc, sections } = this.buildServerSections(devices, ctx);
    const missing = sectionIds.filter((s) => !Object.hasOwn(sections, s));
    if (missing.length > 0) {
      throw new BhmsError("INVALID_ARGUMENT", `unknown manual section(s): ${missing.join(", ")}`, {
        field: "sections", bound: Object.keys(sections).sort(), hint: `call manuals/toc to list sections: ${Object.keys(sections).sort().join(", ")}`,
      });
    }
    return {
      target: { scope: "server", serverName: this.serverName },
      title: doc.title,
      provenance: doc.provenance,
      stale: false,
      ttlMs: doc.ttlMs,
      cacheScope: doc.cacheScope,
      ...(doc.format ? { format: doc.format } : {}),
      sections: sectionIds.map((id) => wireManualSection(sections[id])),
    };
  }
}
