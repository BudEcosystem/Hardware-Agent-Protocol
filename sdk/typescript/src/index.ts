/**
 * @bhms/sdk: the TypeScript SDK for BHMS (spec/bhms), interoperable byte for byte with the Python reference SDK.
 *
 * - Client side: {@link Client} (`Client.connect("stdio:...")`), a typed method for every protocol method.
 * - Server side: {@link DeviceServer} with {@link Device} builders, a durable operation journal, leases, stop,
 *   subscriptions.
 * - Plumbing: {@link Session} (JSON-RPC), transports (stdio, Unix and TCP sockets, WebSocket, in-memory), the generated
 *   protocol types, RFC 8785 canonicalization and digests, and the JSON Schema validator.
 */
export * from "./client.js";
export * from "./client-manager.js";
export * from "./canonical.js";
export { BhmsError, JsonRpcError, fromJsonRpc, CODES, RETRY_VALUES, OPERATION_ONLY_CODES, type BhmsCode, type ErrorOptions, type JsonRpcErrorObject } from "./errors.js";
export * from "./generated/types.js";
export { Session, ClientStream, Complete, TransportClosed, SUBSCRIPTION_KEY, type Handler, type Notification, type Peer, type RequestContext, type Transport, type TransportSink } from "./jsonrpc/session.js";
export { SchemaValidator, defValidator, loadSchema, schemaBoundsProblem, iterSubschemas, SchemaBoundsError, MAX_SCHEMA_DEPTH, MAX_SUBSCHEMAS, schemaPath, validateDef, fieldPath, bestIssue, isMultipleOf, type Issue } from "./schema.js";
export { DeviceServer, summaryMatches, textScore, unknownDevice, wordScore, type DeviceServerOptions, type ExtensionHandler } from "./server/server.js";
export { Device, DescriptionError, DEVICE_KINDS, type ActionOptions, type DeviceKind, type DeviceOptions, type PropertyOptions } from "./server/device.js";
export { Canceled, DeviceFault, Reading, type ActionContext, type Reconciled } from "./server/context.js";
export { arrayOf, bool, int, num, objectOf, range, str, type Schema } from "./server/schemas.js";
export { Principal, PolicyTable, defaultPolicy, gatewayPolicy, tokenDigest, type Policy, type PolicyBound, type PolicyDocument, type PolicyPrincipalDocument } from "./server/authority.js";
export { JournalStore, MemoryStore, StoreError, StoreSyncError, type Store } from "./server/store.js";
export { ResourceTopology, effectiveDigest, schemaDigest, type TopologySpec } from "./server/topology.js";
export { BlobStore, StreamManager, decodeWsBinaryFrame, decodeWsBinaryFrameExact, encodeWsBinaryFrame, httpOctetGetBlob, httpOctetPullFrame, httpOctetPutBlob, serveHttpOctet, type DeliveryMode, type DropPolicy, type OctetListener, type SinkConsumer, type SinkStopHook, type StreamDirection } from "./server/streams.js";
export { ManualStore, STANDARD_CHAPTERS, DEVICE_MD_FORMAT, PROVENANCES, filterSectionForScope, loadManualFile, parseManualMarkdown, renderDeviceMd, synthesizeDeviceConstraints, validateDeviceMd, wireManualSection, type ManualDocument, type ManualFormat, type ManualProvenance, type ManualSection, type ManualSynthContext } from "./server/manuals.js";
export { ElicitationManager, ELICITATION_META_KEY, type PendingElicitation } from "./server/elicitation.js";
export { evalExpr, evaluate, reference, resolve, DEFAULT_PROGRAM_LIMITS, type ProgramLimits } from "./server/programs.js";
export { admitArguments, checkUnits } from "./server/validation.js";
export { UNITS, compatible, convert, lookupUnit, parseCompound, type Unit } from "./units.js";
export { LineTransport } from "./transport/stream.js";
export { memoryPair } from "./transport/memory.js";
export { spawnServer, stdioServerTransport } from "./transport/stdio.js";
export { connectSocket, listenTcp, listenUnix } from "./transport/socket.js";
export { connectTls, extractPeerCert, listenTls, type PeerCertInfo, type TlsClientOptions, type TlsServerOptions } from "./transport/tls.js";
export { connectWebSocket, listenWebSocket, WsTransport } from "./transport/websocket.js";
export { listenHttp, type HttpListener, type HttpServerOptions, type VerifyTokenResult } from "./transport/http.js";
export {
  CLOCK_DOMAINS,
  FAILSAFE_ACTIONS,
  REALTIME_EXT_ID,
  REALTIME_EXT_KEY,
  RealtimeChannelSpec,
  RealtimeExtension,
  SafetyBarrier,
  decodeRtFrame,
  encodeRtFrame,
  type ClockDomain,
  type DecodedRtFrame,
  type FailsafeAction,
  type RealtimeChannelSpecOptions,
  type RealtimeChannelState,
  type SafetyBarrierOptions,
} from "./extensions/realtime.js";
export {
  RT_FLAG_ACK,
  RT_FLAG_ACK_REQ,
  RT_FLAG_CLAMPED,
  RT_FLAG_FAILSAFE,
  RT_VER_V2,
  SHM_HEADER_SIZE,
  SHM_MAGIC,
  SHM_MAX_AXES,
  SHM_SLOT_SIZE,
  SHM_VERSION,
  ShmRealtimeRing,
  UdpRealtimeClient,
  UdpRealtimeEndpoint,
  crc32c,
  decodeRtFrameV2,
  encodeRtFrameV2,
} from "./extensions/rt-transports.js";
export { clockSnapshot, rtRuntimeProfile, type ClockSnapshot } from "./clock.js";
export { BrowserClient, BrowserHttpTransport, BrowserWebSocketTransport, type BrowserClientOptions } from "./browser/client.js";
export * from "./gateway/index.js";
export { AgentBridge, OperationJournal, type AgentBridgeOptions, type AgentToolContent, type AgentToolResult, type AgentToolSpec, type RpcCaller } from "./agent/index.js";
export { runCli, type CliIo } from "./cli/index.js";
export { SDK_PROTOCOL_VERSION, SUPPORTED_VERSIONS } from "./version.js";
