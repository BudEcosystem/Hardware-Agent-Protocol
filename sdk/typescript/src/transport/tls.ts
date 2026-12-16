/**
 * Native TLS (`tcps://`) socket transport using `node:tls`.
 */
import tls from "node:tls";
import { createHash, X509Certificate } from "node:crypto";
import type { Peer, Transport } from "../jsonrpc/session.js";
import { LineTransport } from "./stream.js";
import { BearerGate, LOOPBACK, type Listener } from "./socket.js";

export interface TlsServerOptions {
  cert: string | Buffer;
  key: string | Buffer;
  ca?: string | Buffer;
  requestCert?: boolean;
  rejectUnauthorized?: boolean;
  token?: string;
  principal?: string;
  scopes?: string[];
  maxMessageBytes?: number;
}

export interface TlsClientOptions {
  ca?: string | Buffer;
  cert?: string | Buffer;
  key?: string | Buffer;
  rejectUnauthorized?: boolean;
  servername?: string;
  /** Require this SHA-256 SubjectPublicKeyInfo fingerprint in addition to normal TLS verification. */
  spkiFingerprint?: string;
  maxMessageBytes?: number;
}

export interface PeerCertInfo {
  fingerprint: string;
  cn?: string;
  subject?: string;
  authorized: boolean;
}

/** Extract peer client certificate SHA-256 fingerprint (`sha256:...`), CN, and subject from a TLS socket. */
export function extractPeerCert(socket: unknown): PeerCertInfo | undefined {
  if (!socket || typeof socket !== "object" || typeof (socket as tls.TLSSocket).getPeerCertificate !== "function") {
    return undefined;
  }
  const tlsSock = socket as tls.TLSSocket;
  const cert = tlsSock.getPeerCertificate(false);
  if (!cert || !cert.raw || cert.raw.length === 0) return undefined;
  const fingerprint = "sha256:" + createHash("sha256").update(cert.raw).digest("hex");
  const rawCn = cert.subject?.CN;
  const cn = typeof rawCn === "string"
    ? rawCn
    : Array.isArray(rawCn) && typeof rawCn[0] === "string"
      ? rawCn[0]
      : undefined;
  const subject = cert.subject
    ? Object.entries(cert.subject)
        .flatMap(([k, v]) => (Array.isArray(v) ? v.map((x) => `${k}=${x}`) : [`${k}=${v}`]))
        .join(",") || undefined
    : undefined;
  return {
    fingerprint,
    ...(cn ? { cn } : {}),
    ...(subject ? { subject } : {}),
    authorized: Boolean(tlsSock.authorized),
  };
}

/** Verify the peer on the same connection that will carry credentials, before sending application data. */
export function clientTlsOptions(options: TlsClientOptions) {
  const { ca, cert, key, servername, rejectUnauthorized = true, spkiFingerprint: pin } = options;
  const base = { ca, cert, key, servername, rejectUnauthorized };
  if (pin === undefined) return base;
  if (typeof pin !== "string" || !/^sha256:[0-9a-f]{64}$/.test(pin)) throw new RangeError("invalid SPKI fingerprint");
  if (!rejectUnauthorized) throw new RangeError("SPKI pinning requires certificate verification");
  return {
    ...base,
    checkServerIdentity(host: string, peer: tls.PeerCertificate) {
      const error = tls.checkServerIdentity(host, peer);
      if (error) return error;
      try {
        const der = new X509Certificate(peer.raw).publicKey.export({ type: "spki", format: "der" });
        if ("sha256:" + createHash("sha256").update(der).digest("hex") === pin) return undefined;
      } catch { return new Error("cannot read the server public key"); }
      return new Error("server public key does not match the SPKI fingerprint");
    },
  };
}

function splitTarget(target: string): [string, number] {
  const raw = target.startsWith("tcps://") ? target.slice(7) : target.startsWith("tls://") ? target.slice(6) : target;
  const i = raw.lastIndexOf(":");
  if (i < 0) throw new RangeError(`expected [tcps://]host:port, got ${target}`);
  return [raw.slice(0, i).replace(/^\[|\]$/g, ""), Number(raw.slice(i + 1))];
}

/** Connect to a TLS BHMS socket (`tcps://host:port` or `host:port`). */
export function connectTls(target: string, tlsOpts: TlsClientOptions = {}): Promise<Transport> {
  const [host, port] = splitTarget(target);
  return new Promise((resolve, reject) => {
    const socket = tls.connect({
      host,
      port,
      ...clientTlsOptions(tlsOpts),
      servername: tlsOpts.servername ?? (LOOPBACK.has(host) ? "localhost" : host),
    });
    socket.once("error", reject);
    socket.once("secureConnect", () => {
      socket.off("error", reject);
      const peer: Peer = { principal: `tls:${host}:${port}`, kind: "tcp" };
      resolve(new LineTransport(socket, socket, peer, tlsOpts.maxMessageBytes, () => socket.destroy()));
    });
  });
}

/** Listen with native TLS (`tcps://`) and optional bearer token gate (`token` required off loopback unless mTLS `requestCert` verifies clients). */
export function listenTls(
  host: string,
  port: number,
  onTransport: (t: Transport) => void,
  options: TlsServerOptions,
): Promise<Listener> {
  if (!LOOPBACK.has(host) && !options.token && !(options.requestCert && options.rejectUnauthorized !== false)) {
    return Promise.reject(new RangeError(`refusing to listen on ${host} without a bearer token or mTLS client verification`));
  }
  return new Promise((resolve, reject) => {
    const sockets = new Set<tls.TLSSocket>();
    const server = tls.createServer({
      cert: options.cert,
      key: options.key,
      ca: options.ca,
      requestCert: options.requestCert ?? false,
      rejectUnauthorized: options.rejectUnauthorized ?? (options.requestCert ? true : false),
    }, (socket) => {
      sockets.add(socket);
      socket.once("close", () => sockets.delete(socket));
      const certInfo = options.requestCert ? extractPeerCert(socket) : undefined;
      const verifiedCert = certInfo?.authorized ? certInfo : undefined;
      const peer: Peer = {
        principal: options.principal ?? (verifiedCert ? `mtls:${verifiedCert.cn ?? verifiedCert.fingerprint}` : options.token ? "tls:token" : "tls:peer"),
        kind: "tcp",
        scopes: options.scopes ?? (options.token || verifiedCert ? ["admin"] : undefined),
        ...(verifiedCert ? {
          certFingerprint: verifiedCert.fingerprint,
          ...(verifiedCert.cn ? { certCn: verifiedCert.cn } : {}),
          ...(verifiedCert.subject ? { certSubject: verifiedCert.subject } : {}),
        } : {}),
      };
      const inner = new LineTransport(socket, socket, peer, options.maxMessageBytes, () => socket.destroy());
      onTransport(options.token ? new BearerGate(inner, options.token, peer) : inner);
    });
    server.once("error", reject);
    server.listen(port, host, () => {
      server.off("error", reject);
      const a = server.address() as import("node:net").AddressInfo;
      resolve({
        address: `tcps://${host}:${a.port}`,
        server,
        close: () => new Promise<void>((res) => {
          server.close(() => res());
          for (const s of sockets) s.destroy();
        }),
      });
    });
  });
}
