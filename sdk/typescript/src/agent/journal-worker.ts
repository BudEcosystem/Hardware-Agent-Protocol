/**
 * One local SQLite transaction, compatible with bhms.bridges.OperationJournal.
 * A lock wait or synchronous disk flush must not stall the agent's event loop.
 * The worker receives only identity and receipt metadata, never a client.
 */
import { closeSync, openSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { parentPort, workerData } from "node:worker_threads";

export type Binding = { server: string; epoch: string; principal: string };
export type Reservation = { key: string; digest: string; issued: bigint; retention: number; first: boolean };
export type Request =
  | { op: "create"; binding: Binding }
  | { op: "open" }
  | { op: "keys"; binding: Binding }
  | { op: "reserve"; binding: Binding; key: string; digest?: string; retention: number };

export type Response = { binding: Binding; keys?: string[]; receipt?: Reservation };

// The package also builds with Node 20's types. Load SQLite only in this worker.
type Row = Record<string, unknown>;
type Param = string | number | bigint;
interface Database {
  exec(sql: string): void;
  close(): void;
  prepare(sql: string): {
    run(...args: Param[]): void;
    all(...args: Param[]): Row[];
    get(...args: Param[]): Row | undefined;
    setReadBigInts(enabled: boolean): void;
  };
}

function readBinding(db: Database): Binding {
  const rows = db.prepare("SELECT server, epoch, principal FROM binding").all();
  if (rows.length !== 1) throw new Error("invalid journal binding");
  const { server, epoch, principal } = rows[0];
  if (typeof server !== "string" || !server || typeof epoch !== "string" || !epoch ||
      typeof principal !== "string" || !principal) throw new Error("invalid journal identity");
  return { server, epoch, principal };
}

function reserve(db: Database, req: Extract<Request, { op: "reserve" }>): Reservation | undefined {
  const stmt = db.prepare("SELECT digest, issued_ns, retention_s FROM intents WHERE key=?");
  stmt.setReadBigInts(true); // Python timestamps in ns exceed Number.MAX_SAFE_INTEGER.
  const existing = stmt.get(req.key);
  if (existing) {
    const { digest, issued_ns: issued, retention_s } = existing;
    const retention = Number(retention_s);
    if (typeof digest !== "string" || !/^sha256:[a-f0-9]{64}$/.test(digest) ||
        typeof issued !== "bigint" || typeof retention_s !== "bigint" ||
        !Number.isSafeInteger(retention) || retention < 86400) throw new Error("invalid receipt");
    return { key: req.key, digest, issued, retention, first: false };
  }
  if (req.digest === undefined) return undefined; // lookup alone cannot reserve a new key
  const issued = BigInt(Date.now()) * 1_000_000n;
  db.prepare("INSERT INTO intents(key, digest, issued_ns, retention_s) VALUES(?,?,?,?)")
    .run(req.key, req.digest, issued, req.retention);
  return { key: req.key, digest: req.digest, issued, retention: req.retention, first: true };
}

function execute(path: string, req: Request): Response {
  const { DatabaseSync } = createRequire(import.meta.url)("node:sqlite") as { DatabaseSync: new (path: string) => Database };
  if (req.op === "create") closeSync(openSync(path, "wx", 0o600));
  const db = new DatabaseSync(pathToFileURL(path).href + "?mode=rw");
  try {
    db.exec("PRAGMA busy_timeout=2000; PRAGMA synchronous=FULL");
    db.exec(req.op === "reserve" || req.op === "create" ? "BEGIN IMMEDIATE" : "BEGIN");
    if (req.op === "create") {
      db.exec("CREATE TABLE binding(server TEXT, epoch TEXT, principal TEXT);" +
        "CREATE TABLE intents(key TEXT PRIMARY KEY, digest TEXT NOT NULL, issued_ns INTEGER NOT NULL, retention_s INTEGER NOT NULL)");
      db.prepare("INSERT INTO binding VALUES(?,?,?)").run(req.binding.server, req.binding.epoch, req.binding.principal);
    }
    const binding = readBinding(db);
    if (req.op !== "open" && (binding.server !== req.binding.server || binding.epoch !== req.binding.epoch ||
        binding.principal !== req.binding.principal)) throw new Error("journal changed");
    const response: Response = { binding };
    if (req.op === "keys") response.keys = db.prepare("SELECT key FROM intents ORDER BY rowid").all().map(row => {
      if (typeof row.key !== "string") throw new Error("invalid key");
      return row.key;
    });
    if (req.op === "reserve") response.receipt = reserve(db, req);
    db.exec("COMMIT");
    return response;
  } finally {
    db.close(); // rollback an unfinished transaction on every failure
  }
}

const { path, request } = workerData as { path: string; request: Request };
parentPort!.postMessage(execute(path, request));
