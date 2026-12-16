import { BhmsError } from "../errors.js";
import type { AgentToolSpec, RpcCaller } from "./index.js";

export const DISCOVERY_KEY = "io.bhms/discovery.v1";
export const CANDIDATE_TOOL: AgentToolSpec = {
  name: "bhms_candidates",
  description: "List untrusted candidates from the gateway. Optional scan refreshes configured sources. " +
    "Candidate IDs are data only. An operator must commission devices before bhms_find can use them.",
  inputSchema: {
    type: "object", additionalProperties: false,
    properties: {
      scan: { type: "boolean", description: "Refresh the gateway's configured sources, including opt-in mDNS." },
      offset: { type: "integer", minimum: 0, description: "Skip this many candidates in the cached list." },
    },
  },
};

const sources = new Set(["mdns", "registry", "usb-serial", "manual", "ble", "scpi"]);
const states = new Set(["quarantined", "rejected", "suspended", "commissioned"]);
const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

/** Only project identifiers and profile availability. Endpoints, names, pins and
 * approval material stay on the operator side of the discovery extension. */
export async function listCandidates(rpc: RpcCaller, { scan = false, offset = 0 }: { scan?: boolean; offset?: number }) {
  const method = scan ? "scan" : "list";
  const result = await rpc.request("io.bhms.discovery.v1/candidates/" + method, {});
  if (!Array.isArray(result.candidates)) throw new BhmsError("STALE", "missing discovery candidate list");
  const candidates = [];
  for (const item of result.candidates) {
    if (!isObject(item)) continue;
    const { candidateId, source, status } = item;
    if (typeof candidateId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$/.test(candidateId) ||
        typeof source !== "string" || !sources.has(source) || typeof status !== "string" || !states.has(status)) continue;
    candidates.push({ candidateId, source, status, hasCompactProfile: isObject(item.compact),
      ...(source === "ble" ? { hasBleProfile: isObject(item.ble) } : {}),
      ...(source === "scpi" ? { hasScpiProfile: isObject(item.scpi) } : {}) });
  }
  const page = candidates.slice(offset, offset + 50);
  const next = offset + page.length;
  return { candidates: page, total: candidates.length,
    ...(Array.isArray(result.unavailableSources) ? {
      unavailableSources: ["ble", "mdns"].filter(s => (result.unavailableSources as unknown[]).includes(s)),
    } : {}),
    ...(next < candidates.length ? { nextOffset: next } : {}) };
}
