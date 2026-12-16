/**
 * BHMS Streamable HTTP Transport Server (BHMS v0.3/v0.4, MCP 2.0-aligned).
 *
 * - `POST /bhms` (or `/`): JSON-RPC request/response, SSE streaming for `subscriptions/listen`,
 *   HTTP 202 for `notifications/cancelled`.
 * - Honors `BHMS-Protocol-Version`, `BHMS-Method`, `BHMS-Target`, `BHMS-Exchange`, `Authorization: Bearer`,
 *   DNS-rebinding `Host` protection on loopback, and `GET /.well-known/oauth-protected-resource` (RFC 9728).
 */
import { createServer as createHttpServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { BhmsError, JsonRpcError } from "../errors.js";
import { Complete, SUBSCRIPTION_KEY, type Handler, type Peer, type RequestContext, type Session } from "../jsonrpc/session.js";
import { extractPeerCert, type TlsServerOptions } from "./tls.js";
import { SDK_PROTOCOL_VERSION } from "../version.js";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export interface HttpListener {
  address: string;
  server: Server;
  close(): Promise<void>;
}

export type VerifyTokenResult = boolean | { principal: string; scopes?: string[] } | null | undefined;

export interface HttpServerOptions {
  token?: string;
  verifyToken?: (token: string) => VerifyTokenResult | Promise<VerifyTokenResult>;
  principal?: string;
  scopes?: string[];
  allowAnonymousLoopback?: boolean;
  maxMessageBytes?: number;
  tls?: TlsServerOptions;
  oauthResourceMetadata?: Record<string, unknown>;
  path?: string;
}

function constantTimeEquals(a: string, b: string): boolean {
  const ba = Buffer.from(a);
  const bb = Buffer.from(b);
  return ba.length === bb.length && timingSafeEqual(ba, bb);
}

/** Extract normalized hostname (stripping optional port while preserving IPv6 literals). */
function extractHost(header: string | undefined): string {
  if (!header) return "";
  const h = header.trim().toLowerCase();
  if (!h) return "";
  if (h.startsWith("[")) {
    const end = h.indexOf("]");
    return end > 0 ? h.slice(0, end + 1) : "";
  }
  const first = h.indexOf(":");
  if (first >= 0 && first === h.lastIndexOf(":")) return h.slice(0, first);
  return h;
}

export async function listenHttp(
  host: string,
  port: number,
  handler: Handler,
  options: HttpServerOptions = {},
): Promise<HttpListener> {
  const isLoop = LOOPBACK_HOSTS.has(host);
  const mtlsRequired = Boolean(options.tls?.requestCert && options.tls.rejectUnauthorized !== false);
  if (!isLoop && !options.token && !options.verifyToken && !mtlsRequired) {
    throw new RangeError(`refusing unauthenticated non-loopback HTTP listener on ${host} (BHMS-SEC-001)`);
  }
  const maxBytes = options.maxMessageBytes ?? 4 * 1024 * 1024;
  const endpointPath = options.path ?? "/bhms";

  const exchanges = new Map<string, { id: string | number; abort: AbortController; token?: string; principal: string }>();
  const handleRequest = async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const rawHost = extractHost(req.headers.host);
    if (isLoop && (!rawHost || !LOOPBACK_HOSTS.has(rawHost))) {
      res.writeHead(421, { "Content-Type": "text/plain" });
      res.end("DNS rebinding host rejected");
      return;
    }

    const url = new URL(req.url ?? "/", "http://localhost");
    if (req.method === "GET" && url.pathname === "/.well-known/oauth-protected-resource") {
      if (!options.oauthResourceMetadata) {
        res.writeHead(404, { "Content-Type": "text/plain" });
        res.end("not found");
        return;
      }
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(options.oauthResourceMetadata));
      return;
    }

    if (req.method !== "POST" || (url.pathname !== endpointPath && url.pathname !== "/")) {
      res.writeHead(404, { "Content-Type": "text/plain" });
      res.end("not found");
      return;
    }

    const authHdr = req.headers.authorization;
    const token = authHdr && authHdr.toLowerCase().startsWith("bearer ") ? authHdr.slice(7).trim() || undefined : undefined;
    const certInfo = options.tls?.requestCert ? extractPeerCert(req.socket) : undefined;
    const verifiedCert = certInfo?.authorized ? certInfo : undefined;

    let authorized = false;
    let peerPrincipal = "http-anonymous";
    let peerScopes: string[] | undefined = undefined;
    let peerToken: string | undefined = undefined;

    if (token !== undefined) {
      if (options.verifyToken) {
        const verdict = await options.verifyToken(token);
        if (verdict === true) {
          authorized = true;
          peerPrincipal = options.principal ?? "ws:token";
          peerToken = token;
          // Do NOT hardcode "admin": let the server's policy resolve scopes from the token.
          peerScopes = options.scopes;
        } else if (verdict && typeof verdict === "object") {
          authorized = true;
          peerPrincipal = verdict.principal;
          peerToken = token;
          peerScopes = verdict.scopes ? [...verdict.scopes] : undefined;
        }
      } else if (options.token) {
        if (constantTimeEquals(token, options.token)) {
          authorized = true;
          peerPrincipal = options.principal ?? "token";
          peerToken = token;
          peerScopes = options.scopes ?? ["admin"];
        }
      }
      // If neither verifyToken nor token is configured, never accept an unverified bearer token or grant admin.
    } else if (verifiedCert && !options.token && !options.verifyToken) {
      authorized = true;
      peerPrincipal = options.principal ?? `mtls:${verifiedCert.cn ?? verifiedCert.fingerprint}`;
      peerScopes = options.scopes;
    } else if (isLoop && options.allowAnonymousLoopback && !options.token && !options.verifyToken) {
      authorized = true;
      peerPrincipal = options.principal ?? "http-loopback";
      peerScopes = options.scopes;
    }

    if (!authorized) {
      const hdrs: Record<string, string> = { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" };
      if (options.oauthResourceMetadata?.resource) {
        hdrs["WWW-Authenticate"] = `Bearer resource_metadata="${String(options.oauthResourceMetadata.resource)}/.well-known/oauth-protected-resource"`;
      }
      res.writeHead(401, hdrs);
      res.end(JSON.stringify({
        jsonrpc: "2.0",
        id: null,
        error: new BhmsError("UNAUTHORIZED", "missing or invalid Bearer token", { hint: "pass Authorization: Bearer <token>" }).toJsonRpc(),
      }));
      return;
    }

    const chunks: Buffer[] = [];
    let total = 0;
    for await (const chunk of req) {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      total += buf.length;
      if (total > maxBytes) {
        res.writeHead(413, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "payload too large" } }));
        return;
      }
      chunks.push(buf);
    }

    let msg: Record<string, unknown>;
    try {
      msg = JSON.parse(new TextDecoder("utf8", { fatal: true }).decode(Buffer.concat(chunks))) as Record<string, unknown>;
    } catch {
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }));
      return;
    }

    if (!msg || typeof msg !== "object" || Array.isArray(msg) || msg.jsonrpc !== "2.0" || typeof msg.method !== "string" ||
        (Object.hasOwn(msg, "id") && typeof msg.id !== "string" && !Number.isFinite(msg.id))) {
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid request" } }));
      return;
    }

    const id = msg.id as string | number;
    const method = msg.method;
    const params = (msg.params && typeof msg.params === "object" ? msg.params : {}) as Record<string, unknown>;
    const version = (params._meta as Record<string, unknown> | undefined)?.["bhms/protocolVersion"];
    const notification = !Object.hasOwn(msg, "id");

    const rawTarget = req.headers["bhms-target"];
    const targetHeader = typeof rawTarget === "string"
      ? rawTarget.trim()
      : Array.isArray(rawTarget) ? rawTarget[0]?.trim() : undefined;
    const bodyDevice = typeof params.deviceId === "string" && params.deviceId ? params.deviceId : undefined;
    const bodySub = typeof params.action === "string" && params.action ? params.action
      : typeof params.property === "string" && params.property ? params.property
      : typeof params.source === "string" && params.source ? params.source : undefined;
    const targetInvalid = targetHeader !== undefined && (
      !targetHeader || /[\r\n]/.test(targetHeader) || (
        bodyDevice !== undefined
        && targetHeader !== bodyDevice
        && !(bodySub !== undefined && targetHeader === `${bodyDevice}/${bodySub}`)
      )
    );

    const mismatch = req.headers["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json" ? "Content-Type"
      : req.headers["bhms-method"] !== method ? "BHMS-Method"
      : !req.headers["bhms-protocol-version"] || ((!notification || version !== undefined) && req.headers["bhms-protocol-version"] !== version)
        ? "BHMS-Protocol-Version"
      : targetInvalid ? "BHMS-Target" : undefined;
    if (mismatch) {
      const error = new BhmsError("INVALID_ARGUMENT", `missing or inconsistent ${mismatch}`, {
        field: mismatch, hint: `send application/json and match ${mismatch} to the JSON-RPC body`,
      });
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id: id ?? null, error: error.toJsonRpc() }));
      return;
    }

    if (notification) {
      const exchange = req.headers["bhms-exchange"];
      const active = typeof exchange === "string" ? exchanges.get(exchange) : undefined;
      if (method === "notifications/cancelled" && active && active.id === params.requestId
          && active.token === peerToken && active.principal === peerPrincipal) {
        active.abort.abort();
      }
      res.writeHead(202);
      res.end();
      return;
    }
    const abort = new AbortController();
    res.once("close", () => abort.abort());

    const peer: Peer = {
      principal: peerPrincipal,
      kind: "ws",
      ...(peerToken !== undefined ? { token: peerToken } : {}),
      ...(peerScopes !== undefined ? { scopes: peerScopes } : {}),
      ...(verifiedCert ? {
        certFingerprint: verifiedCert.fingerprint,
        ...(verifiedCert.cn ? { certCn: verifiedCert.cn } : {}),
        ...(verifiedCert.subject ? { certSubject: verifiedCert.subject } : {}),
      } : {}),
    };

    const resolvedTarget = targetHeader ?? (bodyDevice ? (bodySub ? `${bodyDevice}/${bodySub}` : bodyDevice) : undefined);
    const fakeSession = { maxMessageBytes: maxBytes } as Session;
    const ctx: RequestContext = {
      id,
      method,
      params,
      peer,
      signal: abort.signal,
      session: fakeSession,
      ...(resolvedTarget ? { target: resolvedTarget } : {}),
    };

    const respHeaders: Record<string, string> = {
      "BHMS-Protocol-Version": String((params._meta as Record<string, unknown> | undefined)?.["bhms/protocolVersion"] ?? SDK_PROTOCOL_VERSION),
      ...(resolvedTarget ? { "BHMS-Target": resolvedTarget } : {}),
    };

    try {
      const out = await handler(ctx);
      if (typeof out === "object" && Symbol.asyncIterator in out) {
        const exchange = randomBytes(24).toString("base64url");
        exchanges.set(exchange, { id, abort, token: peerToken, principal: peerPrincipal });
        const tagged = (body: Record<string, unknown>) => ({
          ...body, _meta: { ...(body._meta as object | undefined), [SUBSCRIPTION_KEY]: id },
        });
        res.writeHead(200, { ...respHeaders, "BHMS-Exchange": exchange, "Content-Type": "text/event-stream",
          "Cache-Control": "no-cache", Connection: "keep-alive" });
        try {
          for await (const item of out) {
            if (abort.signal.aborted) break;
            const message = item instanceof Complete
              ? { jsonrpc: "2.0", id, result: tagged(item.result) }
              : { jsonrpc: "2.0", method: item.method, params: tagged(item.params) };
            if (!res.write(`data: ${JSON.stringify(message)}\n\n`)) {
              await new Promise<void>((resolve) => {
                const done = () => { res.off("drain", done); abort.signal.removeEventListener("abort", done); resolve(); };
                res.once("drain", done);
                abort.signal.addEventListener("abort", done, { once: true });
              });
            }
            if (item instanceof Complete) break;
          }
        } catch (error) {
          if (!abort.signal.aborted) {
            const errObj = error instanceof BhmsError ? error.toJsonRpc() : error instanceof JsonRpcError ? error.toError()
              : new BhmsError("INTERNAL", "stream interrupted", { hint: "reconnect and check the event cursor" }).toJsonRpc();
            res.write(`data: ${JSON.stringify({ jsonrpc: "2.0", id, error: errObj })}\n\n`);
          }
        } finally {
          exchanges.delete(exchange);
          res.end();
        }
        return;
      }
      if (abort.signal.aborted) return;
      res.writeHead(200, { ...respHeaders, "Content-Type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id, result: out }));
    } catch (err) {
      const errObj = err instanceof BhmsError ? err.toJsonRpc() : err instanceof JsonRpcError ? err.toError() : new BhmsError("INTERNAL", String(err)).toJsonRpc();
      res.writeHead(200, { ...respHeaders, "Content-Type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id, error: errObj }));
    }
  };

  const serve = (req: IncomingMessage, res: ServerResponse) => {
    void handleRequest(req, res).catch(() => {
      if (!res.headersSent && !res.destroyed) res.writeHead(400);
      res.end();
    });
  };
  const server = options.tls
    ? createHttpsServer({
        cert: options.tls.cert,
        key: options.tls.key,
        ca: options.tls.ca,
        requestCert: options.tls.requestCert ?? false,
        rejectUnauthorized: options.tls.rejectUnauthorized ?? (options.tls.requestCert ? true : false),
      }, serve)
    : createHttpServer(serve);

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, () => {
      server.off("error", reject);
      resolve();
    });
  });
  const a = server.address() as import("node:net").AddressInfo;
  return {
    address: `${host}:${a.port}`,
    server,
    close: () => new Promise<void>((resolve) => {
      for (const entry of exchanges.values()) entry.abort.abort();
      server.close(() => resolve());
      server.closeAllConnections?.();
    }),
  };
}
