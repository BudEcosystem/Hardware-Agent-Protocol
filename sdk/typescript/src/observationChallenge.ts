import { BhmsError } from "./errors.js";

/** BHMS-OBS-031. A failed batch member has an error instead of an observation.
 * A client without a description cannot exclude a previously consumed transaction. */
export function checkChallenge(challenge: unknown, result: Record<string, unknown>, batch = false, transaction = true): void {
  if (challenge === undefined || result.resultType === "input_required") return;
  const members = batch ? result.observations : { single: result.observation };
  if (!members || typeof members !== "object" || Array.isArray(members)
      || (!Object.keys(members).length && !result.errors)
      || Object.values(members).some(o => !o || o.challenge !== challenge)) {
    throw new BhmsError("STALE", "observation does not echo the requested challenge", {
      field: "challenge", mayHaveActed: transaction, retry: "never",
      hint: "Discard the response and reconcile any transaction before another acquisition.",
    });
  }
}
