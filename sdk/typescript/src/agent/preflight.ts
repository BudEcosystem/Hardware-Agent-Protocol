import { BhmsError } from "../errors.js";
import { loadSchema, SchemaValidator, validateDef, type JsonSchema } from "../schema.js";
import { admitArguments } from "../server/validation.js";

const aliases = new Map([
  ["bhms_list_devices", "bhms_find"], ["bhms_describe_device", "bhms_describe"],
  ["bhms_read_property", "bhms_read"], ["bhms_invoke_action", "bhms_invoke"],
  ["bhms_operation_status", "bhms_operation"], ["bhms_cancel_operation", "bhms_cancel"],
]);
const fields = new Map([
  ["deviceId", "device_id"], ["deviceIds", "device_ids"], ["operationId", "operation_id"],
  ["waitMs", "wait_ms"], ["maxAgeMs", "max_age_ms"], ["operationKey", "operation_key"],
  ["requireVerified", "require_verified"], ["deadlineMs", "deadline_ms"], ["dryRun", "dry_run"],
  ["validateOnly", "validate_only"], ["digest", "program_digest"],
  ["leaseId", "lease_id"], ["ttlMs", "ttl_ms"], ["toPrincipal", "to_principal"],
  ["allowedActions", "allowed_actions"], ["operation", "op"],
]);

function invalid(field: string): never {
  throw new BhmsError("INVALID_ARGUMENT", "invalid or ambiguous tool input", {
    field, hint: "use exactly one spelling per field and check the tool schema",
  });
}

/** Build an example from required action fields, then verify it against the real input before displaying it. */
export function exampleArguments(input: JsonSchema): string | undefined {
  function sample(s: Record<string, unknown>, depth: number): unknown {
    if (!s || depth > 8) return null;
    if ("const" in s) return s.const;
    if (Array.isArray(s.enum)) return s.enum[0];
    if ("default" in s) return s.default;
    switch (s.type) {
      case "object": {
        const props = s.properties as Record<string, Record<string, unknown>>;
        const required = (s.required ?? []) as string[];
        return Object.fromEntries(required.map(k => [k, sample(props[k], depth + 1)]));
      }
      case "number": case "integer": {
        const low = Number(s.minimum ?? 0);
        const step = Number(s.multipleOf ?? (s.type === "integer" ? 1 : 0));
        return step ? Math.ceil(low / step) * step : low;
      }
      case "boolean": return false;
      case "string": return "value";
      default: return null;
    }
  }
  try {
    const args = sample(input as Record<string, unknown>, 0) as Record<string, unknown>;
    admitArguments(input, args);
    const text = JSON.stringify(args);
    if (text.length <= 180 && !Object.values(args).some(v => typeof v === "string" && v.length > 60)) {
      return "arguments " + text;
    }
  } catch { /* a schema without an obvious valid example requires inspection */ }
  return undefined;
}

/** Normalize the old Node spellings before checking the entire object. Never silently
 * discard a caller's request for a preview, verified effect or deadline. */
export function checkTool(tool: string, input: Record<string, unknown>) {
  const name = aliases.get(tool) ?? tool;
  if (!input || typeof input !== "object" || Array.isArray(input)) invalid("arguments");
  const args: Record<string, unknown> = Object.create(null);
  for (const [raw, value] of Object.entries(input)) {
    const field = fields.get(raw) ?? raw;
    if (Object.hasOwn(args, field)) invalid(field);
    args[field] = value;
  }
  if (name === "bhms_discover" && !Object.keys(args).length) return { name, args };
  if (name === "bhms_candidates") {
    for (const key of Object.keys(args)) {
      if (key === "scan" && typeof args.scan === "boolean") continue;
      if (key === "offset" && Number.isSafeInteger(args.offset) && Number(args.offset) >= 0) continue;
      invalid(key);
    }
    return { name, args };
  }
  const doc = loadSchema();
  const specs = doc["x-bhms-agent-tools"] as Record<string, { input: string }>;
  const checked = { ...args };
  const extension = (key: string, type: string, wire: string) => {
    if (!Object.hasOwn(checked, key)) return;
    const schema = doc.$defs[type] as { properties: Record<string, JsonSchema> };
    const rule = schema.properties[wire];
    if (typeof rule !== "object" || new SchemaValidator({ $defs: doc.$defs, ...rule }).collect(checked[key]).length) {
      invalid(key);
    }
    delete checked[key];
  };
  if (name === "bhms_capture_frame") {
    if (!Object.hasOwn(args, "device_id")) invalid("device_id");
    if (!Object.hasOwn(args, "stream")) invalid("stream");
    extension("device_id", "StreamsOpenParams", "deviceId");
    extension("stream", "StreamsOpenParams", "source");
    for (const key of Object.keys(checked)) {
      if (key === "timeout_ms" && Number.isInteger(args.timeout_ms) &&
          Number(args.timeout_ms) >= 100 && Number(args.timeout_ms) <= 30000) continue;
      invalid(key);
    }
    return { name, args };
  }
  if (name === "bhms_manual" || name === "bhms_lease") {
    if (name === "bhms_manual") {
      extension("device_id", "ManualsReadParams", "deviceId");
      extension("sections", "ManualsReadParams", "sections");
    } else {
      const op = args.op;
      if (typeof op !== "string" || !["acquire", "release", "renew", "delegate", "list", "status"].includes(op)) invalid("op");
      delete checked.op;
      if (op === "acquire" || op === "delegate" || op === "renew") {
        extension("ttl_ms", "LeasesAcquireParams", "ttlMs");
      }
      if (op === "acquire" || op === "delegate") extension("resources", "LeasesAcquireParams", "resources");
      if (op === "release" || op === "renew" || op === "delegate") {
        extension("lease_id", "LeasesReleaseParams", "leaseId");
      }
      if (op === "acquire") {
        if (!("resources" in args)) invalid("resources");
        extension("wait_ms", "LeasesAcquireParams", "waitMs");
        extension("priority", "LeasesAcquireParams", "priority");
      } else if (op === "delegate") {
        if (!("to_principal" in args)) invalid("to_principal");
        extension("to_principal", "LeasesDelegateParams", "delegateTo");
        extension("allowed_actions", "LeasesDelegateParams", "allowedActions");
      }
    }
    for (const key of Object.keys(checked)) invalid(key);
    return { name, args };
  }
  if (!Object.hasOwn(specs, name)) throw new BhmsError("UNSUPPORTED", "unknown agent tool");
  if (name === "bhms_invoke") {
    extension("dry_run", "ActionsInvokeParams", "dryRun");
    extension("deadline_ms", "ActionsInvokeParams", "deadlineMs");
    if (tool === "bhms_invoke_action" && !("arguments" in args)) checked.arguments = args.arguments = {};
  } else if (name === "bhms_describe") {
    if (!("device_id" in args) && ("sections" in args || "names" in args)) invalid("device_id");
    extension("sections", "DevicesDescribeParams", "sections");
    extension("names", "DevicesDescribeParams", "names");
  } else if (name === "bhms_find") {
    extension("limit", "DevicesListParams", "limit");
  } else if (name === "bhms_stop") {
    extension("wait_ms", "StopParams", "waitMs");
    if ("scope" in args) {
      if (args.scope !== "all" || "all" in args) invalid("scope");
      checked.all = args.all = true;
      delete checked.scope;
    }
  } else if (name === "bhms_run_program") {
    if ("validate_only" in args) {
      if (typeof args.validate_only !== "boolean" || (args.validate_only && !args.program)) invalid("validate_only");
      delete checked.validate_only;
    }
    if (!("arguments" in args)) checked.arguments = args.arguments = {};
  }
  validateDef(specs[name].input.split("/").at(-1)!, checked);
  return { name, args };
}
