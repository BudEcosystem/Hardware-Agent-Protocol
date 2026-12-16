/** Route opaque image and stream references to their original authenticated peer only. */
import { createHash, randomUUID } from "node:crypto";
import { BhmsError } from "../errors.js";
import type { BlobDescriptor } from "../generated/types.js";
import type { Principal } from "../server/authority.js";
import type { BlobStore } from "../server/streams.js";
import type { CatalogEntry, GatewayCatalog, UpstreamTransport } from "./catalog.js";

export interface ForwardedBlob {
  id: string;
  sourceId: string;
  namespace: string;
  identity?: UpstreamTransport["identity"];
  recipient: string;
  uploaded?: boolean;
  mediaType: string;
  byteLength?: number;
  digest?: string;
  until: number;
}

type Payload = Record<string, unknown>;
const missing = () => new BhmsError("INVALID_ARGUMENT", "unknown or expired blob", { field: "blobId" });
const invalid = () => new BhmsError("INTERNAL", "upstream blob failed integrity checks", { field: "blobId", hint: "discard this blob and inspect the upstream source" });

export class GatewayBlobs {
  private readonly routes = new Map<string, ForwardedBlob>();
  private readonly original = new WeakMap<ForwardedBlob, UpstreamTransport>();

  constructor(private readonly catalog: GatewayCatalog, private readonly local: BlobStore) {}

  register(ref: ForwardedBlob, up?: UpstreamTransport): void {
    if (ref.until <= Date.now() || (!up && !ref.identity)) return;
    if (up) this.original.set(ref, up);
    this.routes.delete(ref.id);
    this.routes.set(ref.id, ref);
    if (this.routes.size > 4096) this.routes.delete(this.routes.keys().next().value!);
  }

  /** Snapshot the mapping alongside action results. No image transfer occurs until a blobs/read. */
  project(value: unknown, namespace: string, up: UpstreamTransport, recipient: string, refs: ForwardedBlob[] = []): unknown {
    const visit = (node: unknown): unknown => {
      if (!node || typeof node !== "object") return node;
      if (Array.isArray(node)) return node.map(visit);
      const source = node as Payload;
      const out: Payload = Object.fromEntries(Object.entries(source).map(([k, v]) => [k, visit(v)]));
      if (typeof source.blobId === "string" && source.blobId && source.blobId.length <= 128 &&
          typeof source.mediaType === "string") {
        const expiration = typeof source.expiresAt === "string" ? Date.parse(source.expiresAt) : NaN;
        const ref: ForwardedBlob = {
          id: "gblob-" + randomUUID(), sourceId: source.blobId, namespace, identity: up.identity, recipient,
          mediaType: source.mediaType,
          byteLength: typeof source.byteLength === "number" ? source.byteLength : undefined,
          digest: typeof source.digest === "string" ? source.digest : undefined,
          until: Number.isFinite(expiration) ? expiration : Date.now() + this.local.defaultTtlMs,
        };
        out.blobId = ref.id;
        refs.push(ref);
        this.register(ref, up);
      }
      return out;
    };
    return visit(value);
  }

  private peer(ref: ForwardedBlob): UpstreamTransport {
    const up = this.catalog.upstreamFor(ref.namespace);
    if (!up || (ref.identity ? ref.identity.epoch !== up.identity?.epoch || ref.identity.name !== up.identity.name ||
      ref.identity.principal !== up.identity.principal
      : up !== this.original.get(ref))) {
      throw new BhmsError("DEVICE_UNAVAILABLE", "the server that issued the blob is unavailable");
    }
    return up;
  }

  private find(id: string): ForwardedBlob | undefined {
    const ref = this.routes.get(id);
    if (ref && ref.until <= Date.now()) { this.routes.delete(id); return; }
    return ref;
  }

  async write(owner: Principal, deviceId: string, data: Buffer, mediaType: string, ttlMs?: number): Promise<BlobDescriptor> {
    const entry = this.catalog.resolveDevice(deviceId);
    if (entry.status === "offline") throw new BhmsError("DEVICE_UNAVAILABLE", "blob destination offline");
    if (data.length > this.local.maxBytes) throw new BhmsError("OUT_OF_RANGE", "blob too large", { field: "dataBase64" });
    const result = await entry.upstream.call("blobs/write", {
      dataBase64: data.toString("base64"), mediaType, targetDeviceId: entry.localId, ...(ttlMs === undefined ? {} : { ttlMs }),
    });
    if (this.catalog.get(deviceId)?.upstream !== entry.upstream) {
      throw new BhmsError("DEVICE_UNAVAILABLE", "destination changed during blob transfer");
    }
    const blob = result.blob as BlobDescriptor;
    if (!blob || blob.mediaType !== mediaType || blob.byteLength !== data.length ||
        blob.digest !== "sha256:" + createHash("sha256").update(data).digest("hex")) throw invalid();
    const refs: ForwardedBlob[] = [];
    const descriptor = this.project(blob, entry.namespace, entry.upstream, owner.id, refs) as BlobDescriptor;
    if (refs.length !== 1 || refs[0].id !== descriptor.blobId) throw invalid();
    refs[0].uploaded = true;
    return descriptor;
  }

  /** Translate only the conventional blobId member. Other strings are application data. */
  argumentsFor(owner: Principal, entry: CatalogEntry, value: unknown): unknown {
    const visit = (node: unknown): unknown => {
      if (!node || typeof node !== "object") return node;
      if (Array.isArray(node)) return node.map(visit);
      return Object.fromEntries(Object.entries(node).map(([key, item]) => {
        if (key !== "blobId" || typeof item !== "string") return [key, visit(item)];
        // An upstream-local ID does not establish that this caller received the image.
        const ref = this.find(item);
        if (!ref || (!owner.admin && ref.recipient !== owner.id) || ref.namespace !== entry.namespace ||
            this.peer(ref) !== entry.upstream) throw missing();
        this.register(ref, entry.upstream);
        return [key, ref.sourceId];
      }));
    };
    return visit(value);
  }

  async read(owner: Principal, id: string, offset?: number, length?: number): Promise<{ blob: BlobDescriptor; data: Buffer }> {
    const ref = this.find(id);
    if (!ref) return this.local.read(id, offset, length);
    if (owner.id !== ref.recipient && !owner.admin) throw missing();
    const up = this.peer(ref);
    const response = await up.call("blobs/read", { blobId: ref.sourceId,
      ...(offset !== undefined ? { offset } : {}), ...(length !== undefined ? { length } : {}) });
    if (this.peer(ref) !== up || this.find(id) !== ref) throw missing();
    const blob = response.blob as BlobDescriptor;
    const encoded = response.dataBase64;
    if (!blob || blob.blobId !== ref.sourceId || blob.mediaType !== ref.mediaType ||
        !Number.isSafeInteger(blob.byteLength) || blob.byteLength < 0 ||
        (ref.byteLength !== undefined && blob.byteLength !== ref.byteLength) ||
        !/^sha256:[0-9a-f]{64}$/.test(blob.digest) || (ref.digest && blob.digest !== ref.digest) ||
        typeof encoded !== "string") throw invalid();
    const start = offset ?? 0;
    const size = Math.min(blob.byteLength - start, length ?? blob.byteLength);
    if (size < 0 || size > this.local.maxBytes || encoded.length !== 4 * Math.ceil(size / 3)) throw invalid();
    const data = Buffer.from(encoded, "base64");
    if (data.length !== size || data.toString("base64") !== encoded) throw invalid();
    if (size === blob.byteLength && "sha256:" + createHash("sha256").update(data).digest("hex") !== blob.digest) {
      throw invalid();
    }
    ref.digest = blob.digest;
    ref.byteLength = blob.byteLength;
    this.register(ref, up); // only a successful authorized access refreshes the route
    return { blob: { ...blob, blobId: id }, data };
  }

  async delete(owner: Principal, id: string): Promise<boolean> {
    const ref = this.find(id);
    if (!ref) return this.local.delete(id, { principalId: owner.id, isAdmin: owner.admin });
    // A camera's output belongs to its producer. Receiving an image does not grant deletion rights.
    if (!owner.admin && (!ref.uploaded || ref.recipient !== owner.id)) {
      throw new BhmsError("UNAUTHORIZED", "only the blob creator or an admin may delete it");
    }
    const result = await this.peer(ref).call("blobs/delete", { blobId: ref.sourceId });
    this.routes.delete(id);
    return result.deleted === true;
  }
}
