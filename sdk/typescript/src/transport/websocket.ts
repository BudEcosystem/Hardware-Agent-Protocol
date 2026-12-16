/**
 * WebSocket transport (spec/bhms/02-transports.md §2.3), built on the `ws` package (an optional dependency).
 *
 * One JSON-RPC message per text frame and the subprotocol `bhms` (BHMS-TRN-030). A server reachable from anything but
 * loopback must require `Authorization: Bearer <token>` on the upgrade and reject it with HTTP 401 otherwise
 * (BHMS-TRN-031): {@link listenWebSocket} refuses a non-loopback host unless a `token` is configured (and TLS is then the
 * operator's responsibility, BHMS-SEC-004 — terminate it in front of this listener). With a `token`, a missing or wrong
 * bearer is rejected on loopback too unless `allowAnonymousLoopback` is enabled. That option passes headerless peers
 * with no scopes to a server that authenticates each request; it never grants a transport principal privileges.
 *
 * `ws` is loaded lazily so that stdio-only users need not install it.
 *
 * Thread-safety: single event loop.
 */
import { createServer as createHttpServer, type IncomingMessage, type ServerResponse, type Server } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import { timingSafeEqual } from "node:crypto";
import type { Duplex } from "node:stream";
import type { Peer, Transport, TransportSink } from "../jsonrpc/session.js";
import { DEFAULT_MAX_MESSAGE_BYTES, UTF8 } from "./stream.js";
import { LOOPBACK } from "./socket.js";
import { clientTlsOptions, extractPeerCert, type TlsClientOptions } from "./tls.js";

type WsModule = typeof import("ws");
let wsModule: WsModule | undefined;
async function loadWs(): Promise<WsModule> {
  wsModule ??= (await import("ws")) as WsModule;
  return wsModule;
}

export const SUBPROTOCOL = "bhms";

type WebSocketLike = import("ws").WebSocket;

export class WsTransport implements Transport {
  private sink?: TransportSink;
  onBinary?: (data: Buffer) => void;
  constructor(private readonly socket: WebSocketLike, readonly peer: Peer, readonly maxMessageBytes: number, onBinary?: (data: Buffer) => void) {
    this.onBinary = onBinary;
  }

  start(sink: TransportSink): void {
    this.sink = sink;
    this.socket.on("message", (data, isBinary) => {
      const bytes = Array.isArray(data) ? Buffer.concat(data) : Buffer.from(data as Buffer);
      if (isBinary) {
        if (this.onBinary) this.onBinary(bytes);
        return; // BHMS-TRN-030: without a binary handler, ignore/reject non-RPC binary frames
      }
      if (bytes.length > this.maxMessageBytes) { sink.oversize(); return; }
      let text: string;
      try { text = UTF8.decode(bytes); } catch { sink.invalidUtf8(); return; }
      sink.message(text);
    });
    this.socket.on("close", () => sink.closed());
    this.socket.on("error", (e) => sink.closed(e));
  }

  send(text: string): Promise<void> {
    return new Promise((resolve, reject) => {
      this.socket.send(text, (err) => (err ? reject(err) : resolve()));
    });
  }

  sendBinary(data: Buffer): Promise<void> {
    return new Promise((resolve, reject) => {
      this.socket.send(data, { binary: true }, (err) => (err ? reject(err) : resolve()));
    });
  }

  close(): Promise<void> {
    return new Promise((resolve) => {
      if (this.socket.readyState === this.socket.CLOSED) { resolve(); return; }
      this.socket.once("close", () => resolve());
      this.socket.close();
      setTimeout(() => { this.socket.terminate(); }, 1000).unref();
    });
  }
}

/** Connect to `ws://host:port/path` or `wss://host:port/path` as a client, negotiating the `bhms` subprotocol. */
export async function connectWebSocket(
  url: string,
  options: { token?: string; maxMessageBytes?: number; tls?: TlsClientOptions; onBinary?: (data: Buffer) => void } = {},
): Promise<WsTransport> {
  if (options.tls?.spkiFingerprint !== undefined && new URL(url).protocol !== "wss:") {
    throw new RangeError("WebSocket SPKI pinning requires wss://");
  }
  if (options.token && url.startsWith("ws:") && !LOOPBACK.has(new URL(url).hostname.replace(/^\[|\]$/g, ""))) {
    throw new RangeError("credentials require TLS or a local transport (BHMS-SEC-007)");
  }
  const { WebSocket } = await loadWs();
  const max = options.maxMessageBytes ?? DEFAULT_MAX_MESSAGE_BYTES;
  const socket = new WebSocket(url, SUBPROTOCOL, {
    maxPayload: max,
    headers: options.token ? { Authorization: `Bearer ${options.token}` } : undefined,
    ...(options.tls ? clientTlsOptions(options.tls) : {}),
    // A fresh handshake checks the current pin even if another caller has previously connected to the host.
    ...(options.tls?.spkiFingerprint !== undefined ? { agent: false } : {}),
  });
  await new Promise<void>((resolve, reject) => {
    socket.once("open", () => resolve());
    socket.once("error", reject);
    socket.once("unexpected-response", (_req, res) => reject(new Error(`WebSocket upgrade rejected: HTTP ${res.statusCode}`)));
  });
  if (socket.protocol !== SUBPROTOCOL) {
    socket.terminate();
    throw new Error(`server did not negotiate the "${SUBPROTOCOL}" subprotocol`);
  }
  return new WsTransport(socket, { principal: `ws:${url}`, kind: "ws" }, max, options.onBinary);
}

export interface WsListener {
  close(): Promise<void>;
  address: string;
  server: Server;
}

function bearerOk(req: IncomingMessage, token: string): boolean {
  const header = req.headers.authorization ?? "";
  const m = /^Bearer (.+)$/.exec(header);
  if (!m) return false;
  const a = Buffer.from(m[1]);
  const b = Buffer.from(token);
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * Listen for WebSocket clients. `token` makes the bearer check mandatory (required off loopback, BHMS-TRN-031); the peer is
 * then `ws:token` with `scopes` (default `admin`). `allowAnonymousLoopback` permits a headerless loopback upgrade only;
 * its requests still need authentication by the session handler. `verifyToken` replaces the single-token check with the caller's own
 * (e.g. a policy table): the peer carries the presented token so the server can resolve its principal per request.
 */
export async function listenWebSocket(
  host: string,
  port: number,
  onTransport: (t: Transport) => void,
  options: { allowAnonymousLoopback?: boolean; token?: string; verifyToken?: (token: string) => boolean | { principal: string; scopes?: string[] } | null | undefined; scopes?: string[]; maxMessageBytes?: number; path?: string; allowedOrigins?: readonly string[]; tls?: { cert: string | Buffer; key: string | Buffer; ca?: string | Buffer; requestCert?: boolean; rejectUnauthorized?: boolean }; onBinary?: (t: WsTransport, data: Buffer) => void } = {},
): Promise<WsListener> {
  const mtlsRequired = Boolean(options.tls?.requestCert && options.tls.rejectUnauthorized !== false);
  if (!LOOPBACK.has(host) && !options.token && !options.verifyToken && !mtlsRequired) {
    throw new RangeError(`refusing to listen on ${host} without a bearer token or mTLS client verification (BHMS-TRN-031)`);
  }
  const { WebSocketServer } = await loadWs();
  const max = options.maxMessageBytes ?? DEFAULT_MAX_MESSAGE_BYTES;
  const onHttp = (_req: IncomingMessage, res: ServerResponse): void => {
    res.writeHead(426, { "Content-Type": "text/plain" });
    res.end("BHMS WebSocket endpoint");
  };
  const http = options.tls
    ? createHttpsServer({
        cert: options.tls.cert,
        key: options.tls.key,
        ca: options.tls.ca,
        requestCert: options.tls.requestCert ?? false,
        rejectUnauthorized: options.tls.rejectUnauthorized ?? (options.tls.requestCert ? true : false),
      }, onHttp)
    : createHttpServer(onHttp);
  const wss = new WebSocketServer({
    noServer: true,
    maxPayload: max,
    handleProtocols: (protocols) => (protocols.has(SUBPROTOCOL) ? SUBPROTOCOL : false),
  });
  http.on("upgrade", (req: IncomingMessage, socket: Duplex, head: Buffer) => {
    if (options.path && req.url !== options.path) { socket.write("HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n"); socket.destroy(); return; }
    const origin = req.headers.origin;
    if (origin !== undefined && !options.allowedOrigins?.includes(origin)) {
      socket.write("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    const bearer = /^Bearer (.+)$/.exec(req.headers.authorization ?? "")?.[1];
    const certInfo = options.tls?.requestCert ? extractPeerCert(socket) : undefined;
    const verifiedCert = certInfo?.authorized ? certInfo : undefined;
    const anonymous = options.allowAnonymousLoopback && LOOPBACK.has(host) && req.headers.authorization === undefined && !verifiedCert;
    let verifiedObj: { principal: string; scopes?: string[] } | undefined;
    let tokenOk = false;
    if (options.verifyToken) {
      if (bearer !== undefined) {
        const v = options.verifyToken(bearer);
        if (v === true) tokenOk = true;
        else if (v && typeof v === "object") { tokenOk = true; verifiedObj = v; }
      }
    } else if (options.token) {
      tokenOk = bearerOk(req, options.token);
    } else {
      tokenOk = true;
    }
    const mtlsOk = Boolean(verifiedCert && !options.token && !options.verifyToken);
    if (!anonymous && !mtlsOk && !tokenOk) {
      socket.write("HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    // BHMS-TRN-030: the bhms subprotocol is required; an upgrade that does not offer it is refused at the handshake
    const offered = String(req.headers["sec-websocket-protocol"] ?? "").split(",").map((p) => p.trim());
    if (!offered.includes(SUBPROTOCOL)) {
      socket.write("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    wss.handleUpgrade(req, socket, head, (ws) => {
      if (ws.protocol !== SUBPROTOCOL) { ws.close(1002, "subprotocol bhms required"); return; }
      const certFields = verifiedCert ? {
        certFingerprint: verifiedCert.fingerprint,
        ...(verifiedCert.cn ? { certCn: verifiedCert.cn } : {}),
        ...(verifiedCert.subject ? { certSubject: verifiedCert.subject } : {}),
      } : {};
      // with `verifyToken` the server's policy maps the bearer token to a principal on every request, so the peer carries it
      const peer: Peer = anonymous
        ? { principal: "ws:anonymous", kind: "ws", scopes: [] }
        : mtlsOk
          ? { principal: `mtls:${verifiedCert!.cn ?? verifiedCert!.fingerprint}`, kind: "ws", ...(options.scopes ? { scopes: options.scopes } : {}), ...certFields }
          : options.verifyToken
            ? { principal: verifiedObj?.principal ?? "ws:token", kind: "ws", token: bearer, ...(verifiedObj?.scopes ? { scopes: [...verifiedObj.scopes] } : {}), ...certFields }
            : { principal: options.token ? "ws:token" : "ws:loopback", kind: "ws", token: bearer, scopes: options.scopes ?? ["admin"], ...certFields };
      const transport = new WsTransport(ws, peer, max);
      if (options.onBinary) transport.onBinary = (data) => options.onBinary!(transport, data);
      onTransport(transport);
    });
  });
  await new Promise<void>((resolve, reject) => {
    http.once("error", reject);
    http.listen(port, host, () => { http.off("error", reject); resolve(); });
  });
  const a = http.address() as import("node:net").AddressInfo;
  return {
    address: `${host}:${a.port}`,
    server: http,
    close: () => new Promise<void>((resolve) => {
      for (const c of wss.clients) c.terminate();
      http.close(() => resolve());
      http.closeAllConnections?.();
    }),
  };
}
