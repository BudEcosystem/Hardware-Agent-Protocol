/** Gateway subpath export (`@bhms/sdk/gateway`). */
export { GatewayCatalog, clientUpstream, prefixId, rewriteDescription, rewriteTopology, splitExternalId, type CatalogEntry, type UpstreamTransport } from "./catalog.js";
export { GatewayLeases, gatewayLeaseWire, type GatewayLease, type UpstreamLeaseDriver } from "./leases.js";
export {
  COMPACT_CHANNEL_CMD, COMPACT_CHANNEL_EVT, COMPACT_CHANNEL_MULTIDROP, COMPACT_MAGIC, COMPACT_MSG, COMPACT_TAG,
  COMPACT_VERSION_V2, COMPACT_VERSION_V3, CompactBridge, crc16Ccitt, decodeCobs, decodeCompactFrame, decodeCompactValue,
  decodeHello, encodeCobs, encodeCompactFrame, encodeCompactValue, encodeHello, fnv1a32, hashDigest8, schemaDigestPrefix,
  HM_FLAG, HM_ESCAPE, HM_VERSION, HM_MAX_PAYLOAD, HM_HEADER_SIZE, HM_MAX_RAW, HM_CHANNEL, HM_CHANNEL_MULTIDROP,
  HM_KIND_CONTROL, HM_KIND_STATUS, HM_KIND_TELEMETRY, HM_MSG, HmFrameDecoder, hmFcs16, encodeHmFrame, decodeHmFrameRaw,
  HM_HELLO_SESSION_TAG, HM_V3_SESSION_TAG, hmHelloSession, encodeHmHelloReq, decodeHmHello, encodeHmRead, decodeHmValue, encodeHmInvoke, decodeHmResult,
  HM_V3_RUN_GUARD, HM_GUARD_EXPIRED, type HmRunRound, decodeHmRunChallenge, encodeHmRunPermit, decodeHmGuardTrip,
  HM_V3_HOLD, HM_V3_HOLD_HANDLE, HM_HOLD_UNCONFIRMED, HM_HOLD_REPORTED,
  encodeHmStop, decodeHmStopAck, encodeHmHold, decodeHmHoldAck, encodeCompactBytes, decodeCompactBytes,
  type CompactHello, type CompactPacket, type HmFrame, type HmHello,
} from "./compact.js";
export { Gateway, type GatewayOptions } from "./gateway.js";
export type { ManagedMount, ManagedOptions } from "./managed.js";
export { upstreamKey } from "./journal.js";
