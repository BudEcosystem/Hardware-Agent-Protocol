/** Optional ranked discovery. The core device list stays in ID order. */
import type { DevicesListResult, DiscoverResult } from "./generated/types.js";
import { BhmsError } from "./errors.js";
import { validateDef } from "./schema.js";

export const CATALOG_EXTENSION = "io.bhms/catalog.v1";
export const CATALOG_METHOD = CATALOG_EXTENSION + "/search";

export function supportsCatalogSearch(peer?: DiscoverResult): boolean {
  const info = peer?.capabilities.extensions?.[CATALOG_EXTENSION];
  return info?.search === true && info.ownerEpoch === peer?.epoch;
}

export function catalogPage(result: DevicesListResult, max: number, limit = 100): DevicesListResult {
  validateDef("DevicesListResult", result);
  if (result.resultType !== "complete" || result.devices.length > Math.min(max, limit)) {
    throw new BhmsError("INTERNAL", "invalid catalog search page");
  }
  return result;
}
