import { isBuiltin } from "node:module";
import { resolve } from "node:path";
import { Worker } from "node:worker_threads";
import type { Client } from "../client.js";
import { BhmsError } from "../errors.js";
import type { DiscoverResult, Operation } from "../generated/types.js";
import { LOOKUP_EXTENSION } from "../operation-lookup.js";
import type { Binding, Request, Reservation, Response } from "./journal-worker.js";

function uncertain(message: string): BhmsError {
  return new BhmsError("STALE", message, {
    field: "operation_key", mayHaveActed: true, retry: "after-reconcile",
    hint: "Inspect the original account, journal and equipment before issuing another command.",
  });
}

function identify(peer?: DiscoverResult): Binding {
  const ext = peer?.capabilities.extensions?.[LOOKUP_EXTENSION];
  const ops = peer?.capabilities.operations;
  if (!peer?.serverInfo.name || !peer.epoch || !peer.principal?.id || !ops?.durable ||
      !Number.isSafeInteger(ops.keyRetentionS) || ops.keyRetentionS < 86400 ||
      ext?.lookup !== true || ext.bindIdentity !== true) {
    throw new BhmsError("UNSUPPORTED", "operation journaling needs durable keys, identity binding and read-only lookup");
  }
  return { server: peer.serverInfo.name, epoch: peer.epoch, principal: peer.principal.id };
}

async function transaction(path: string, request: Request): Promise<Response> {
  if (!isBuiltin("node:sqlite")) {
    throw new BhmsError("UNSUPPORTED", "operation journaling needs a Node runtime with built-in node:sqlite");
  }
  try {
    return await new Promise<Response>((accept, reject) => {
      const worker = new Worker(new URL("./journal-worker.js", import.meta.url), {
        workerData: { path, request }, env: {}, execArgv: [],
      });
      worker.once("message", accept);
      worker.once("error", reject);
      worker.once("exit", () => reject(new Error("journal worker exited without an answer")));
    });
  } catch {
    if (request.op === "create") {
      throw new BhmsError("INTERNAL", "cannot initialize the journal in a new private file", {
        hint: "Check the directory and permissions. Open an existing journal without recreating it.",
      });
    }
    throw uncertain("could not verify the original agent journal");
  }
}

/**
 * Local SQLite journal for caller-supplied operation keys, shared with the Python bridge.
 * Requires built-in node:sqlite. Use a private local directory and keep the file across restarts.
 */
export class OperationJournal {
  // Limit concurrent workers per handle. BEGIN IMMEDIATE serializes other handles and processes.
  private tail = Promise.resolve();
  private constructor(private readonly path: string, private readonly binding: Binding) {}

  /** Initialize once with a connected client. Never overwrites an existing file. */
  static async create(path: string, client: Client): Promise<OperationJournal> {
    const file = resolve(path);
    const { binding } = await transaction(file, { op: "create", binding: identify(client.discovered) });
    return new OperationJournal(file, binding);
  }

  /** Open an existing journal. A missing file is an error. */
  static async open(path: string): Promise<OperationJournal> {
    const file = resolve(path);
    const { binding } = await transaction(file, { op: "open" });
    return new OperationJournal(file, binding);
  }

  private run(request: Request): Promise<Response> {
    const result = this.tail.then(() => transaction(this.path, request));
    this.tail = result.then(() => undefined, () => undefined);
    return result;
  }

  /** List keys in reservation order, including uncertain, refused and completed attempts. */
  async keys(): Promise<string[]> {
    const result = await this.run({ op: "keys", binding: this.binding });
    return result.keys!;
  }

  /** @internal Check again after every wait before sending a keyed command. */
  check(peer?: DiscoverResult, receipt?: Reservation): void {
    let current: Binding;
    try { current = identify(peer); }
    catch { throw uncertain("cannot verify the original journal identity and recovery capabilities"); }
    if (current.server !== this.binding.server || current.epoch !== this.binding.epoch ||
        current.principal !== this.binding.principal) throw uncertain("server, epoch or account changed");
    if (receipt) {
      const window = Math.min(receipt.retention, peer!.capabilities.operations.keyRetentionS);
      const age = BigInt(Date.now()) * 1_000_000n - receipt.issued;
      if (age < 0n || age >= BigInt(window) * 1_000_000_000n) {
        throw uncertain("cannot establish the original key retention window");
      }
    }
  }

  /** @internal Only the first caller can dispatch. A lookup never creates a reservation. */
  async prepare(peer: DiscoverResult | undefined, key: string, digest?: string): Promise<Reservation> {
    this.check(peer);
    const { receipt } = await this.run({
      op: "reserve", binding: this.binding, key, digest, retention: peer!.capabilities.operations.keyRetentionS,
    });
    if (!receipt) throw uncertain("the agent journal has no record of this key");
    if (digest !== undefined && receipt.digest !== digest) {
      throw new BhmsError("KEY_CONFLICT", "the key belongs to another intent", {
        field: "operation_key", retry: "never", hint: "Inspect the original operation with bhms_operation.",
      });
    }
    return receipt;
  }
}

export function verifyReceipt(receipt: Reservation, op?: Operation): void {
  if (!op || op.operationKey !== receipt.key || op.keyOrigin !== "client" || op.requestDigest !== receipt.digest) {
    throw uncertain("operation does not match the saved intent");
  }
}
