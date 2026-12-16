/**
 * Durable state of a device server: an append-only JSON-lines journal with `fsync` on every commit that matters.
 *
 * What is stored: the server `epoch`, every operation record (full `Operation`, history and the private admission data a
 * restart needs), the server-wide lease **fence counter**, and the event log. A file line is one record
 * `{"k": "hdr"|"op"|"fence"|"ev", ...}`; for operations the last line of an id wins.
 *
 * Durability boundary (BHMS-OPS-003, BHMS-LSE-003), the same as the Python journal's: every write is appended before it
 * returns (so a process crash loses nothing: the line is in the OS page cache), and the file is `fsync`ed where a power
 * loss must not lose it: the `dispatching` record, *before* a command can reach the device (the
 * fsync covers every earlier line, so the `accepted` line of the same operation too), and the fence counter before the
 * lease that uses it exists. `accepted` (queued, never dispatched: rejected after a restart), completions (a lost
 * completion recovers as `unknown`, the safe direction), programs (content-addressed; a run's `dispatching` fsync covers
 * its program line) and events (hints, re-derivable from operations) are appended without fsync. A thrown
 * {@link StoreError} means nothing was committed and the caller must not dispatch. A torn final line (crash mid-write) is ignored and truncated on the next open; the file
 * is compacted (latest record per operation, pruned by retention) on every open through write-temp, fsync, rename.
 *
 * {@link MemoryStore} has the same interface and no persistence: a server using it is `durable: false` and presents a
 * new epoch on every start (BHMS-OPS-034).
 *
 * Mutations run on one event loop. Action intents can append and then await syncAsync() before acknowledgement
 * or execution. The descriptor stays open until every outstanding fsync callback has returned.
 */
import { spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { closeSync, existsSync, fsync, fsyncSync, mkdirSync, openSync, readdirSync, readSync, realpathSync, renameSync, statSync, unlinkSync, writeSync } from "node:fs";
import net from "node:net";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import type { Event, HistoryEntry, Operation } from "../generated/types.js";
import type { Principal } from "./authority.js";

export class StoreError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "StoreError";
  }
}

/**
 * The record was written but could not be made durable (its `fsync` failed): it is in the journal, and after a power loss
 * it may or may not be. For a `dispatching` record nothing may be dispatched; the operation ends `failed` with
 * `mayHaveActed: false` (BHMS-OPS-003), as in the Python SDK.
 */
export class StoreSyncError extends StoreError {
  constructor(message: string) {
    super(message);
    this.name = "StoreSyncError";
  }
}

/** A reservation is written atomically in the operation's journal record. */
export interface BudgetCharge { budgetId: string; amount: number; atMs: number }
export interface BudgetReservation extends BudgetCharge { principal: string; operationId: string }

class Reservations {
  private readonly rows = new Map<string, BudgetReservation>();
  all(): BudgetReservation[] { return structuredClone([...this.rows.values()]); }
  put(row: BudgetReservation): void { this.rows.set(JSON.stringify([row.principal, row.budgetId, row.operationId]), structuredClone(row)); }
  update(rec: StoredOperation): void {
    const op = rec.op;
    const released = op.state === "rejected" || (op.state === "failed" && op.error?.mayHaveActed === false)
      || (op.state === "canceled" && op.effect === "none");
    for (const charge of rec.budgetCharges ?? []) {
      const row = { ...charge, principal: rec.principal, operationId: rec.id };
      if (released) this.rows.delete(JSON.stringify([row.principal, row.budgetId, row.operationId]));
      else this.put(row);
    }
  }
}

/** Everything about an operation that must survive a restart. */
export interface StoredOperation {
  id: string;
  principal: string;
  /** The wire `Operation` without `history`. */
  op: Operation;
  history: HistoryEntry[];
  resources: string[];
  /** `effect` class of the action (`none`, `reversible`, ...): decides inhibition (BHMS-OPS-042). */
  effectClass: string;
  cancelSupported: boolean;
  onLeaseLoss: "finish" | "cancel" | "hold";
  completionEvidence: string;
  maxDurationMs: number;
  /** Arguments as admitted (defaults applied, quantities unwrapped); what the handler receives. */
  admitted: Record<string, unknown>;
  budgetCharges?: BudgetCharge[];
  inhibitionLifted?: boolean;
  /** Caller-visible description required at dispatch, including after bus waits. */
  descriptionDigest?: string;
  /** Absolute wall-clock deadline in epoch milliseconds. */
  deadlineMs?: number;
  transactionRead?: boolean;
  /** Null until a program step finishes. Older journals omit this field. */
  lastCompletedStep?: number | null;
  /** Admitted permissions and device contracts for a resumable program. */
  programContext?: {
    authority: Pick<Principal, "scopes" | "bounds" | "gateway" | "budgets">;
    equipment: Record<string, string>;
  };
}

/** A registered program (BHMS-PRG-020): immutable, content-addressed. */
export interface StoredProgram {
  digest: string;
  program: Record<string, unknown>;
  info: Record<string, unknown>;
}

export interface LoadedState {
  programs: StoredProgram[];
  ops: StoredOperation[];
  events: Event[];
  fence: number;
  meta?: Record<string, string>;
}

/** An upstream cursor is committed in the same record as the event it produced. */
export interface EventCheckpoint { key: string; value: string }

export interface Store {
  readonly durable: boolean;
  readonly epoch: string;
  /** Whether writes can currently be committed (false after `setWritable(false)` or an I/O failure). */
  readonly writable: boolean;
  /** Take any exclusive ownership of the underlying storage; awaited before `load()`. */
  acquire?(): Promise<void>;
  load(): LoadedState;
  budgetReservations(): BudgetReservation[];
  /** Commit an operation record; `sync` makes it survive a power loss before this returns (the `dispatching` record). */
  writeOp(rec: StoredOperation, sync: boolean): void;
  writeFence(n: number): void;
  /** Force everything written so far onto stable storage; throws {@link StoreSyncError} when that fails. */
  sync(): void;
  /** Cover all preceding appends. A missing implementation requires synchronous writeOp(..., true). */
  syncAsync?(): Promise<void>;
  writeProgram(p: StoredProgram): void;
  writeEvent(ev: Event, checkpoint?: EventCheckpoint): void;
  metaGet?(key: string): string | undefined;
  metaSet?(key: string, value: string): void;
  metaDelete?(key: string): void;
  metaPrefix?(prefix: string): Record<string, string>;
  setWritable(writable: boolean): void;
  /** True when a write can be committed now (retries after an I/O failure). */
  probeWritable(): boolean;
  /** Drop settled operations last updated before `cutoffMs`. Event retention has its own cutoff. */
  prune(cutoffMs: number): string[];
  /** Drop events recorded before `cutoffMs` (the event log's retention, BHMS-EVT-012). */
  pruneEvents(cutoffMs: number): void;
  close(): void | Promise<void>;
}

function newEpoch(): string {
  return randomBytes(8).toString("hex");
}

export class MemoryStore implements Store {
  readonly durable = false;
  readonly epoch = newEpoch();
  private ops = new Map<string, StoredOperation>();
  private readonly reservations = new Reservations();
  budgetReservations(): BudgetReservation[] { return this.reservations.all(); }
  private events: Event[] = [];
  private fence = 0;
  private _writable = true;
  private readonly meta = new Map<string, string>();

  get writable(): boolean { return this._writable; }
  private programs = new Map<string, StoredProgram>();
  load(): LoadedState { return { programs: [...this.programs.values()], ops: [], events: [], fence: this.fence, meta: Object.fromEntries(this.meta) }; }
  writeProgram(p: StoredProgram): void {
    if (!this._writable) throw new StoreError("the journal is read-only");
    this.programs.set(p.digest, structuredClone(p));
  }
  writeOp(rec: StoredOperation, _sync: boolean): void {
    if (!this._writable) throw new StoreError("the journal is read-only");
    this.ops.set(rec.id, structuredClone(rec));
    this.reservations.update(rec);
  }
  writeFence(n: number): void {
    if (!this._writable) throw new StoreError("the journal is read-only");
    this.fence = n;
  }
  sync(): void { /* nothing is durable */ }
  writeEvent(ev: Event, checkpoint?: EventCheckpoint): void {
    this.events.push(ev);
    if (checkpoint) this.meta.set(checkpoint.key, checkpoint.value);
  }
  metaGet(key: string): string | undefined { return this.meta.get(key); }
  metaSet(key: string, value: string): void {
    if (!this._writable) throw new StoreError("the journal is read-only");
    this.meta.set(key, value);
  }
  metaDelete(key: string): void {
    if (!this._writable) throw new StoreError("the journal is read-only");
    this.meta.delete(key);
  }
  metaPrefix(prefix: string): Record<string, string> {
    const out: Record<string, string> = {};
    for (const [k, v] of this.meta) if (k.startsWith(prefix)) out[k] = v;
    return out;
  }
  setWritable(w: boolean): void { this._writable = w; }
  probeWritable(): boolean { return this._writable; }
  prune(): string[] { return []; }
  pruneEvents(cutoffMs: number): void { this.events = this.events.filter((e) => Date.parse(e.time) >= cutoffMs); }
  close(): void { this.ops.clear(); this.events = []; this.meta.clear(); }
}

/** The terminal operation states (BHMS §6.3): the one definition in the package. */
export const TERMINAL: ReadonlySet<string> = new Set(["completed", "failed", "canceled", "rejected"]);

export type LockMode = "auto" | "path";

/** How long a start waits for a lock that its previous holder is still releasing (helper teardown, a restart racing a shutdown). */
const LOCK_RETRY_MS = 2000;
const LOCK_RETRY_STEP_MS = 50;

type FlockOutcome = { kind: "held"; release: () => Promise<void> } | { kind: "busy" } | { kind: "unavailable"; why: string };

/** One attempt: `flock -n <file> sh -c 'echo held; exec cat'`. No `-E`: util-linux and busybox both exit 1 for a held lock and
 * say nothing, while an unsupported flag or option prints a usage message on stderr, which is how the two are told apart. */
function flockOnce(lockFile: string): Promise<FlockOutcome> {
  return new Promise((resolve) => {
    const child = spawn("flock", ["-n", lockFile, "sh", "-c", "echo held; exec cat"], { stdio: ["pipe", "pipe", "pipe"] });
    let stderr = "";
    child.stderr.on("data", (d: Buffer) => { if (stderr.length < 400) stderr += d.toString(); });
    child.once("error", (e: NodeJS.ErrnoException) => resolve({ kind: "unavailable", why: e.code === "ENOENT" ? "flock(1) is not installed" : `flock(1) cannot run: ${e.message}` }));
    child.once("exit", () => {
      // exited before "held": the lock is somebody else's (silent exit) or this flock does not understand the command line
      setTimeout(() => resolve(stderr.trim() === "" ? { kind: "busy" } : { kind: "unavailable", why: `flock(1) refused its arguments: ${stderr.trim().split("\n")[0]}` }), 20);
    });
    child.stdout.once("data", () => {
      child.unref();
      for (const s of [child.stdin, child.stdout, child.stderr]) (s as unknown as { unref(): void }).unref();
      let released: Promise<void> | undefined;
      resolve({
        kind: "held",
        release: () => released ??= new Promise<void>((done) => {
          if (child.exitCode !== null || child.signalCode !== null) { done(); return; }
          child.ref(); // the loop must stay alive until the helper is really gone (the lock is free only then)
          for (const pipe of [child.stdout, child.stderr]) (pipe as unknown as { ref(): void }).ref();
          child.once("exit", () => done());
          child.stdin.end();
        }),
      });
    });
  });
}

/**
 * Linux: a kernel `flock(2)` on `<journal>.lock`, held by a small `flock(1)` helper process that lives exactly as long as
 * this process keeps its stdin pipe open. Node has no flock binding, and the alternative (a listening socket) makes a stdio
 * server a listener, which BHMS-SEC-003 forbids. The kernel drops the lock when the helper exits, and the helper exits when
 * the pipe closes: on `release()` and also when this process dies by SIGKILL, so no stale state exists and a reused pid is
 * irrelevant. A held lock is retried for {@link LOCK_RETRY_MS} (a restart can race the previous helper's teardown) before it
 * is reported as in use. Returns `undefined`, after a warning on stderr, when `flock(1)` is missing or incompatible: the caller
 * falls back to the socket lock, and BHMS-SEC-003 then does not hold for a stdio server.
 */
async function acquireFlock(journalPath: string): Promise<(() => Promise<void>) | undefined> {
  const lockFile = `${journalPath}.lock`;
  const deadline = Date.now() + LOCK_RETRY_MS;
  for (;;) {
    const r = await flockOnce(lockFile);
    if (r.kind === "held") return r.release;
    if (r.kind === "unavailable") {
      process.stderr.write(`[bhms] warning: ${r.why}; locking the journal with a listening socket instead. A stdio server then holds a listening socket, which BHMS-SEC-003 forbids: install util-linux or busybox flock.\n`);
      return undefined;
    }
    if (Date.now() >= deadline) throw new StoreError(`the journal ${journalPath} is in use by another server; one server owns a state directory`);
    await new Promise((resolve) => setTimeout(resolve, LOCK_RETRY_STEP_MS));
  }
}

/**
 * The exclusive lock on a journal (macOS, other Unix, Windows, or Linux without a usable `flock(1)`). It does NOT exclude a
 * server that uses the flock lock (and vice versa): never run two SDK builds with different lock kinds on one state directory. a listening socket whose name is derived from the journal's real path, held open for as
 * long as the store is. The kernel frees it when the holder dies (SIGKILL, power loss, pid reuse in a container are all
 * harmless), and `bind` is atomic, so two simultaneous starters cannot both win.
 *
 * - Linux (`auto`): an abstract-namespace Unix socket (`\0bhms-lock-<hash>`): no file at all, so no stale state exists.
 * - Windows (`auto`): a named pipe `\\.\pipe\bhms-lock-<hash>`, freed by the kernel on process death.
 * - macOS and other Unix (`auto`), or `path` mode: a socket file `<tmpdir>/bhms-lock-<hash>.sock`. A leftover file from a dead
 *   holder is detected by connecting (ECONNREFUSED means stale) and replaced after re-probing; two starters racing on that
 *   very takeover window on such systems could in theory both win (documented limit; Linux and Windows have no such window).
 */
async function acquireLock(journalPath: string, mode: LockMode): Promise<() => Promise<void>> {
  if (process.platform === "linux" && mode === "auto") {
    const held = await acquireFlock(journalPath);
    if (held) return held;
  }
  const hash = createHash("sha256").update(realpathSync(dirname(journalPath)) + "/" + basename(journalPath)).digest("hex").slice(0, 24);
  let name: string;
  let file: string | undefined;
  if (process.platform === "win32") name = `\\\\.\\pipe\\bhms-lock-${hash}`;
  else if (process.platform === "linux" && mode === "auto") name = `\0bhms-lock-${hash}`;
  else name = file = join(tmpdir(), `bhms-lock-${hash}.sock`);
  const listen = (): Promise<net.Server> => new Promise((resolve, reject) => {
    const server = net.createServer((sock) => sock.destroy()); // a probe connects, then is dropped
    server.once("error", reject);
    server.listen(name, () => { server.off("error", reject); resolve(server); });
  });
  const probe = (): Promise<boolean> => new Promise((resolve) => {
    const sock = net.connect(name);
    sock.once("connect", () => { sock.destroy(); resolve(true); });
    sock.once("error", () => resolve(false)); // ECONNREFUSED / ENOENT: nobody listens
  });
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const server = await listen();
      server.unref();
      let released: Promise<void> | undefined;
      // Resolves once the kernel has really dropped the name, so the next acquire() cannot race a half-closed listener.
      return () => released ??= new Promise<void>((resolve) => {
        server.close(() => resolve());
        if (file) { try { unlinkSync(file); } catch { /* already gone */ } }
      });
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "EADDRINUSE") throw new StoreError(`cannot lock the journal ${journalPath}: ${(e as Error).message}`);
      if (await probe()) throw new StoreError(`the journal ${journalPath} is in use by another server; one server owns a state directory`);
      if (file === undefined) continue; // abstract names and pipes are freed by the kernel: just retry
      if (await probe()) throw new StoreError(`the journal ${journalPath} is in use by another server; one server owns a state directory`);
      try { unlinkSync(file); } catch { /* raced with another takeover */ }
    }
  }
  throw new StoreError(`cannot lock the journal ${journalPath}`);
}

export class JournalStore implements Store {
  readonly durable = true;
  epoch = "";
  private fd = -1;
  private readonly flushing = new Set<Promise<void>>();
  private _writable = true;
  private broken = false;
  private release?: () => Promise<void>;
  /** The live content of the journal: every committed write is applied here, so compaction never loses state. */
  private readonly ops = new Map<string, StoredOperation>();
  private readonly reservations = new Reservations();
  budgetReservations(): BudgetReservation[] { return this.reservations.all(); }
  private events: Event[] = [];
  private fence = 0;
  private readonly programs = new Map<string, StoredProgram>();
  private readonly meta = new Map<string, string>();
  private activeBytes = 0;
  rotations = 0;

  /** @param path journal file; its directory is created. */
  constructor(private readonly path: string, private readonly lockMode: LockMode = "auto",
              readonly segmentMaxBytes: number = 4 * 1024 * 1024) {}

  /** Take the exclusive lock (see {@link acquireLock}); must complete before `load()`. Idempotent. */
  async acquire(): Promise<void> {
    if (this.release) return;
    mkdirSync(dirname(this.path), { recursive: true });
    this.release = await acquireLock(this.path, this.lockMode);
  }

  get writable(): boolean { return this._writable && !this.broken; }

  load(): LoadedState {
    if (!this.release) throw new StoreError("the journal is not locked: await store.acquire() before load()");
    try {
      return this.read();
    } catch (e) {
      void this.release();
      this.release = undefined;
      throw e;
    }
  }

  private streamLines(filePath: string, onLine: (line: string, isLast: boolean) => void): void {
    const fd = openSync(filePath, "r");
    const chunk = Buffer.allocUnsafe(64 * 1024);
    let carry = Buffer.alloc(0);
    try {
      for (;;) {
        const bytesRead = readSync(fd, chunk, 0, chunk.length, null);
        if (bytesRead === 0) break;
        const combined = carry.length > 0 ? Buffer.concat([carry, chunk.subarray(0, bytesRead)]) : chunk.subarray(0, bytesRead);
        let start = 0;
        for (let idx = combined.indexOf(0x0A, start); idx !== -1; idx = combined.indexOf(0x0A, start)) {
          const line = combined.subarray(start, idx).toString("utf8");
          if (line.length > 0) onLine(line, false);
          start = idx + 1;
        }
        carry = Buffer.from(combined.subarray(start));
      }
      if (carry.length > 0) {
        onLine(carry.toString("utf8"), true);
      }
    } finally {
      closeSync(fd);
    }
  }

  private segmentFiles(): string[] {
    const dir = dirname(this.path);
    const prefix = basename(this.path) + ".seg.";
    if (!existsSync(dir)) return [];
    const segs = readdirSync(dir)
      .filter((f) => f.startsWith(prefix))
      .map((f) => ({ name: f, n: Number(f.slice(prefix.length)) }))
      .filter((x) => Number.isFinite(x.n))
      .sort((a, b) => a.n - b.n);
    return segs.map((s) => join(dir, s.name));
  }

  private read(): LoadedState {
    let epoch = "";
    const files: string[] = [];
    if (existsSync(this.path)) files.push(this.path);
    files.push(...this.segmentFiles());
    for (let fIdx = 0; fIdx < files.length; fIdx++) {
      const fpath = files[fIdx];
      let lineNum = 0;
      const isFinalFile = fIdx === files.length - 1;
      const totalSize = statSync(fpath).size;
      let seenBytes = 0;
      this.streamLines(fpath, (line, isTrailing) => {
        lineNum++;
        seenBytes += Buffer.byteLength(line) + 1;
        let rec: { k: string; [key: string]: unknown };
        try {
          rec = JSON.parse(line);
        } catch {
          if (isFinalFile && (isTrailing || seenBytes >= totalSize - line.length - 2)) return; // drop torn final line
          throw new StoreError(`the journal ${fpath} is corrupt at line ${lineNum}; refusing to start (restore it or move it aside)`);
        }
        if (rec.k === "hdr") epoch = rec.epoch as string;
        else if (rec.k === "op") {
          const op = rec.rec as StoredOperation;
          this.ops.set(op.id, op); this.reservations.update(op);
        }
        else if (rec.k === "budget") this.reservations.put(rec.row as BudgetReservation);
        else if (rec.k === "fence") this.fence = Math.max(this.fence, rec.n as number);
        else if (rec.k === "ev") {
          this.events.push(rec.ev as Event);
          const checkpoint = rec.checkpoint as EventCheckpoint | undefined;
          if (checkpoint) this.meta.set(checkpoint.key, checkpoint.value);
        }
        else if (rec.k === "prog") this.programs.set((rec.p as StoredProgram).digest, rec.p as StoredProgram);
        else if (rec.k === "meta") {
          if (rec.del) this.meta.delete(rec.key as string);
          else this.meta.set(rec.key as string, String(rec.val ?? ""));
        }
        else throw new StoreError(`the journal ${fpath} has an unknown record at line ${lineNum}`);
      });
    }
    this.epoch = epoch || newEpoch(); // a lost or missing journal is a new epoch (BHMS-OPS-034)
    this.rewrite();
    for (const seg of this.segmentFiles()) {
      try { unlinkSync(seg); } catch { /* cleaned up next compaction */ }
    }
    return { programs: [...this.programs.values()], ops: [...this.ops.values()], events: [...this.events], fence: this.fence, meta: Object.fromEntries(this.meta) };
  }

  /** Compact: write the live state to a temporary file, fsync, rename over the journal, reopen for append. */
  private rewrite(): void {
    if (this.flushing.size) throw new StoreError("cannot replace a journal during fsync");
    const tmp = `${this.path}.tmp`;
    const lines = [JSON.stringify({ k: "hdr", epoch: this.epoch, v: 1 }), JSON.stringify({ k: "fence", n: this.fence })];
    for (const row of this.reservations.all()) lines.push(JSON.stringify({ k: "budget", row }));
    for (const rec of this.ops.values()) lines.push(JSON.stringify({ k: "op", rec }));
    for (const p of this.programs.values()) lines.push(JSON.stringify({ k: "prog", p }));
    for (const [key, val] of this.meta) lines.push(JSON.stringify({ k: "meta", key, val }));
    for (const ev of this.events) lines.push(JSON.stringify({ k: "ev", ev }));
    const payload = lines.join("\n") + "\n";
    const fd = openSync(tmp, "w", 0o600);
    try {
      writeSync(fd, payload);
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
    renameSync(tmp, this.path);
    this.syncDirectory();
    if (this.fd >= 0) {
      try { closeSync(this.fd); } catch { /* a descriptor the failure already invalidated */ }
    }
    this.fd = -1; // never keep a closed descriptor number: it may be reused by another file
    try {
      this.fd = openSync(this.path, "a", 0o600);
      this.activeBytes = 0; // count new records since compaction, not the size of the snapshot
    } catch (e) {
      this.broken = true;
      throw e;
    }
  }

  private maybeRotate(): void {
    if (this.flushing.size || this.segmentMaxBytes <= 0 || this.activeBytes < this.segmentMaxBytes) return;
    const prevSegs = this.segmentFiles();
    this.rewrite();
    for (const seg of prevSegs) {
      try { unlinkSync(seg); } catch { /* ignore */ }
    }
    this.rotations++;
  }

  private syncDirectory(): void {
    try {
      const dfd = openSync(dirname(this.path), "r");
      try { fsyncSync(dfd); } finally { closeSync(dfd); }
    } catch { /* directory fsync is best effort (not supported everywhere) */ }
  }

  private append(record: object, sync: boolean): void {
    if (!this.writable) throw new StoreError("the journal is read-only");
    const serialized = JSON.stringify(record) + "\n";
    try {
      writeSync(this.fd, serialized);
      this.activeBytes += Buffer.byteLength(serialized);
    } catch (e) {
      this.broken = true;
      throw new StoreError(`journal write failed: ${(e as Error).message}`);
    }
    if (sync) {
      try {
        this.syncFile();
      } catch (e) {
        this.broken = true;
        throw new StoreSyncError(`journal fsync failed: ${(e as Error).message}`);
      }
    }
  }

  /** Compaction reads the in-memory state, so it must follow application of the committed record. */
  private applied(): void {
    if (this.writable && this.segmentMaxBytes > 0 && this.activeBytes >= this.segmentMaxBytes) {
      try { this.maybeRotate(); } catch { /* retry compaction on the next write */ }
    }
  }

  /** Force everything appended so far onto stable storage. */
  protected syncFile(): void {
    fsyncSync(this.fd);
  }

  protected syncFileAsync(): Promise<void> {
    return new Promise((resolve, reject) => {
      fsync(this.fd, error => error ? reject(error) : resolve());
    });
  }

  async syncAsync(): Promise<void> {
    if (!this.writable) throw new StoreSyncError("the journal is read-only");
    const sync = this.syncFileAsync();
    this.flushing.add(sync);
    try {
      await sync;
      if (!this.writable) throw new StoreSyncError("the journal became unavailable during fsync");
    } catch (error) {
      this.broken = true;
      throw new StoreSyncError(`journal fsync failed: ${(error as Error).message}`);
    } finally {
      this.flushing.delete(sync);
    }
  }

  sync(): void {
    if (!this.writable) throw new StoreError("the journal is read-only");
    try {
      this.syncFile();
    } catch (e) {
      this.broken = true;
      throw new StoreSyncError(`journal fsync failed: ${(e as Error).message}`);
    }
  }

  writeOp(rec: StoredOperation, sync: boolean): void {
    try {
      this.append({ k: "op", rec }, sync);
    } catch (e) {
      if (e instanceof StoreSyncError) {
        this.ops.set(rec.id, structuredClone(rec));
        this.reservations.update(rec); // written: a restart may find it
      }
      throw e;
    }
    this.ops.set(rec.id, structuredClone(rec)); // only a committed write is part of the live state
    this.reservations.update(rec);
    this.applied();
  }

  writeFence(n: number): void {
    this.append({ k: "fence", n }, true);
    this.fence = Math.max(this.fence, n);
    this.applied();
  }

  writeProgram(p: StoredProgram): void {
    this.append({ k: "prog", p }, false);
    this.programs.set(p.digest, structuredClone(p));
    this.applied();
  }

  metaGet(key: string): string | undefined { return this.meta.get(key); }

  metaSet(key: string, value: string): void {
    this.append({ k: "meta", key, val: value }, false);
    this.meta.set(key, value);
    this.applied();
  }

  metaDelete(key: string): void {
    this.append({ k: "meta", key, del: true }, false);
    this.meta.delete(key);
    this.applied();
  }

  metaPrefix(prefix: string): Record<string, string> {
    const out: Record<string, string> = {};
    for (const [k, v] of this.meta) if (k.startsWith(prefix)) out[k] = v;
    return out;
  }

  writeEvent(ev: Event, checkpoint?: EventCheckpoint): void {
    this.events.push(ev); // kept even while the file is degraded, so that recovery re-writes them
    if (checkpoint) this.meta.set(checkpoint.key, checkpoint.value);
    if (!this.writable) return;
    try {
      const s = JSON.stringify({ k: "ev", ev, checkpoint }) + "\n";
      writeSync(this.fd, s);
      this.activeBytes += Buffer.byteLength(s);
      this.applied();
    } catch { this.broken = true; }
  }

  setWritable(w: boolean): void { this._writable = w; }

  probeWritable(): boolean {
    if (!this._writable) return false;
    if (!this.broken) return true;
    try {
      this.rewrite();
      this.broken = false;
      return true;
    } catch {
      return false;
    }
  }

  pruneEvents(cutoffMs: number): void {
    const before = this.events.length;
    const last = this.events.at(-1);
    this.events = this.events.filter((e) => Date.parse(e.time) >= cutoffMs);
    // Once all retained events expire, the next cursor must still be greater than every old cursor.
    if (last && !this.events.length) this.meta.set("events.lastPruned", last.cursor);
    if (this.events.length < before && this.writable) {
      try { this.rewrite(); } catch { /* compaction is retried by the next prune or recovery */ }
    }
  }

  prune(cutoffMs: number): string[] {
    if (this.flushing.size) return [];
    const dropped: string[] = [];
    for (const [id, r] of this.ops) {
      if (TERMINAL.has(r.op.state) && Date.parse(r.op.updatedAt) < cutoffMs) { dropped.push(id); this.ops.delete(id); }
    }
    if (dropped.length > 0) this.rewrite();
    return dropped;
  }

  async close(): Promise<void> {
    while (this.flushing.size) await Promise.allSettled(this.flushing);
    if (this.fd >= 0) {
      try { fsyncSync(this.fd); } catch { /* ignore */ }
      try { closeSync(this.fd); } catch { /* ignore */ }
      this.fd = -1;
    }
    const released = this.release?.() ?? Promise.resolve();
    this.release = undefined;
    return released;
  }
}
