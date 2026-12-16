/**
 * BHMS v0.4 Agent Bridge (`@bhms/sdk/agent`):
 * - 8 spec-aligned core tools (`BHMS-AGT-001`): `bhms_find`, `bhms_describe`, `bhms_read`, `bhms_invoke`,
 *   `bhms_operation`, `bhms_cancel`, `bhms_stop`, `bhms_run_program`
 * - Opt-in `bhms_lease` (`sessionLeaseTool: true`) and opt-in `bhms_manual` (`manualTool: true`)
 * - Multimodal ImageContent projection + OpenAI & Anthropic tool format adapters
 * - Backward-compatible callTool aliases for v0.3 names (`bhms_invoke_action`, `bhms_list_devices`, etc.)
 */
import { Client } from "../client.js";
import { CAPTURE_TOOL, captureFrame } from "./capture.js";
import { CATALOG_METHOD, catalogPage, supportsCatalogSearch } from "../catalog-search.js";
import { SEARCH_METHOD, searchPage, supportsSearch } from "../registry.js";
import { digest } from "../canonical.js";
import { intentDigest } from "../server/executor.js";
import { OperationJournal, verifyReceipt } from "./journal.js";
import type { Reservation } from "./journal-worker.js";
export { OperationJournal } from "./journal.js";
import { BhmsError } from "../errors.js";
import { checkChallenge } from "../observationChallenge.js";
import { CORE_TOOLS, PROGRAM_GRAMMAR } from "../generated/agent.js";
import type { DeviceDescription, DiscoverResult, Operation } from "../generated/types.js";
import { admitArguments } from "../server/validation.js";
import { checkTool, exampleArguments } from "./preflight.js";
import { AgentLeases, sameOperation } from "./leases.js";
import { present, refusal } from "./render.js";
import { CANDIDATE_TOOL, DISCOVERY_KEY, listCandidates } from "./discovery.js";
import { textScore, wordScore } from "../server/server.js";
import type { DevicesListResult, ProgramsGetResult, ProgramsListResult } from "../generated/types.js";
import { validateDef } from "../schema.js";

export interface AgentToolSpec {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
}

export interface AgentToolContentText {
  type: "text";
  text: string;
}

export interface AgentToolContentImage {
  type: "image";
  data: string;
  mimeType: string;
}

export type AgentToolContent = AgentToolContentText | AgentToolContentImage;

export interface AgentToolResult {
  content: AgentToolContent[];
  structuredContent?: Record<string, unknown>;
  isError?: boolean;
}

export interface AgentBridgeOptions {
  /** Reserve caller-supplied keys before dispatch. Repeated keys use read-only lookup. */
  operationJournal?: OperationJournal;
  /** Enable `bhms_lease` for acquire, renew, release, status, delegate and list. Disabled by default. */
  sessionLeaseTool?: boolean;
  /** Opt in to candidate discovery on gateways advertising io.bhms/discovery.v1. */
  discoveryTool?: boolean;
  /** Enable one-frame capture on a connected client with inline stream delivery. */
  streamTools?: boolean;
  /** Opt-in: expose `bhms_manual` Agent Manual TOC/chapter reader tool (false by default). */
  manualTool?: boolean;
  /** Maximum total image bytes projected per result (default 5 MiB). Set zero to disable blob lookups. */
  imageProjectionMaxBytes?: number;
  /** Maximum registry pages per text search (1 to 16, default 4). */
  programSearchPages?: number;
  /** Ask for 1 to 50 entries per catalog per bhms_find. Unset keeps peer defaults for devices and 50 for programs. */
  catalogPageSize?: number;
}

const LEASE_TOOL: AgentToolSpec = {
  name: "bhms_lease",
  description: "Acquire, renew, release, inspect, delegate or list exclusive resource leases.",
  inputSchema: {
    type: "object",
    additionalProperties: false,
    required: ["operation"],
    properties: {
      operation: { type: "string", enum: ["acquire", "renew", "release", "delegate", "list", "status"] },
      resources: { type: "array", items: { type: "string" } },
      leaseId: { type: "string" },
      lease_id: { type: "string" },
      to_principal: { type: "string" },
      allowed_actions: { type: "array", items: { type: "string" } },
      ttlMs: { type: "integer", minimum: 1 },
      ttl_ms: { type: "integer", minimum: 1 },
      waitMs: { type: "integer", minimum: 0 },
      wait_ms: { type: "integer", minimum: 0 },
      priority: { type: "integer" },
    },
  },
};

const MANUAL_TOOL: AgentToolSpec = {
  name: "bhms_manual",
  description: "Read the progressive Agent Manual (live enforced constraints, startup, workflows, troubleshooting, stop) for the server or a device.",
  inputSchema: {
    type: "object",
    additionalProperties: false,
    properties: {
      device_id: { type: "string" },
      sections: { type: "array", items: { type: "string" } },
    },
  },
};

export interface RpcCaller {
  request<T = Record<string, unknown>>(method: string, params?: Record<string, unknown>): Promise<T>;
}

export class AgentBridge {
  private readonly originalPeer?: DiscoverResult;
  private readonly journal?: OperationJournal;
  private readonly leases: AgentLeases;
  readonly sessionLeaseTool: boolean;
  readonly discoveryTool: boolean;
  readonly streamTools: boolean;
  readonly manualTool: boolean;
  readonly imageProjectionMaxBytes: number;
  readonly programSearchPages: number;
  readonly catalogPageSize?: number;

  constructor(private readonly rpc: Client | RpcCaller, options: AgentBridgeOptions = {}) {
    this.catalogPageSize = options.catalogPageSize;
    if (this.catalogPageSize !== undefined &&
        (!Number.isInteger(this.catalogPageSize) || this.catalogPageSize < 1 || this.catalogPageSize > 50)) {
      throw new RangeError("catalogPageSize must be an integer from 1 to 50");
    }
    this.programSearchPages = options.programSearchPages ?? 4;
    if (!Number.isInteger(this.programSearchPages) || this.programSearchPages < 1 || this.programSearchPages > 16) {
      throw new RangeError("programSearchPages must be an integer from 1 to 16");
    }
    this.originalPeer = this.peer;
    if (options.operationJournal && !(rpc instanceof Client)) {
      throw new BhmsError("UNSUPPORTED", "operation journaling requires a connected BHMS Client");
    }
    this.journal = options.operationJournal;
    this.leases = new AgentLeases(rpc, () => this.peer, () => this.journal?.check(this.peer));
    this.sessionLeaseTool = options.sessionLeaseTool ?? false;
    this.discoveryTool = options.discoveryTool ?? false;
    this.streamTools = options.streamTools ?? false;
    this.manualTool = options.manualTool ?? false;
    this.imageProjectionMaxBytes = options.imageProjectionMaxBytes ?? 5 * 1024 * 1024;
  }

  /** Drop the session lease. Running operations keep protection until their lease expires. */
  close(): Promise<void> { return this.leases.close(); }

  private get peer(): DiscoverResult | undefined {
    return "discovered" in this.rpc ? this.rpc.discovered : undefined;
  }

  private wait(ms: number = 5000): number {
    return Math.min(ms, 60000, this.peer?.limits.maxWaitMs ?? 60000);
  }

  private get canListCandidates(): boolean {
    return this.discoveryTool && this.peer?.capabilities.extensions?.[DISCOVERY_KEY]?.version === 1;
  }

  private get canCapture(): boolean {
    return this.streamTools && this.rpc instanceof Client &&
      !!this.peer?.capabilities.streams?.transports.includes("inline-base64");
  }

  tools(): AgentToolSpec[] {
    const out = CORE_TOOLS.filter(t => t.name !== "bhms_run_program" || !this.peer || this.peer.capabilities.programs);
    if (this.sessionLeaseTool) out.push(LEASE_TOOL);
    if (this.manualTool) out.push(MANUAL_TOOL);
    if (this.canCapture) out.push(CAPTURE_TOOL);
    if (this.canListCandidates) out.push(CANDIDATE_TOOL);
    return structuredClone(out);
  }

  openAiTools(): Array<{ type: "function"; function: { name: string; description: string; parameters: Record<string, unknown> } }> {
    return this.tools().map((t) => ({
      type: "function" as const,
      function: { name: t.name, description: t.description, parameters: t.inputSchema },
    }));
  }

  anthropicTools(): Array<{ name: string; description: string; input_schema: Record<string, unknown> }> {
    return this.tools().map((t) => ({
      name: t.name,
      description: t.description,
      input_schema: t.inputSchema,
    }));
  }

  private async collectImages(data: Record<string, unknown>): Promise<AgentToolContentImage[]> {
    const images: AgentToolContentImage[] = [];
    let remaining = this.imageProjectionMaxBytes;
    if (!Number.isSafeInteger(remaining) || remaining <= 0) return images;
    let attempts = 16;
    const visit = async (value: unknown, depth = 0): Promise<void> => {
      if (depth > 4 || !remaining || !attempts || value === null || typeof value !== "object") return;
      const obj = value as Record<string, unknown>;
      const mime = obj.mediaType ?? obj.mimeType;
      if (typeof mime === "string" && mime.toLowerCase().startsWith("image/")) {
        attempts--;
        let encoded = obj.dataBase64, size = obj.byteLength;
        if (size !== undefined && (typeof size !== "number" || !Number.isSafeInteger(size) || size <= 0 || size > remaining)) return;
        if (encoded === undefined && typeof obj.blobId === "string") {
          try {
            const response = await this.rpc.request<{ blob: {byteLength: number; mediaType: string}; dataBase64: string }>(
              "blobs/read", { blobId: obj.blobId, length: size ?? remaining });
            if (response.blob.mediaType.toLowerCase() !== mime.toLowerCase()
                || (size !== undefined && size !== response.blob.byteLength)) return;
            encoded = response.dataBase64;
            size = response.blob.byteLength;
          } catch { return; }
        }
        if (typeof encoded !== "string" || encoded.length > 4 * Math.ceil(remaining / 3)) return;
        const bytes = Buffer.from(encoded, "base64");
        if (bytes.length && bytes.length <= remaining && (size === undefined || size === bytes.length)
            && bytes.toString("base64") === encoded) {
          remaining -= bytes.length;
          images.push({ type: "image", data: encoded, mimeType: mime });
        }
        return;
      }
      for (const child of Array.isArray(obj) ? obj.slice(0, 16) : Object.values(obj)) await visit(child, depth + 1);
    };
    // Echoed command arguments, catalogs and manuals are never camera evidence.
    const operation = data.operation as Operation | undefined;
    if (operation?.state === "completed") await visit(operation.result);
    if (data.observation) await visit((data.observation as { value: unknown }).value);
    if (data.observations) {
      for (const sample of Object.values(data.observations as Record<string, { value: unknown }>)) await visit(sample?.value);
    }
    return images;
  }

  private async submit(method: "actions/invoke" | "programs/run", payload: Record<string, unknown>,
                       resources?: string[], required?: boolean): Promise<Record<string, unknown>> {
    const journal = this.journal;
    if (!journal || payload.dryRun) return this.leases.send(method, payload, resources, required);
    const key = payload.operationKey as string | undefined;
    let receipt: Reservation | undefined;
    if (key !== undefined) {
      const requestDigest = method === "actions/invoke" ? intentDigest(payload) :
        digest({ method, digest: payload.digest ?? digest(payload.program), arguments: payload.arguments });
      receipt = await journal.prepare(this.peer, key, requestDigest);
      if (!receipt.first) {
        const result = await this.readOperation(undefined, key, payload.waitMs as number, receipt);
        return { ...result, replayed: true };
      }
    }
    return this.leases.send(method, payload, resources, required, {
      check: () => journal.check(this.peer, receipt),
      verify: (op) => { if (receipt) verifyReceipt(receipt, op); },
    });
  }

  private async readOperation(operationId: string | undefined, key: string | undefined,
                              waitMs: number, receipt?: Reservation): Promise<Record<string, unknown>> {
    try {
      let original: Operation | undefined;
      if (key !== undefined) {
        if (!("operationsLookup" in this.rpc)) throw new BhmsError("UNSUPPORTED", "no scoped lookup available");
        if (this.journal) {
          receipt ??= await this.journal.prepare(this.peer, key);
          this.journal.check(this.peer, receipt);
        }
        original = await this.rpc.operationsLookup(key, { original: this.originalPeer, requestDigest: receipt?.digest });
        this.journal?.check(this.peer, receipt);
        if (receipt) verifyReceipt(receipt, original);
        if (!original || original.operationKey !== key) throw new BhmsError("STALE", "no matching record for this key");
        if (!waitMs || ["completed", "canceled", "failed", "rejected"].includes(original.state)) {
          return { resultType: "complete", operation: original };
        }
        operationId = original.operationId;
      }
      const data = waitMs
        ? await this.rpc.request("operations/wait", { operationId, timeoutMs: waitMs })
        : await this.rpc.request("operations/get", { operationId });
      this.journal?.check(this.peer, receipt);
      const received = data.operation as Operation | undefined;
      if (!received || received.operationId !== operationId || (original && !sameOperation(received, original))) {
        throw new BhmsError("STALE", "operation identity changed during recovery");
      }
      return data;
    } catch (error) {
      const known = error instanceof BhmsError ? error : undefined;
      throw new BhmsError(known?.bhmsCode ?? "DEVICE_UNAVAILABLE",
        known && ["UNSUPPORTED", "STALE"].includes(known.bhmsCode) ? known.message : "could not verify the original operation",
        { field: key !== undefined ? "operation_key" : "operation_id", mayHaveActed: true, retry: "after-reconcile",
          hint: "Check the original server, account and device log. Do not repeat the command." });
    }
  }

  async callTool(name: string, args: Record<string, unknown> = {}): Promise<AgentToolResult> {
    if (name === "bhms_capture_frame" && !this.canCapture) {
      return refusal(new BhmsError("UNSUPPORTED", "frame capture is disabled or unavailable on this connection"));
    }
    if (name === "bhms_candidates" && !this.canListCandidates) {
      return refusal(new BhmsError("UNSUPPORTED", "candidate discovery is disabled or unavailable on this gateway"));
    }
    if (name === "bhms_lease" && !this.sessionLeaseTool) {
      return refusal(new BhmsError("UNSUPPORTED", "bhms_lease is disabled on this bridge"));
    }
    if (name === "bhms_manual" && !this.manualTool) {
      return refusal(new BhmsError("UNSUPPORTED", "bhms_manual is disabled on this bridge"));
    }
    const pick = <T = unknown>(...keys: string[]): T | undefined => {
      for (const k of keys) if (args[k] !== undefined) return args[k] as T;
      return undefined;
    };
    let example: string | undefined;
    try {
      ({ name, args } = checkTool(name, args));
      if (this.journal) {
        if ((name === "bhms_invoke" && !args.dry_run) || (name === "bhms_run_program" && !args.validate_only)) {
          this.journal.check(this.peer);
          args = structuredClone(args);
        } else if (name === "bhms_operation" || name === "bhms_cancel" || name === "bhms_lease") {
          this.journal.check(this.peer);
        }
      }
      if (this.peer && !this.peer.capabilities.programs && (name === "bhms_run_program" || args.topic === "program-grammar")) {
        throw new BhmsError("UNSUPPORTED", "this server does not advertise programs");
      }
      let data: Record<string, unknown>;
      switch (name) {
        case "bhms_discover":
          data = await this.rpc.request("server/discover", {});
          break;
        case "bhms_candidates":
          data = await listCandidates(this.rpc, args);
          break;
        case "bhms_find": {
          const text = args.text as string | undefined;
          const programCursor = args.program_cursor as string | undefined;
          const pageSize = this.catalogPageSize;
          // Older direct callers can supply limit for the device catalog. The host bound takes precedence.
          const requested = args.limit as number | undefined;
          const limit = pageSize === undefined ? requested : Math.min(requested ?? pageSize, pageSize);
          let moreDevices = false;
          data = { devices: [] };
          // Continuing one catalog must never restart the other.
          if (!programCursor || args.cursor) {
            const filter: Record<string, unknown> = {};
            for (const k of ["capability", "tag", "status", "text"]) if (args[k] !== undefined) filter[k] = args[k];
            const rankedDevices = !!text && supportsCatalogSearch(this.peer);
            const page = await this.rpc.request<DevicesListResult>(rankedDevices ? CATALOG_METHOD : "devices/list", {
              ...(Object.keys(filter).length > 0 ? { filter } : {}),
              ...(limit !== undefined ? { limit } : {}),
              ...(args.cursor !== undefined ? { cursor: args.cursor } : {}),
            });
            if (rankedDevices) catalogPage(page, this.peer!.limits.maxPageSize, limit);
            if (limit !== undefined && page.devices.length > limit) {
              throw new BhmsError("INTERNAL", "device page exceeds requested limit");
            }
            data.devices = text && !rankedDevices ? [...page.devices].sort((a, b) => textScore(text, b) - textScore(text, a)) : page.devices;
            if (page.nextCursor) {
              if (page.nextCursor === args.cursor) throw new BhmsError("STALE", "device page cursor did not advance", { field: "cursor" });
              data.nextCursor = page.nextCursor;
            }
            if (Object.keys(filter).length && !args.cursor && !page.devices.length && !page.nextCursor) {
              const first = await this.rpc.request<DevicesListResult>("devices/list", pageSize === undefined ? {} : { limit: pageSize });
              if (pageSize !== undefined && first.devices.length > pageSize) {
                throw new BhmsError("INTERNAL", "device page exceeds requested limit");
              }
              data.totalDevices = first.devices.length;
              moreDevices = !!first.nextCursor;
            }
          }
          if (programCursor && !this.peer?.capabilities.programs?.registry) {
            throw new BhmsError("UNSUPPORTED", "this server does not advertise a program registry");
          }
          if (this.peer?.capabilities.programs?.registry && (programCursor || !args.cursor)) {
            // Older peers need bounded local filtering. A ranked cursor must stay on its original method.
            const ranked = !!text && supportsSearch(this.peer);
            const matches: ProgramsListResult["programs"] = [];
            const seen = new Set<string | undefined>();
            let cursor = programCursor;
            try {
              for (let i = 0; i < (text ? this.programSearchPages : 1); i++) {
                seen.add(cursor);
                const limit = (pageSize ?? 50) - matches.length;
                const page: ProgramsListResult = await this.rpc.request<ProgramsListResult>(ranked ? SEARCH_METHOD : "programs/list", {
                  limit, ...(cursor ? { cursor } : {}), ...(ranked ? { text } : {}),
                });
                if (ranked) searchPage(page, this.peer!.limits.maxPageSize, limit);
                if (page.programs.length > limit) throw new BhmsError("INTERNAL", "program page exceeds requested limit");
                matches.push(...page.programs.filter(p => ranked || !text || wordScore(text, [p.name, p.description]) > 0));
                cursor = page.nextCursor;
                if (!cursor) break;
                if (seen.has(cursor)) throw new BhmsError("STALE", "program page cursor did not advance", { field: "program_cursor" });
                if (matches.length >= (pageSize ?? 50)) break;
              }
              if (text && !ranked) matches.sort((a, b) => wordScore(text, [b.name, b.description]) - wordScore(text, [a.name, a.description]));
              data.programs = matches;
              if (cursor) data.nextProgramCursor = cursor;
            } catch (error) {
              if (cursor || !(error instanceof BhmsError)) throw error;
              const optional = error.bhmsCode === "UNAUTHORIZED" || (!ranked && error.bhmsCode === "UNSUPPORTED");
              if (!optional) throw error;
            }
          }
          return present(name, args, data, [], moreDevices);
        }
        case "bhms_describe":
          if (args.program_digest) {
            if (!this.peer?.capabilities.programs?.registry) {
              throw new BhmsError("UNSUPPORTED", "this server does not advertise a program registry");
            }
            const saved = await this.rpc.request<ProgramsGetResult>("programs/get", { digest: args.program_digest });
            validateDef("ProgramsGetResult", saved);
            const { info, program } = saved;
            if (info.digest !== args.program_digest || digest(program) !== args.program_digest ||
                info.name !== program.name || info.description !== program.description ||
                digest(info.input) !== digest(program.input) || info.maxDurationMs !== program.maxDurationMs) {
              throw new BhmsError("STALE", "saved program does not match its digest or metadata", {
                hint: "check the registry with the operator before running this program",
              });
            }
            return present(name, args, saved);
          }
          if (args.topic === "program-grammar") {
            return { content: [{ type: "text", text: "Program grammar for bhms_run_program" },
                               { type: "text", text: PROGRAM_GRAMMAR }],
                     structuredContent: { topic: args.topic, text: PROGRAM_GRAMMAR } };
          }
          data = await this.rpc.request("devices/describe", {
            deviceId: args.device_id,
            ...(args.sections !== undefined ? { sections: args.sections } : {}),
            ...(args.names !== undefined ? { names: args.names } : {}),
          });
          break;
        case "bhms_read": {
          const deviceId = args.device_id;
          const properties = pick<string[]>("properties");
          const property = pick<string>("property");
          const maxAgeMs = pick<number>("max_age_ms");
          const params = {
            deviceId,
            ...(properties ? { properties: [...new Set(properties)] } : { property }),
            ...(maxAgeMs !== undefined ? { maxAgeMs } : {}),
            ...(args.fresh !== undefined ? { fresh: args.fresh } : {}),
            ...(args.challenge !== undefined ? { challenge: args.challenge } : {}),
          };
          let recent = false;
          const resources = new Set<string>();
          const defaultAge = maxAgeMs === undefined && !args.fresh && args.challenge === undefined;
          if (defaultAge || this.sessionLeaseTool) {
            const { description } = await this.rpc.request<{ description: DeviceDescription }>("devices/describe", { deviceId });
            const requested = (properties ?? [property!]).map(p => description.properties[p]);
            recent = defaultAge && requested.every(p => p?.readEffect === "none");
            for (const p of requested) {
              if (p?.readEffect === "transaction") {
                for (const resource of p.resources ?? description.resources) resources.add(resource);
              }
            }
          }
          try {
            data = await this.leases.send("properties/read", recent ? { ...params, maxAgeMs: 1000 } : params, [...resources]);
          } catch (error) {
            if (!recent || !(error instanceof BhmsError) || error.bhmsCode !== "STALE"
                || error.field !== "maxAgeMs" || error.mayHaveActed) throw error;
            data = await this.rpc.request("properties/read", params);
          }
          checkChallenge(args.challenge, data, properties !== undefined);
          break;
        }
        case "bhms_invoke": {
          const deviceId = args.device_id;
          const { description } = await this.rpc.request<{ description: DeviceDescription }>("devices/describe", { deviceId });
          const action = args.action as string;
          if (!Object.hasOwn(description.actions, action)) {
            throw new BhmsError("UNKNOWN_ACTION", "unknown device action", { field: "action", hint: "inspect bhms_describe" });
          }
          const spec = description.actions[action];
          try {
            admitArguments(spec.input, args.arguments as Record<string, unknown>);
          } catch (e) {
            example = exampleArguments(spec.input);
            throw e;
          }
          data = await this.submit("actions/invoke", {
            deviceId, action, arguments: args.arguments, descriptionDigest: description.digest,
            ...(args.require_verified ? { require: { effect: "verified" } } : {}),
            ...(args.dry_run ? { dryRun: true } : {
              waitMs: this.wait(pick<number>("wait_ms")),
              ...(args.operation_key !== undefined ? { operationKey: args.operation_key } : {}),
              ...(args.deadline_ms !== undefined ? { deadlineMs: args.deadline_ms } : {}),
            }),
          }, spec.resources, spec.requiresLease);
          if (args.dry_run && "operation" in data) {
            throw new BhmsError("INTERNAL", "peer returned an operation for a preview", {
              operationId: (data.operation as Operation)?.operationId, mayHaveActed: true, retry: "never",
              hint: "inspect the operation and check device state",
            });
          }
          break;
        }
        case "bhms_operation":
          data = await this.readOperation(pick<string>("operation_id", "operationId"),
            pick<string>("operation_key"), this.wait(pick<number>("wait_ms", "waitMs")));
          break;
        case "bhms_cancel":
          data = await this.rpc.request("operations/cancel", {
            operationId: pick("operation_id", "operationId"),
            ...(args.reason !== undefined ? { reason: args.reason } : {}),
          });
          break;
        case "bhms_stop": {
          const deviceIds = pick<string[]>("device_ids", "deviceIds");
          const waitMs = pick<number>("wait_ms", "waitMs");
          data = await this.rpc.request("stop", {
            reason: args.reason,
            ...(deviceIds !== undefined ? { deviceIds } : {}),
            ...(args.all === true ? { scope: "all" } : {}),
            waitMs: this.wait(waitMs),
          });
          break;
        }
        case "bhms_run_program": {
          if (args.validate_only === true) {
            data = await this.rpc.request("programs/validate", { program: args.program });
          } else {
            const operationKey = pick<string>("operation_key", "operationKey");
            const waitMs = pick<number>("wait_ms", "waitMs");
            data = await this.submit("programs/run", {
              arguments: (args.arguments as Record<string, unknown> | undefined) ?? {},
              ...(args.program !== undefined ? { program: args.program } : {}),
              ...(args.program_digest !== undefined ? { digest: args.program_digest } : {}),
              ...(operationKey !== undefined ? { operationKey } : {}),
              waitMs: this.wait(waitMs),
            });
          }
          break;
        }
        case "bhms_lease": {
          data = await this.leases.manage(String(args.op), args);
          break;
        }
        case "bhms_capture_frame":
          return await captureFrame(this.rpc as Client, args, this.imageProjectionMaxBytes);
        case "bhms_manual": {
          const deviceId = pick<string>("device_id", "deviceId");
          const sections = pick<string[]>("sections");
          data = sections && sections.length > 0
            ? await this.rpc.request("manuals/read", { ...(deviceId ? { deviceId } : {}), sections })
            : await this.rpc.request("manuals/toc", deviceId ? { deviceId } : {});
          break;
        }
        default:
          return { content: [{ type: "text", text: `unknown tool ${JSON.stringify(name)}` }], isError: true };
      }
      const principal = name === "bhms_describe" && (this.peer?.capabilities.authority?.budgets || this.peer?.principal?.budgets?.length)
        ? (await this.rpc.request<DiscoverResult>("server/discover", {})).principal : undefined;
      const result = present(name, args, data, principal?.budgets);
      result.content.push(...await this.collectImages(data));
      return result;
    } catch (e) {
      if ((name === "bhms_invoke" || name === "bhms_run_program") &&
          (!(e instanceof BhmsError) || (e.mayHaveActed && ["DEADLINE_EXCEEDED", "DEVICE_UNAVAILABLE"].includes(e.bhmsCode)))) {
        const known = e instanceof BhmsError ? e : new BhmsError("INTERNAL", "tool request or response failed");
        const lookup = known.operationId ? "operation_id " + known.operationId :
          typeof args.operation_key === "string" ? "operation_key " + args.operation_key : undefined;
        return refusal(new BhmsError(known.bhmsCode, known.message, {
          ...known.data(), mayHaveActed: true, retry: known.retry === "never" ? "never" : "after-reconcile",
          hint: (lookup ? "Check bhms_operation with " + lookup + " on the original server and account" :
            "Check the device log with an operator") + ". Do not repeat uncertain work.",
        }));
      }
      if (e instanceof BhmsError) {
        if (!example && name === "bhms_invoke" && e.bhmsCode === "INVALID_ARGUMENT") {
          example = 'bhms_invoke {"device_id":"lamp","action":"set_level","arguments":{"percent":0}}';
        }
        const response = refusal(e, example);
        if (name === "bhms_run_program" && e.bhmsCode === "INVALID_ARGUMENT") {
          response.content.push({ type: "text", text: PROGRAM_GRAMMAR });
        }
        return response;
      }
      const effect = ["bhms_read", "bhms_invoke", "bhms_run_program", "bhms_stop", "bhms_cancel"].includes(name);
      return refusal(new BhmsError("INTERNAL", "tool request or response failed", {
        mayHaveActed: effect, retry: "never", hint: "check device state and operation history",
      }));
    }
  }
}
