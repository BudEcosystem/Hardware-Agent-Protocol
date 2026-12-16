/** Hop-local restriction on a gateway's already expanded stop targets (§7.5). */
import { BhmsError } from "./errors.js";
import type { DiscoverResult } from "./generated/types.js";

export const STOP_SCOPE = "io.bhms/stop-scope.v1";

export function exactTargets(gateway: boolean, params: Record<string, unknown>): boolean {
  const meta = params._meta as Record<string, unknown> | undefined;
  if (!meta || !Object.hasOwn(meta, STOP_SCOPE)) return false;
  if (!gateway) throw new BhmsError("UNAUTHORIZED", "only a gateway can forward a bounded stop",
    { hint: "use an ordinary stop request" });
  const restriction = meta[STOP_SCOPE] as Record<string, unknown> | undefined;
  if (!Array.isArray(params.deviceIds) || restriction?.exactTargets !== true || Object.keys(restriction).length !== 1) {
    throw new BhmsError("INVALID_ARGUMENT", "a bounded stop needs explicit deviceIds and exactTargets true",
      { hint: "check the forwarding gateway" });
  }
  return true;
}

export function supportsExactTargets(server?: DiscoverResult): boolean {
  const info = server?.capabilities.extensions?.[STOP_SCOPE];
  return !!server?.epoch && info?.exactTargets === true && info.ownerEpoch === server.epoch;
}

export function cannotBoundStop(): BhmsError {
  return new BhmsError("UNSUPPORTED", "peer cannot preserve the caller's stop scope",
    { mayHaveActed: false, hint: "use independent controls and review coupled stop permissions" });
}
