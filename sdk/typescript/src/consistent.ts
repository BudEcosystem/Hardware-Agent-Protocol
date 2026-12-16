/** One attempt at a revision-bracketed read of side-effect-free properties. */
import { randomBytes } from "node:crypto";
import { hrtime } from "node:process";
import type { CallOptions, Client } from "./client.js";
import { descriptionDigest } from "./canonical.js";
import { BhmsError } from "./errors.js";
import type { DeviceDescription, Observation, PropertyDescription } from "./generated/types.js";
import { SchemaValidator, schemaBoundsProblem, validateDef } from "./schema.js";

export interface SampleRef {
  readonly deviceId: string;
  readonly property: string;
  /** Device description digest observed at discovery. */
  readonly digest: string;
}

export interface ConsistentRead {
  readonly revision: SampleRef;
  readonly samples: readonly SampleRef[];
  readonly before: Observation;
  /** Observations in request order, aged to one local instant. */
  readonly observations: readonly Observation[];
  readonly after: Observation;
  readonly maxAgeMs: number;
  /** Recheck the age of the entire group, including the revision, before delayed use. */
  atUse(): Observation[];
}

const ms = 1_000_000n;
const ceilMs = (ns: bigint) => Number((ns + ms - 1n) / ms);

function stale(reason: string, field: string): BhmsError {
  return new BhmsError("STALE", reason, { field, retry: "never",
    hint: "Discard the whole group. Check the station revision, descriptions and acquisition timing." });
}

export async function readConsistent(client: Client, revision: SampleRef, samples: readonly SampleRef[],
                                     options: CallOptions & { maxAgeMs: number }): Promise<ConsistentRead> {
  const { maxAgeMs, timeoutMs, signal } = options;
  const rpc = { timeoutMs, signal };
  if (client.protocolVersion < "2026-12-15") {
    throw new BhmsError("UNSUPPORTED_VERSION", "consistent reads require challenged reads",
      { hint: "Use BHMS v0.3 or later." });
  }
  if (!samples.length || !Number.isSafeInteger(maxAgeMs) || maxAgeMs <= 0) {
    throw new BhmsError("INVALID_ARGUMENT", "expected samples and a positive integer age budget",
      { hint: "Give at least one property and a positive maxAgeMs in milliseconds." });
  }
  const refs = [revision, ...samples].map(ref => Object.freeze({ ...ref }));
  const pins = new Map<string, string>();
  const seen = new Set<string>();
  for (const ref of refs) {
    validateDef("DeviceId", ref.deviceId);
    validateDef("Name", ref.property);
    validateDef("Digest", ref.digest);
    const key = JSON.stringify([ref.deviceId, ref.property]);
    if (seen.has(key) || (pins.has(ref.deviceId) && pins.get(ref.deviceId) !== ref.digest)) {
      throw new BhmsError("INVALID_ARGUMENT", "duplicate property or conflicting device pins",
        { hint: "Use distinct properties and one digest per device, including the revision." });
    }
    pins.set(ref.deviceId, ref.digest);
    seen.add(key);
  }
  let deadline: bigint | undefined;
  function checkAge(now: bigint) {
    if (deadline !== undefined && now > deadline) throw stale("group exceeds the requested age at use", "maxAgeMs");
  }
  async function describe() {
    const descriptions = new Map<string, DeviceDescription>();
    for (const [device, pin] of pins) {
      checkAge(hrtime.bigint());
      const { description: desc } = await client.devicesDescribe(device, { digest: pin }, rpc);
      validateDef("DeviceDescription", desc);
      if (desc.deviceId !== device || desc.digest !== pin || descriptionDigest(desc) !== pin || schemaBoundsProblem(desc)) {
        throw stale("device description changed or invalid", "digest");
      }
      descriptions.set(device, desc);
    }
    return descriptions;
  }
  const descriptions = await describe();
  const properties = new Map<SampleRef, PropertyDescription>();
  for (const ref of refs) {
    const entries = descriptions.get(ref.deviceId)!.properties;
    const prop = Object.hasOwn(entries, ref.property) ? entries[ref.property] : undefined;
    if (!prop || typeof prop.schema !== "object" || prop.readEffect !== "none" || prop.requiresLease || prop.evidence === "commanded") {
      throw new BhmsError("UNSUPPORTED", "group contains an ineligible property", { field: "property",
        hint: "Use described, non-commanded observations without read effects or lease requirements." });
    }
    properties.set(ref, prop);
  }
  const captured: { start: bigint; obs: Observation }[] = [];
  for (const ref of [...refs, refs[0]]) {
    const prop = properties.get(ref)!;
    const challenge = randomBytes(16).toString("hex");
    const start = hrtime.bigint();
    checkAge(start);
    const { observation: obs } = await client.propertiesRead(ref.deviceId, ref.property,
      { fresh: true, maxAgeMs, challenge }, rpc);
    if (!obs || obs.challenge !== challenge || obs.quality !== "valid" || obs.value == null || obs.evidence !== prop.evidence) {
      throw stale("unusable observation or unexpected evidence", ref.property);
    }
    validateDef("Observation", obs);
    if (!Number.isSafeInteger(obs.sequence) || typeof prop.schema !== "object" || obs.unit !== prop.schema["x-bhms-unit"] ||
        !new SchemaValidator(prop.schema).isValid(obs.value)) {
      throw stale("observation does not match its description", ref.property);
    }
    if (ref === refs[0] && !((typeof obs.value === "string" && obs.value.trim()) ||
        (typeof obs.value === "number" && Number.isSafeInteger(obs.value) && obs.value >= 0))) {
      throw stale("expected a nonempty string or nonnegative integer revision", "revision");
    }
    if (obs.ageMs === null || !Number.isSafeInteger(obs.ageMs)) throw stale("observation age is unbounded", "maxAgeMs");
    const expiry = start + BigInt(maxAgeMs - obs.ageMs) * ms;
    if (deadline === undefined || deadline > expiry) deadline = expiry;
    checkAge(hrtime.bigint());
    captured.push({ start, obs });
  }
  const first = captured[0].obs, last = captured.at(-1)!.obs;
  if (first.epoch !== last.epoch || last.sequence <= first.sequence || first.value !== last.value) {
    throw stale("station changed or revision acquisition did not advance", "revision");
  }
  await describe();
  const end = hrtime.bigint();
  checkAge(end);
  const aged = captured.map(({ start, obs }) => Object.freeze({ ...obs, ageMs: obs.ageMs! + ceilMs(end - start) }));
  return {
    revision: refs[0], samples: refs.slice(1), maxAgeMs,
    before: aged[0], after: aged.at(-1)!, observations: aged.slice(1, -1),
    atUse() {
      const elapsed = ceilMs(hrtime.bigint() - end);
      if (aged.some(o => o.ageMs + elapsed > maxAgeMs)) throw stale("group exceeds the requested age at use", "maxAgeMs");
      return aged.slice(1, -1).map(o => ({ ...o, ageMs: o.ageMs + elapsed }));
    },
  };
}
