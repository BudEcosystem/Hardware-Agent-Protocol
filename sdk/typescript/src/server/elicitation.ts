/**
 * MCP 2.0-aligned Stateless Elicitation & Multi Round-Trip Requests (MRTR) for BHMS v0.4.
 *
 * Preserves BHMS-TRN-001 (servers never send reverse JSON-RPC requests). Instead, a handler returns
 * `resultType: "input_required"` carrying an HMAC-SHA256-signed, expiring `requestState` token.
 */
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { BhmsError } from "../errors.js";
import { SchemaValidator } from "../schema.js";
import { iso, mono } from "./time.js";

export const ELICITATION_META_KEY = "io.bhms.elicitation.v1/response";

const FORBIDDEN_CREDENTIAL_TOKENS = new Set([
  "password", "passwd", "passphrase", "secret", "apikey", "accesstoken", "refreshtoken",
  "authtoken", "bearertoken", "bearer", "token", "privatekey", "clientsecret", "creditcard", "cvv", "ssn",
]);
const FORBIDDEN_CREDENTIAL_SUFFIXES = [
  "password", "passwd", "secret", "apikey", "privatekey", "token",
] as const;
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);
const VALID_ACTIONS = new Set(["accept", "decline", "cancel"]);
const MAX_PENDING_RETAINED = 1024;

function normalizeFieldName(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function checkForbiddenSchema(schema: unknown, path = "schema", depth = 0): void {
  if (!schema || typeof schema !== "object" || depth > 32) return;
  const obj = schema as Record<string, unknown>;
  if (obj.properties && typeof obj.properties === "object" && !Array.isArray(obj.properties)) {
    for (const [k, sub] of Object.entries(obj.properties as Record<string, unknown>)) {
      const norm = normalizeFieldName(k);
      if (FORBIDDEN_CREDENTIAL_TOKENS.has(norm) || FORBIDDEN_CREDENTIAL_SUFFIXES.some((suf) => norm.endsWith(suf))) {
        throw new BhmsError(
          "INVALID_ARGUMENT",
          `form elicitation must not request sensitive credential field ${JSON.stringify(k)}; use mode='url' instead`,
          { field: `${path}.properties.${k}` },
        );
      }
      checkForbiddenSchema(sub, `${path}.properties.${k}`, depth + 1);
    }
  }
  if (obj.items && typeof obj.items === "object") {
    if (Array.isArray(obj.items)) {
      obj.items.forEach((sub, i) => checkForbiddenSchema(sub, `${path}.items[${i}]`, depth + 1));
    } else {
      checkForbiddenSchema(obj.items, `${path}.items`, depth + 1);
    }
  }
  if (obj.additionalProperties && typeof obj.additionalProperties === "object") {
    checkForbiddenSchema(obj.additionalProperties, `${path}.additionalProperties`, depth + 1);
  }
  for (const comb of ["allOf", "anyOf", "oneOf"] as const) {
    const seq = obj[comb];
    if (Array.isArray(seq)) {
      seq.forEach((sub, i) => checkForbiddenSchema(sub, `${path}.${comb}[${i}]`, depth + 1));
    }
  }
  for (const defsKey of ["$defs", "definitions"] as const) {
    const defs = obj[defsKey];
    if (defs && typeof defs === "object" && !Array.isArray(defs)) {
      for (const [dk, dv] of Object.entries(defs as Record<string, unknown>)) {
        checkForbiddenSchema(dv, `${path}.${defsKey}.${dk}`, depth + 1);
      }
    }
  }
}

function validElicitationUrl(url: string | undefined): boolean {
  if (typeof url !== "string" || !url) return false;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  const host = parsed.hostname.toLowerCase();
  if (!host) return false;
  if (parsed.protocol === "https:") return true;
  return parsed.protocol === "http:" && LOOPBACK_HOSTS.has(host);
}

export interface PendingElicitation {
  elicitationId: string;
  mode: "form" | "url";
  prompt: string;
  principalId: string;
  schema?: Record<string, unknown>;
  url?: string;
  expiresMono: number;
  expiresAt: string;
  context: Record<string, unknown>;
  canceled: boolean;
  completed: boolean;
}

export class ElicitationManager {
  private readonly key: Buffer;
  readonly defaultTtlMs: number;
  private readonly pending = new Map<string, PendingElicitation>();

  constructor(options: { secretKey?: Buffer; defaultTtlMs?: number } = {}) {
    this.key = options.secretKey ?? randomBytes(32);
    this.defaultTtlMs = options.defaultTtlMs ?? 120_000;
  }

  get capability(): { modes: string[]; defaultTtlMs: number } {
    return { modes: ["form", "url"], defaultTtlMs: this.defaultTtlMs };
  }

  private sign(payload: Buffer): string {
    const sig = createHmac("sha256", this.key).update(payload).digest();
    return `${payload.toString("base64url")}.${sig.toString("base64url")}`;
  }

  private verify(token: string): Record<string, unknown> {
    const idx = token.lastIndexOf(".");
    if (idx <= 0) throw new BhmsError("INVALID_ARGUMENT", "malformed elicitation requestState", { field: "requestState" });
    const bodyBuf = Buffer.from(token.slice(0, idx), "base64url");
    const gotSig = Buffer.from(token.slice(idx + 1), "base64url");
    const expected = createHmac("sha256", this.key).update(bodyBuf).digest();
    if (gotSig.length !== expected.length || !timingSafeEqual(gotSig, expected)) {
      throw new BhmsError("UNAUTHORIZED", "elicitation requestState signature invalid", { field: "requestState" });
    }
    try {
      return JSON.parse(bodyBuf.toString("utf8")) as Record<string, unknown>;
    } catch {
      throw new BhmsError("INVALID_ARGUMENT", "malformed elicitation requestState payload", { field: "requestState" });
    }
  }

  private prune(): void {
    const now = mono();
    for (const [eid, rec] of this.pending) {
      if (now >= rec.expiresMono) {
        this.pending.delete(eid);
      } else if ((rec.completed || rec.canceled) && this.pending.size > MAX_PENDING_RETAINED) {
        this.pending.delete(eid);
      }
    }
  }

  create(opts: {
    mode: "form" | "url";
    prompt: string;
    principalId: string;
    schema?: Record<string, unknown>;
    requestedSchema?: Record<string, unknown>;
    url?: string;
    ttlMs?: number;
    context?: Record<string, unknown>;
    operationId?: string;
  }): Record<string, unknown> {
    this.prune();
    if (opts.mode !== "form" && opts.mode !== "url") {
      throw new BhmsError("INVALID_ARGUMENT", `unsupported elicitation mode ${JSON.stringify(opts.mode)}`, { field: "mode" });
    }
    const effectiveSchema = opts.schema ?? opts.requestedSchema;
    if (opts.mode === "form") {
      if (!effectiveSchema || typeof effectiveSchema !== "object" || Array.isArray(effectiveSchema)) {
        throw new BhmsError("INVALID_ARGUMENT", "form elicitation requires a JSON Schema", { field: "schema" });
      }
      checkForbiddenSchema(effectiveSchema);
    } else if (!validElicitationUrl(opts.url)) {
      throw new BhmsError("INVALID_ARGUMENT", "url elicitation requires an https:// or loopback http:// URL", { field: "url" });
    }
    if (opts.ttlMs !== undefined && (!Number.isFinite(opts.ttlMs) || opts.ttlMs <= 0)) {
      throw new BhmsError("INVALID_ARGUMENT", "ttlMs must be a positive number", { field: "ttlMs" });
    }
    const ttl = Math.max(1000, Math.floor(opts.ttlMs ?? this.defaultTtlMs));
    const elicitationId = `elicit-${randomBytes(10).toString("hex")}`;
    const now = Date.now();
    const expiresAt = iso(now + ttl);
    const rec: PendingElicitation = {
      elicitationId,
      mode: opts.mode,
      prompt: opts.prompt,
      principalId: opts.principalId,
      schema: effectiveSchema,
      url: opts.url,
      expiresMono: mono() + ttl,
      expiresAt,
      context: { ...(opts.context ?? {}) },
      canceled: false,
      completed: false,
    };
    this.pending.set(elicitationId, rec);
    const requestState = this.sign(Buffer.from(JSON.stringify({ id: elicitationId, eid: elicitationId, principal: opts.principalId, exp: now + ttl }), "utf8"));
    return {
      resultType: "input_required",
      requestState,
      elicitation: {
        elicitationId,
        mode: opts.mode,
        requestState,
        prompt: opts.prompt,
        ...(effectiveSchema ? { schema: effectiveSchema, requestedSchema: effectiveSchema } : {}),
        ...(opts.url ? { url: opts.url } : {}),
        expiresAt,
      },
      ...(opts.operationId ? { operation: { operationId: opts.operationId, state: "awaiting_input", expiresAt } } : {}),
    };
  }

  consume(params: Record<string, unknown>, principalId: string): { elicitation: PendingElicitation; action: "accept" | "decline" | "cancel"; content: Record<string, unknown>; data: Record<string, unknown> } | undefined {
    this.prune();
    const meta = (params._meta ?? {}) as Record<string, unknown>;
    const resp = (meta[ELICITATION_META_KEY] ?? params.elicitationResponse) as Record<string, unknown> | undefined;
    if (!resp || typeof resp !== "object") return undefined;
    const token = resp.requestState;
    if (typeof token !== "string") throw new BhmsError("INVALID_ARGUMENT", "missing requestState in elicitation response", { field: "requestState" });
    const claims = this.verify(token);
    if (claims.principal !== principalId) {
      throw new BhmsError("UNAUTHORIZED", "elicitation requestState belongs to another principal", { field: "requestState" });
    }
    const eid = String(claims.id ?? claims.eid ?? "");
    const rec = this.pending.get(eid);
    if (!rec) throw new BhmsError("STALE", "unknown or expired elicitation", { field: "requestState" });
    if (rec.canceled) throw new BhmsError("STALE", "elicitation was canceled by stop", { field: "requestState" });
    if (rec.completed) throw new BhmsError("STALE", "elicitation requestState has already been consumed", { field: "requestState" });
    if (mono() >= rec.expiresMono) {
      this.pending.delete(rec.elicitationId);
      throw new BhmsError("DEADLINE_EXCEEDED", "elicitation expired before response", { field: "requestState" });
    }
    const rawAction = resp.action ?? "accept";
    if (typeof rawAction !== "string" || !VALID_ACTIONS.has(rawAction)) {
      throw new BhmsError("INVALID_ARGUMENT", `unsupported elicitation action ${JSON.stringify(rawAction)}`, {
        field: "action",
        bound: ["accept", "decline", "cancel"],
      });
    }
    const action = rawAction as "accept" | "decline" | "cancel";
    const rawPayload = Object.hasOwn(resp, "data") ? resp.data : resp.content;
    const content = (rawPayload && typeof rawPayload === "object" && !Array.isArray(rawPayload) ? rawPayload : {}) as Record<string, unknown>;
    if (action === "accept" && rec.mode === "form" && rec.schema) {
      const issues = new SchemaValidator(rec.schema).collect(content);
      if (issues.length > 0) {
        throw new BhmsError("INVALID_ARGUMENT", `elicitation form failed schema validation: ${issues[0].message}`, { field: "elicitationResponse.content" });
      }
    }
    rec.completed = true;
    if (action !== "accept") rec.canceled = true;
    return { elicitation: rec, action, content, data: content };
  }

  /** Immediately cancel pending elicitations when `stop` or shutdown fires (BHMS-ELC-001). */
  cancelAllFor(deviceId?: string): number {
    let count = 0;
    for (const rec of this.pending.values()) {
      if (rec.completed || rec.canceled) continue;
      if (deviceId === undefined || rec.context.deviceId === deviceId) {
        rec.canceled = true;
        count += 1;
      }
    }
    return count;
  }
}
