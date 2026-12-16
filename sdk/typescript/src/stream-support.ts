/** Host-local capability. An advertisement propagated by an older gateway is insufficient. */
import { BhmsError } from "./errors.js";
import type { DiscoverResult } from "./generated/types.js";
import type { RequestContext } from "./jsonrpc/session.js";
import { SDK_PROTOCOL_VERSION } from "./version.js";

export const STREAM_EXTENSION = "io.bhms/streams.v1";

export function supportsStreamCleanup(peer?: DiscoverResult): boolean {
  const info = peer?.capabilities.extensions?.[STREAM_EXTENSION];
  return !!peer?.epoch && info?.closeOnDisconnect === true && info.ownerEpoch === peer.epoch;
}

export function streamBinding(ctx: RequestContext, params: Record<string, unknown>): boolean {
  if (params.closeOnDisconnect !== true) return false;
  // The stateless HTTP adapter supplies request limits but no persistent transport.
  if (!ctx.session.transport || (params._meta as Record<string, unknown>)["bhms/protocolVersion"] !== SDK_PROTOCOL_VERSION) {
    throw new BhmsError("UNSUPPORTED", "stream cleanup requires a persistent RPC connection", { field: "closeOnDisconnect" });
  }
  if (ctx.session.closed || ctx.signal.aborted) throw new BhmsError("DEVICE_UNAVAILABLE", "connection ended during stream setup");
  return true;
}
