/** BHMS-OBS-003/010. Age evidence at delivery without changing the retained observation. */
import { BhmsError } from "../errors.js";
import type { Observation, OperationError } from "../generated/types.js";

/** A gateway starts its clock before forwarding. The full round trip is an upper
 * bound on return transit when the two monotonic clocks cannot be compared. */
export function advanceAge(sample: Observation, since: number, now: number, maxAgeMs?: number,
                           transaction = false, validityMs?: number): Observation {
  const ageMs = sample.ageMs == null ? null : sample.ageMs + Math.ceil(Math.max(0, now - since));
  if (maxAgeMs !== undefined && (ageMs === null || ageMs > maxAgeMs)) {
    throw new BhmsError("STALE", "observation exceeds the requested age at response time", {
      field: "maxAgeMs", bound: maxAgeMs, mayHaveActed: transaction, retry: transaction ? "never" : undefined,
      hint: transaction ? "Check the instrument history. A sample may have been consumed. Do not repeat the read."
        : "Check acquisition and transport delays.",
    });
  }
  const stale = sample.quality === "valid" && validityMs !== undefined && (ageMs === null || ageMs > validityMs);
  return { ...sample, ageMs, quality: stale ? "stale" : sample.quality };
}

type Spec = { readEffect?: string; validityMs?: number };

/** Preserve per-member errors. Never resample an earlier transaction to make the batch fit. */
export async function readBatch(names: unknown[], maxAgeMs: number | undefined,
                                read: (name: string) => Promise<Observation>,
                                spec: (name: string) => Spec | undefined): Promise<Record<string, unknown>> {
  const observations: Record<string, Observation> = {};
  const errors: Record<string, OperationError> = {};
  const ready = new Map<string, { sample: Observation; at: number; property?: Spec }>();
  const failure = (e: unknown) => (e instanceof BhmsError ? e : new BhmsError("INTERNAL", String(e))).toOperationError();
  for (const name of new Set(names.map(String))) {
    try {
      const property = spec(name);
      const sample = await read(name);
      ready.set(name, { sample, at: performance.now(), property });
    } catch (e) { errors[name] = failure(e); }
  }
  const now = performance.now();
  for (const [name, { sample, at, property }] of ready) {
    try {
      observations[name] = advanceAge(sample, at, now, maxAgeMs, property?.readEffect === "transaction", property?.validityMs);
    } catch (e) { errors[name] = failure(e); }
  }
  return { observations, ...(Object.keys(errors).length ? { errors } : {}) };
}
