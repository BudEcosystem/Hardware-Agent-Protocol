/** Optional registry search. Core programs/list stays ordered by digest for every peer. */
import { BhmsError } from "./errors.js";
import type { DiscoverResult, ProgramsListResult } from "./generated/types.js";
import { validateDef } from "./schema.js";

export const REGISTRY_EXTENSION = "io.bhms/registry.v1";
export const SEARCH_METHOD = REGISTRY_EXTENSION + "/search";

export function supportsSearch(peer?: DiscoverResult): boolean {
  const info = peer?.capabilities.extensions?.[REGISTRY_EXTENSION];
  return peer?.capabilities.programs?.registry === true && info?.search === true &&
    (info.ownerEpoch === undefined || info.ownerEpoch === peer.epoch);
}

export function searchPage(result: ProgramsListResult, max: number, limit = 100): ProgramsListResult {
  validateDef("ProgramsListResult", result);
  if (result.resultType !== "complete" || result.programs.length > Math.min(max, limit)) {
    throw new BhmsError("INTERNAL", "invalid registry search page");
  }
  return result;
}
