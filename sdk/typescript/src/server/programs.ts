/**
 * Bounded programs: validation before the first step, and execution over the operation machinery (spec/bhms/08).
 *
 * Validation ({@link Validator}, BHMS-PRG-001..007) checks the whole program before anything runs and refuses with a JSON-RPC
 * error whose `field` is a path into the program (`program.steps[1].steps[0].arguments.distance`): size and
 * step/depth/repeat/variable/executed-step limits (§8.1), devices, actions and properties, references (undefined, defined
 * later, defined twice or shadowing an input), predicate depth <= 4, `repeat.times` references (a required integer input with
 * `minimum >= 1` and `maximum <= maxRepeat`), literal arguments against the action `input`, input references whose bounds
 * must lie inside the action's envelope, worst-case duration against the declared `maxDurationMs`, and authority
 * (`programs:run`, every `invoke` scope, fresh `transaction` reads) plus a lease covering every lease-requiring step.
 *
 * Execution ({@link ProgramRunner}, BHMS-PRG-010..016): one async loop per run executes steps strictly in order. Each `invoke`
 * step creates a child operation through {@link Executor.admit} (so every admission check applies again, including arguments
 * built from saved results) with `keyOrigin: derived` and the key `d-` + sha256(parentId + "/" + executionPath)[:40]. A failing
 * step stops the program (`failed` with the step's error, `mayHaveActed` true if an effectful child was dispatched; `unknown`
 * if the child is unknown); completed effects are never rolled back. `maxDurationMs` (and `deadlineMs`) is enforced at run
 * time; `operations/cancel` and `stop` end the run after cancelling the running child. The program's `effect` follows its
 * children (BHMS-PRG-016); when every effectful child is `verified` their measured observations are carried up under
 * `s<n>_<property>` so that the program itself has measured evidence (BHMS-OPS-006).
 *
 * Only opted-in runs with matching durable checkpoints, devices and authority can resume. Otherwise
 * recoverAfterRestart settles from child history (BHMS-PRG-017).
 *
 * The registry (`programs/register|get|list`) stores validated programs by digest in the {@link Store}; registration grants
 * no authority (BHMS-PRG-021).
 *
 * Thread-safety: single event loop.
 */
import { createHash } from "node:crypto";
import { BhmsError } from "../errors.js";
import { measurementQuality } from "../quality.js";
import { convert, UNITS } from "../units.js";
import { canonicalString, digest } from "../canonical.js";
import type { ActionsInvokeParams, Observation, Operation } from "../generated/types.js";
import { validateDef, type JsonSchema } from "../schema.js";
import { SDK_PROTOCOL_VERSION as PROTOCOL_VERSION, SUPPORTED_VERSIONS } from "../version.js";
import { emptyEnvelope, Principal } from "./authority.js";
import type { Device, ActionSpec, PropertySpec } from "./device.js";
import { intentDigest } from "./executor.js";
import type { Lease } from "./leases.js";
import { OperationRecord, unknownError, type Effect, type TransitionOptions } from "./operations.js";
import type { DeviceServer } from "./server.js";
import { StoreError, type StoredOperation, type StoredProgram } from "./store.js";
import { RegistrySearch } from "./registry-search.js";
import { iso, mono, newId } from "./time.js";
import { admitArguments, checkUnits, effectiveBounds, emptyEnvelopeMember } from "./validation.js";

type Obj = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

export interface ProgramLimits {
  maxSteps: number;
  maxRepeat: number;
  maxDepth: number;
  maxExecutedSteps: number;
  maxVariables: number;
  maxProgramBytes: number;
  maxDurationMs: number;
}

export const DEFAULT_PROGRAM_LIMITS: ProgramLimits = {
  maxSteps: 256, maxRepeat: 1000, maxDepth: 4, maxExecutedSteps: 4096, maxVariables: 64, maxProgramBytes: 65536, maxDurationMs: 3_600_000,
};

const REFERENCE = /^\$\{([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_]+|\[[0-9]+\])*)\}$/;
const REF_INLINE = /\$\{([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_]+|\[[0-9]+\])*)\}/g;
const SELECTOR = /\.([A-Za-z0-9_]+)|\[([0-9]+)\]/g;
const MAX_PREDICATE_DEPTH = 4;
const EFFECT_RANK: Record<string, number> = { none: 0, reversible: 1, irreversible: 2, hazardous: 3 };

// ------------------------------------------------------------------------------------------------ bounded safe let expressions

const EXPR_FNS: Record<string, (...args: number[]) => number> = {
  abs: (x) => Math.abs(x),
  min: (...xs) => Math.min(...xs),
  max: (...xs) => Math.max(...xs),
  round: (x) => Math.round(x),
  floor: (x) => Math.floor(x),
  ceil: (x) => Math.ceil(x),
  sqrt: (x) => Math.sqrt(x),
  clamp: (x, lo, hi) => Math.min(hi, Math.max(lo, x)),
};

export function evalExpr(expr: unknown, variables: Record<string, unknown>): unknown {
  if (expr === null || typeof expr === "number" || typeof expr === "boolean") return expr;
  if (Array.isArray(expr)) return expr.map((item) => evalExpr(item, variables));
  if (typeof expr === "object") {
    return Object.fromEntries(Object.entries(expr as Record<string, unknown>).map(([k, v]) => [k, evalExpr(v, variables)]));
  }
  if (typeof expr !== "string") throw new RangeError("unsupported let expr type");
  if (reference(expr) !== undefined || expr.startsWith("$${")) return resolve(expr, variables);
  if (!expr.includes("${") && !/^["']/.test(expr.trim()) && !/[+\-*/%()=!<>&|?:]/.test(expr) && !/\b(?:and|or|not)\b/.test(expr)) {
    return Object.hasOwn(variables, expr) ? variables[expr] : expr;
  }
  if (expr.length > 1024) throw new RangeError("expression exceeds 1024 characters");
  const locals: Record<string, unknown> = { ...variables };
  let counter = 0;
  const rewritten = expr.replace(REF_INLINE, (full) => {
    let sym = `bhms_ref_${counter++}`;
    while (Object.hasOwn(locals, sym)) sym = `bhms_ref_${counter++}`;
    locals[sym] = resolve(full, variables);
    return sym;
  });
  return parseAndEval(rewritten, locals);
}

type Tok = { t: "num"; v: number } | { t: "str"; v: string } | { t: "id"; v: string } | { t: "op"; v: string } | { t: "eof" };

function tokenizeExpr(src: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (/\s/.test(ch)) { i += 1; continue; }
    if ((ch >= "0" && ch <= "9") || (ch === "." && i + 1 < src.length && src[i + 1] >= "0" && src[i + 1] <= "9")) {
      const m = /^(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/.exec(src.slice(i));
      if (!m) throw new RangeError(`invalid number in expression near ${src.slice(i, i + 10)}`);
      out.push({ t: "num", v: Number(m[0]) });
      i += m[0].length;
      continue;
    }
    if (ch === '"' || ch === "'") {
      const quote = ch;
      let val = "";
      i += 1;
      while (i < src.length && src[i] !== quote) {
        if (src[i] === "\\" && i + 1 < src.length) { val += src[i + 1]; i += 2; }
        else { val += src[i]; i += 1; }
      }
      if (src[i] !== quote) throw new RangeError("unterminated string in expression");
      i += 1;
      out.push({ t: "str", v: val });
      continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      const m = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i))!;
      out.push({ t: "id", v: m[0] });
      i += m[0].length;
      continue;
    }
    const two = src.slice(i, i + 2);
    if (["==", "!=", "<=", ">=", "&&", "||", "**", "//"].includes(two)) {
      out.push({ t: "op", v: two });
      i += 2;
      continue;
    }
    if ("+-*/%()[].,?!:<>".includes(ch)) {
      out.push({ t: "op", v: ch });
      i += 1;
      continue;
    }
    throw new RangeError(`unexpected token ${JSON.stringify(ch)} in expression`);
  }
  out.push({ t: "eof" });
  return out;
}

function parseAndEval(src: string, locals: Record<string, unknown>): unknown {
  const toks = tokenizeExpr(src);
  let pos = 0;
  let depth = 0;
  const peek = (): Tok => toks[pos] ?? { t: "eof" };
  const next = (): Tok => toks[pos++] ?? { t: "eof" };
  const isOp = (v: string): boolean => peek().t === "op" && (peek() as { t: "op"; v: string }).v === v;
  const isWord = (v: string): boolean => peek().t === "id" && (peek() as { t: "id"; v: string }).v === v;
  const guard = <T>(fn: () => T): T => {
    if (++depth > 32) throw new RangeError("expression exceeds maximum nesting depth");
    try { return fn(); } finally { depth -= 1; }
  };

  function expr(): unknown { return guard(ternary); }
  function ternary(): unknown {
    const c = orExpr();
    if (isOp("?")) {
      next();
      const t = ternary();
      if (!isOp(":")) throw new RangeError("expected ':' in ternary expression");
      next();
      const f = ternary();
      return c ? t : f;
    }
    if (isWord("if")) {
      next();
      const cond = orExpr();
      if (!isWord("else")) throw new RangeError("expected 'else' in conditional expression");
      next();
      const f = ternary();
      return cond ? c : f;
    }
    return c;
  }
  function orExpr(): unknown {
    let v = andExpr();
    while (isOp("||") || isWord("or")) { next(); const r = andExpr(); v = Boolean(v) || Boolean(r); }
    return v;
  }
  function andExpr(): unknown {
    let v = eqExpr();
    while (isOp("&&") || isWord("and")) { next(); const r = eqExpr(); v = Boolean(v) && Boolean(r); }
    return v;
  }
  function eqExpr(): unknown {
    let v = relExpr();
    while (isOp("==") || isOp("!=")) {
      const op = (next() as { t: "op"; v: string }).v;
      const r = relExpr();
      v = op === "==" ? v === r : v !== r;
    }
    return v;
  }
  function relExpr(): unknown {
    let v = addExpr();
    while (isOp("<") || isOp("<=") || isOp(">") || isOp(">=")) {
      const op = (next() as { t: "op"; v: string }).v;
      const r = addExpr();
      v = op === "<" ? Number(v) < Number(r) : op === "<=" ? Number(v) <= Number(r) : op === ">" ? Number(v) > Number(r) : Number(v) >= Number(r);
    }
    return v;
  }
  function addExpr(): unknown {
    let v = mulExpr();
    while (isOp("+") || isOp("-")) {
      const op = (next() as { t: "op"; v: string }).v;
      const r = mulExpr();
      v = op === "+" ? (typeof v === "string" || typeof r === "string" ? String(v) + String(r) : Number(v) + Number(r)) : Number(v) - Number(r);
    }
    return v;
  }
  function mulExpr(): unknown {
    let v = powExpr();
    while (isOp("*") || isOp("/") || isOp("//") || isOp("%")) {
      const op = (next() as { t: "op"; v: string }).v;
      const r = powExpr();
      if (op === "*") v = Number(v) * Number(r);
      else if (op === "/") { if (Number(r) === 0) throw new RangeError("division by zero"); v = Number(v) / Number(r); }
      else if (op === "//") { if (Number(r) === 0) throw new RangeError("division by zero"); v = Math.floor(Number(v) / Number(r)); }
      else v = Number(v) % Number(r);
    }
    return v;
  }
  function powExpr(): unknown {
    const base = unary();
    if (isOp("**")) {
      next();
      const exp = powExpr();
      return Number(base) ** Number(exp);
    }
    return base;
  }
  function unary(): unknown {
    if (isOp("-")) { next(); return -Number(unary()); }
    if (isOp("+")) { next(); return +Number(unary()); }
    if (isOp("!") || isWord("not")) { next(); return !unary(); }
    return postfix();
  }
  function postfix(): unknown {
    let v = primary();
    for (;;) {
      if (isOp(".")) {
        next();
        const k = next();
        if (k.t !== "id") throw new RangeError("expected property name after '.'");
        v = v !== null && typeof v === "object" ? (v as Record<string, unknown>)[k.v] : undefined;
      } else if (isOp("[")) {
        next();
        const idx = expr();
        if (!isOp("]")) throw new RangeError("expected ']'");
        next();
        if (Array.isArray(v)) v = v[Number(idx)];
        else if (v !== null && typeof v === "object") v = (v as Record<string, unknown>)[String(idx)];
        else v = undefined;
      } else break;
    }
    return v;
  }
  function primary(): unknown {
    const tk = next();
    if (tk.t === "num" || tk.t === "str") return tk.v;
    if (tk.t === "id") {
      if (tk.v === "true" || tk.v === "True") return true;
      if (tk.v === "false" || tk.v === "False") return false;
      if (tk.v === "null" || tk.v === "None") return null;
      if (isOp("(")) {
        next();
        const args: unknown[] = [];
        if (!isOp(")")) {
          args.push(expr());
          while (isOp(",")) { next(); args.push(expr()); }
        }
        if (!isOp(")")) throw new RangeError(`expected ')' closing ${tk.v}(...)`);
        next();
        if (tk.v === "len") {
          const arg = args[0];
          if (typeof arg === "string" || Array.isArray(arg)) return arg.length;
          if (arg !== null && typeof arg === "object") return Object.keys(arg).length;
          throw new RangeError("len() expects array, string, or object");
        }
        if (tk.v === "int") return Math.trunc(Number(args[0]));
        if (tk.v === "float") return Number(args[0]);
        if (tk.v === "str") return String(args[0]);
        if (tk.v === "bool") return Boolean(args[0]);
        const fn = EXPR_FNS[tk.v];
        if (!fn) throw new RangeError(`unsupported function ${tk.v}`);
        return fn(...args.map(Number));
      }
      if (!Object.hasOwn(locals, tk.v)) throw new RangeError(`undefined identifier ${tk.v}`);
      return locals[tk.v];
    }
    if (tk.t === "op" && tk.v === "(") {
      const v = expr();
      if (!isOp(")")) throw new RangeError("expected ')'");
      next();
      return v;
    }
    throw new RangeError("unexpected token in expression");
  }
  const result = expr();
  if (peek().t !== "eof") throw new RangeError("unexpected trailing tokens in expression");
  return result;
}

// ------------------------------------------------------------------------------------------------ values and predicates

/** `[variable, selectors]` when `value` is exactly a `${path}` reference (§8.2). */
export function reference(value: unknown): [string, string] | undefined {
  if (typeof value === "string") {
    const m = REFERENCE.exec(value);
    if (m) return [m[1], m[2]];
  }
  return undefined;
}

function references(value: unknown): string[] {
  const found = reference(value);
  if (found) return [found[0]];
  if (Array.isArray(value)) return value.flatMap(references);
  if (typeof value === "object" && value !== null) return Object.values(value).flatMap(references);
  return [];
}

/** Replace every reference by the referenced value (type preserved); `"$${x}"` is the literal `"${x}"`. */
export function resolve(value: unknown, variables: Record<string, unknown>): unknown {
  const found = reference(value);
  if (found) {
    if (!Object.hasOwn(variables, found[0])) throw new RangeError(`variable ${found[0]} is not defined`);
    let cur: any = variables[found[0]]; // eslint-disable-line @typescript-eslint/no-explicit-any
    for (const m of found[1].matchAll(SELECTOR)) {
      if (cur === null || cur === undefined) throw new RangeError("a selector walks through a missing value");
      if (m[2] !== undefined) {
        const idx = Number(m[2]);
        if (!Array.isArray(cur) || idx < 0 || idx >= cur.length) throw new RangeError(`no member ${m[2]}`);
        cur = cur[idx];
      } else {
        if (typeof cur !== "object" || !Object.hasOwn(cur, m[1])) throw new RangeError(`no member ${m[1]}`);
        cur = cur[m[1]];
      }
      if (cur === undefined) throw new RangeError(`no member ${m[1] ?? m[2]}`);
    }
    return cur;
  }
  if (typeof value === "string" && value.startsWith("$${")) return value.slice(1);
  if (Array.isArray(value)) return value.map((v) => resolve(v, variables));
  if (typeof value === "object" && value !== null) return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, resolve(v, variables)]));
  return value;
}

const isNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** Evaluate a predicate (§8.2); ordering and `within` on non-numbers are false. */
export function evaluate(p: Obj, variables: Record<string, unknown>): boolean {
  if (Object.hasOwn(p, "all")) return (p.all as Obj[]).every((q) => evaluate(q, variables));
  if (Object.hasOwn(p, "any")) return (p.any as Obj[]).some((q) => evaluate(q, variables));
  if (Object.hasOwn(p, "not")) return !evaluate(p.not, variables);
  const left = resolve(p.left, variables);
  const right = resolve(p.right, variables);
  if (p.op === "eq" || p.op === "ne") {
    const same = canonicalString(left) === canonicalString(right);
    return p.op === "eq" ? same : !same;
  }
  if (!isNumber(left) || !isNumber(right)) return false;
  if (p.op === "within") {
    const tol = resolve(p.tolerance, variables);
    return isNumber(tol) && Math.abs(left - right) <= tol;
  }
  return { lt: left < right, le: left <= right, gt: left > right, ge: left >= right }[p.op as "lt"];
}

// ------------------------------------------------------------------------------------------------ validation

interface PlanStep {
  raw: Obj;
  index: number;
  path: string;
  device?: Device;
  action?: ActionSpec;
  property?: PropertySpec;
  body: PlanStep[];
  elseBody: PlanStep[];
  branches: PlanStep[][];
  timesInput?: string;
  convertFrom?: string;
}

export interface Plan {
  program: Obj;
  digest: string;
  steps: PlanStep[];
  finallySteps: PlanStep[];
  listVars: ReadonlySet<string>;
  cleanupDurationMs: number;
  info: Obj;
  leaseResources: string[];
  /**
   * Every invoke step that uses resources without requiring a lease: such a step presents the program's lease when that
   * lease holds any of its resources (BHMS-LSE-014), which must then cover all of them (BHMS-PRG-006).
   */
  sharedSteps: Array<{ path: string; action: string; resources: string[] }>;
}

/** Literal permissions used only by the run whose digest was granted (BHMS-PRG-023). */
export function grantedPrincipal(principal: Principal, program: Obj): Principal {
  const scopes: string[] = [];
  const pending: unknown[] = [
    ...(Array.isArray(program.steps) ? program.steps : []),
    ...(Array.isArray(program.finally) ? program.finally : []),
  ];
  while (pending.length) {
    const step = pending.pop() as Obj | undefined;
    if (!step || typeof step !== "object") continue;
    if (step.kind === "repeat" && Array.isArray(step.steps)) pending.push(...step.steps);
    if (step.kind === "if") {
      if (Array.isArray(step.then)) pending.push(...step.then);
      if (Array.isArray(step.else)) pending.push(...step.else);
    }
    if (step.kind === "parallel" && Array.isArray(step.branches)) {
      for (const b of step.branches) if (Array.isArray(b)) pending.push(...b);
    }
    const member = step.kind === "invoke" ? step.action : ["read", "waitUntil"].includes(step.kind) ? step.property : undefined;
    if (typeof step.deviceId === "string" && typeof member === "string") scopes.push(`invoke:${step.deviceId}/${member}`);
  }
  return principal.withScopes(scopes);
}

type ProgramEnvironment = Pick<DeviceServer, "programLimits" | "topology" | "visibleDevice"> & {
  observations: Pick<DeviceServer["observations"], "spec">;
  descriptionDigest?: (owner: Principal, deviceId: string) => string;
};

interface Source {
  schema?: Obj;
  observation?: boolean;
}

/** Follow declared schemas through references without inferring units for arithmetic. */
class ProgramUnits {
  private readonly sources = new Map<string, Set<Source>>();

  constructor(inputs: Obj, private readonly lists: ReadonlySet<string>) {
    for (const name of Object.keys(inputs)) this.sources.set(name, new Set([{ schema: inputs[name] }]));
  }

  private lookup(value: unknown): Source[] {
    const ref = reference(value);
    if (!ref) return [];
    const [name, tail] = ref;
    const trail = [...tail.matchAll(SELECTOR)];
    if (this.lists.has(name) && !trail.shift()?.[2]) return [];
    const sources = [...(this.sources.get(name) ?? [])];
    if (!trail.length) return sources;
    return sources.map(source => {
      let node = source.schema;
      for (const [, key, index] of trail) node = index ? node?.items : node?.properties?.[key];
      return { schema: node };
    });
  }

  private argument(target: Obj | undefined, value: unknown, path: string): void {
    if (!target) return;
    const unit = target["x-bhms-unit"];
    if (Array.isArray(value)) {
      value.forEach((item, i) => this.argument(target.items, item, `${path}[${i}]`));
    } else if (value && typeof value === "object") {
      if (unit && "unit" in value && "value" in value) this.argument(target, value.value, path + ".value");
      else for (const [key, item] of Object.entries(value)) this.argument(target.properties?.[key], item, path + "." + key);
    } else if (unit) {
      for (const origin of this.lookup(value)) {
        const source = origin.schema?.["x-bhms-unit"];
        if (source && unit !== source) throw new BhmsError("UNIT_MISMATCH", `${value} is in ${source}, the action takes ${unit}`, {
          field: path, bound: unit, hint: "convert a whole observation with let.convertTo or supply a value in the declared unit",
        });
      }
    }
  }

  inspect(step: PlanStep): void {
    const { raw, path } = step;
    let origins: Source[];
    if (step.property) {
      origins = [{ schema: { properties: { value: step.property.schema } }, observation: true }];
    } else if (step.action) {
      this.argument(step.action.input, raw.arguments, path + ".arguments");
      origins = [{ schema: step.action.output }];
    } else if (raw.kind === "let") {
      origins = this.lookup(raw.expr);
      if (raw.convertTo !== undefined) {
        const target = raw.convertTo;
        const units = new Set<string>();
        const bad = () => new BhmsError("INVALID_ARGUMENT", "conversion needs one known numeric observation unit", {
          field: path + ".expr", hint: 'reference a whole saved read or waitUntil, e.g. "${sample}"',
        });
        for (const origin of origins) {
          const schema = origin.observation && origin.schema?.properties.value;
          if (!["integer", "number"].includes(schema?.type)) throw bad();
          units.add(schema["x-bhms-unit"]);
        }
        if (units.size !== 1) throw bad();
        const [source] = units;
        if (!Object.hasOwn(UNITS, source) || !Object.hasOwn(UNITS, target)) {
          throw new BhmsError("INVALID_ARGUMENT", `unknown registry unit in ${source} to ${target}`,
            { field: path + ".convertTo", hint: "use units in the BHMS registry" });
        }
        if (UNITS[source].dimension !== UNITS[target].dimension) {
          throw new BhmsError("UNIT_MISMATCH", `cannot convert ${source} to ${target}`,
            { field: path + ".convertTo", bound: target, hint: "check dimensions" });
        }
        step.convertFrom = source;
        origins = [{ schema: { type: "number", "x-bhms-unit": target } }];
      }
    } else return;
    for (const name of [raw.saveAs, raw.appendTo]) {
      if (!name) continue;
      const dest = this.sources.get(name) ?? new Set<Source>();
      for (const origin of origins.length ? origins : [{}]) dest.add(origin);
      this.sources.set(name, dest);
    }
  }
}

/** The same object survives parallel joins. Checkpoints deliberately carry no process-local clock. */
export class SampleClock {
  private readonly samples = new Map<string, { observation: Observation; received: number }>();

  record(step: PlanStep, observation: Observation): void {
    if (step.raw.saveAs) this.samples.set(step.raw.saveAs, { observation, received: mono() });
  }

  childDeadline(step: PlanStep, vars: Obj, deadline: number): number {
    const limits: Record<string, number> = step.raw.maxSampleAgeMs ?? {};
    for (const [name, limit] of Object.entries(limits)) {
      const saved = this.samples.get(name);
      if (saved && saved.observation === vars[name]) {
        const { quality, ageMs } = saved.observation;
        if (quality === "valid" && ageMs !== null && Number.isInteger(ageMs) && ageMs >= 0 && ageMs < limit) {
          const expires = saved.received + (limit - ageMs);
          if (expires > mono()) {
            deadline = Math.min(deadline, expires);
            continue;
          }
        }
      }
      throw new BhmsError("STALE", `cannot establish a valid ${name} sample younger than ${limit} ms`, {
        field: step.path + ".maxSampleAgeMs." + name, bound: limit,
        hint: "check earlier acquisitions and obtain a current observation before another attempt",
      });
    }
    return deadline;
  }
}

/** Check before assignment or step completion, even for actions with no saveAs. */
export function qualityFailure(step: PlanStep, value: unknown): BhmsError | undefined {
  if (step.raw.requireQuality === undefined) return;
  const quality = measurementQuality(value);
  if (quality === "valid") return;
  return new BhmsError("STALE", `${step.raw.kind} on ${step.raw.deviceId} returned ${quality ?? "missing"} quality`, {
    hint: "check the measurement and any consumed samples before retrying",
  });
}

export function evalLet(step: PlanStep, vars: Obj): unknown {
  const sample = evalExpr(step.raw.expr, vars);
  if (step.convertFrom === undefined) return sample;
  const obs = sample as Observation | undefined;
  if (obs?.quality !== "valid" || typeof obs.value !== "number") {
    throw new BhmsError("STALE", "conversion needs a valid numeric observation", {
      field: step.path + ".expr", hint: "acquire a valid sample before continuing",
    });
  }
  if (obs.unit !== step.convertFrom) {
    throw new BhmsError("UNIT_MISMATCH", "observation disagrees with the planned unit", {
      field: step.path + ".expr", bound: step.convertFrom, hint: "review the current device description",
    });
  }
  return convert(obs.value, obs.unit, step.raw.convertTo);
}

export class Validator {
  private units!: ProgramUnits;
  private readonly limits: ProgramLimits;
  private count = 0;
  private executed = 0;
  private repeatDepth = 0;
  private readonly ids = new Set<string>();
  private names = new Set<string>();
  private listVars = new Set<string>();
  private samples = new Set<string>();
  private readonly effects: string[] = [];
  private readonly devices = new Set<string>();
  private readonly resources = new Set<string>();
  private readonly leaseResources = new Set<string>();
  private readonly sharedSteps: Plan["sharedSteps"] = [];
  private inputs: Record<string, Obj> = {};
  private required = new Set<string>();

  constructor(private readonly srv: ProgramEnvironment, private readonly principal: Principal, private readonly program: Obj) {
    this.limits = srv.programLimits;
  }

  private fail(code: ConstructorParameters<typeof BhmsError>[0], field: string, message: string, hint: string, bound?: unknown): BhmsError {
    return new BhmsError(code, message, { field, bound, hint });
  }

  run(): Plan {
    const program = this.program;
    const limits = this.limits;
    const size = Buffer.byteLength(canonicalString(program));
    if (size > limits.maxProgramBytes) {
      throw this.fail("OUT_OF_RANGE", "program", `the program is ${size} bytes of canonical JSON`, `keep programs under ${limits.maxProgramBytes} bytes`, { maximum: limits.maxProgramBytes });
    }
    try {
      validateDef("Program", program);
    } catch (e) {
      if (e instanceof BhmsError) throw this.fail("INVALID_ARGUMENT", e.field ? `program.${e.field}` : "program", e.message, e.hint);
      throw e;
    }
    if (!SUPPORTED_VERSIONS.includes(program.bhmsProgram)) {
      throw this.fail("INVALID_ARGUMENT", "program.bhmsProgram", `programs for ${program.bhmsProgram} are not served`, "write the program for a supported protocol version", [...SUPPORTED_VERSIONS]);
    }
    try {
      checkUnits(program.input, "program.input");
    } catch (e) {
      if (e instanceof RangeError) throw this.fail("INVALID_ARGUMENT", "program.input", e.message, "give every numeric input x-bhms-unit");
      throw e;
    }
    if (program.maxDurationMs > limits.maxDurationMs) {
      throw this.fail("OUT_OF_RANGE", "program.maxDurationMs", `maxDurationMs ${program.maxDurationMs} is above this server's limit ${limits.maxDurationMs}`, `declare at most ${limits.maxDurationMs} ms`, { maximum: limits.maxDurationMs });
    }
    this.inputs = program.input.properties ?? {};
    this.units = new ProgramUnits(this.inputs, this.listVars);
    if (program.descriptionDigests !== undefined && program.bhmsProgram < "2027-01-15") {
      throw this.fail("INVALID_ARGUMENT", "program.descriptionDigests", "descriptionDigests needs a v0.4 program",
        "use bhmsProgram 2027-01-15 or later with a supporting server");
    }
    this.required = new Set(program.input.required ?? []);
    this.names = new Set(Object.keys(this.inputs));
    const defined = new Set(Object.keys(this.inputs));
    const [steps, mainWorst] = this.walkSteps(program.steps, "program.steps", 0, 1, defined, new Set());
    let finallySteps: PlanStep[] = [];
    let finallyWorst = 0;
    if (Array.isArray(program.finally)) {
      const fDef = new Set(defined);
      [finallySteps, finallyWorst] = this.walkSteps(program.finally, "program.finally", 0, 1, fDef, new Set());
    }
    const cleanupDurationMs: number = program.cleanupDurationMs ?? finallyWorst;
    const worst = mainWorst + cleanupDurationMs;
    if (this.count > limits.maxSteps) {
      throw this.fail("OUT_OF_RANGE", "program.steps", `the program has ${this.count} steps`, `use at most ${limits.maxSteps} step objects`, { maximum: limits.maxSteps });
    }
    if (this.executed > limits.maxExecutedSteps) {
      throw this.fail("OUT_OF_RANGE", "program.steps", `the program can execute ${this.executed} steps`, `keep worst-case executions at or below ${limits.maxExecutedSteps}`, { maximum: limits.maxExecutedSteps });
    }
    if (this.names.size > limits.maxVariables) {
      throw this.fail("OUT_OF_RANGE", "program", `the program uses ${this.names.size} variables`, `use at most ${limits.maxVariables} inputs, saveAs names and repeat indices`, { maximum: limits.maxVariables });
    }
    for (const [name, value] of Object.entries(program.output ?? {})) this.refs(value, `program.output.${name}`, defined, new Set());
    if (worst > program.maxDurationMs) {
      throw this.fail("OUT_OF_RANGE", "program.maxDurationMs", `the worst-case duration is ${worst} ms, above the declared ${program.maxDurationMs} ms`, `declare maxDurationMs of at least ${worst} or shorten the program`, worst);
    }
    if (program.descriptionDigests && Object.keys(program.descriptionDigests).length !== this.devices.size) {
      throw this.fail("INVALID_ARGUMENT", "program.descriptionDigests", "unexpected device in descriptionDigests",
        "include exactly the devices addressed by invoke, read and waitUntil");
    }
    const progDigest = digest(program);
    const effect = this.effects.reduce((a, b) => (EFFECT_RANK[b] > EFFECT_RANK[a] ? b : a), "none");
    const info = {
      digest: progDigest, name: program.name, description: program.description, input: program.input, effect, worstCaseDurationMs: worst,
      maxDurationMs: program.maxDurationMs, stepCount: this.count, maxExecutedSteps: this.executed, devices: [...this.devices].sort(),
      resources: [...this.resources].sort(), requiresLease: this.leaseResources.size > 0,
    };
    return { program, digest: progDigest, steps, finallySteps, listVars: this.listVars, cleanupDurationMs, info, leaseResources: [...this.leaseResources].sort(), sharedSteps: this.sharedSteps };
  }

  private define(name: string, path: string): void {
    if (this.names.has(name)) throw this.fail("INVALID_ARGUMENT", path, `variable ${JSON.stringify(name)} is defined twice`, "give every input, saveAs and repeat index a distinct name (BHMS-PRG-002)");
    this.names.add(name);
  }

  private defineAppend(name: string, path: string, defined: Set<string>): void {
    if (Object.hasOwn(this.inputs, name)) {
      throw this.fail("INVALID_ARGUMENT", path, `variable ${JSON.stringify(name)} cannot shadow an input`, "choose a distinct list variable name for appendTo");
    }
    if (this.names.has(name) && !this.listVars.has(name)) {
      throw this.fail("INVALID_ARGUMENT", path, `variable ${JSON.stringify(name)} is already defined as a scalar`, "choose a distinct list variable name for appendTo");
    }
    this.names.add(name);
    this.listVars.add(name);
    defined.add(name);
  }

  private refs(value: unknown, path: string, defined: Set<string>, local: Set<string>): void {
    for (const name of references(value)) {
      if (!defined.has(name) && !local.has(name)) {
        throw this.fail("INVALID_ARGUMENT", path, `\${${name}} is undefined here or defined later`, "reference only inputs, earlier saveAs names and enclosing repeat indices");
      }
    }
  }

  private predicate(p: Obj, path: string, defined: Set<string>, local: Set<string>, depth = 1): void {
    if (depth > MAX_PREDICATE_DEPTH) throw this.fail("INVALID_ARGUMENT", path, "predicates nest deeper than 4", "flatten the predicate (all/any/not at most 4 levels, BHMS-PRG-002)");
    for (const key of ["all", "any"]) {
      if (key in p) {
        (p[key] as Obj[]).forEach((child, i) => this.predicate(child, `${path}.${key}[${i}]`, defined, local, depth + 1));
        return;
      }
    }
    if ("not" in p) { this.predicate(p.not, `${path}.not`, defined, local, depth + 1); return; }
    for (const member of ["left", "right", "tolerance"]) if (member in p) this.refs(p[member], `${path}.${member}`, defined, local);
  }

  private branchResources(steps: PlanStep[]): Set<string> {
    const out = new Set<string>();
    const q = [...steps];
    while (q.length) {
      const st = q.pop()!;
      if (st.action) for (const r of st.action.resources) out.add(r);
      if (st.property && st.property.readEffect === "transaction") {
        for (const r of st.property.resources.length > 0 ? st.property.resources : (st.device?.resources ?? [])) out.add(r);
      }
      q.push(...st.body, ...st.elseBody);
      for (const b of st.branches) q.push(...b);
    }
    return out;
  }

  private walkSteps(raw: Obj[], base: string, depth: number, multiplier: number, defined: Set<string>, local: Set<string>): [PlanStep[], number] {
    const out: PlanStep[] = [];
    let worst = 0;
    raw.forEach((r, position) => {
      const path = `${base}[${position}]`;
      const step: PlanStep = { raw: r, index: this.count, path, body: [], elseBody: [], branches: [] };
      this.count += 1;
      if ("id" in r) {
        if (this.ids.has(r.id)) throw this.fail("INVALID_ARGUMENT", `${path}.id`, `step id ${JSON.stringify(r.id)} is used twice`, "step ids must be unique");
        this.ids.add(r.id);
      }
      worst += this.step(step, depth, multiplier, defined, local);
      if (this.program.bhmsProgram >= "2027-01-15") this.units.inspect(step);
      else if (r.convertTo !== undefined || r.requireQuality !== undefined) {
        const member = r.convertTo !== undefined ? "convertTo" : "requireQuality";
        throw this.fail("INVALID_ARGUMENT", path + "." + member, member + " needs a v0.4 program", "use bhmsProgram 2027-01-15 or later");
      }
      out.push(step);
    });
    return [out, worst];
  }

  private step(step: PlanStep, depth: number, multiplier: number, defined: Set<string>, local: Set<string>): number {
    const { raw, path } = step;
    const kind = raw.kind as string;
    if (kind === "repeat") return this.repeat(step, depth, multiplier, defined, local);
    if (kind === "if") {
      if (depth + 1 > this.limits.maxDepth) throw this.fail("OUT_OF_RANGE", path, `if nesting exceeds ${this.limits.maxDepth}`, "flatten nested blocks", { maxDepth: this.limits.maxDepth });
      this.predicate(raw.predicate, `${path}.predicate`, defined, local);
      const beforeNames = new Set(this.names);
      const thenDef = new Set(defined);
      const [thenSteps, thenWorst] = this.walkSteps(raw.then, `${path}.then`, depth + 1, multiplier, thenDef, local);
      step.body = thenSteps;
      let elseWorst = 0;
      if (Array.isArray(raw.else)) {
        const thenNames = new Set(this.names);
        this.names = new Set(beforeNames);
        const elseDef = new Set(defined);
        const [elseSteps, ew] = this.walkSteps(raw.else, `${path}.else`, depth + 1, multiplier, elseDef, local);
        step.elseBody = elseSteps;
        elseWorst = ew;
        for (const n of thenNames) this.names.add(n);
        for (const k of thenDef) if (elseDef.has(k)) defined.add(k);
      } else {
        for (const k of thenDef) defined.add(k);
      }
      return Math.max(thenWorst, elseWorst);
    }
    if (kind === "parallel") {
      if (depth + 1 > this.limits.maxDepth) throw this.fail("OUT_OF_RANGE", path, `parallel nesting exceeds ${this.limits.maxDepth}`, "flatten nested blocks", { maxDepth: this.limits.maxDepth });
      const topo = this.srv.topology();
      const branchRes: Set<string>[] = [];
      const branchWorsts: number[] = [];
      const mergedDefs = new Set(defined);
      (raw.branches as Obj[][]).forEach((rawBranch, bi) => {
        const bDef = new Set(defined);
        const [parsedB, bw] = this.walkSteps(rawBranch, `${path}.branches[${bi}]`, depth + 1, multiplier, bDef, local);
        step.branches.push(parsedB);
        branchWorsts.push(bw);
        for (const k of bDef) mergedDefs.add(k);
        const bRes = this.branchResources(parsedB);
        for (const prevRes of branchRes) {
          if (topo.overlaps(bRes, prevRes)) {
            throw this.fail("INVALID_ARGUMENT", `${path}.branches[${bi}]`, "parallel branches touch overlapping or coupled resources", "split conflicting resources across sequential steps rather than parallel");
          }
        }
        branchRes.push(bRes);
      });
      for (const k of mergedDefs) defined.add(k);
      return branchWorsts.length > 0 ? Math.max(...branchWorsts) : 0;
    }
    this.executed += multiplier;
    if (kind === "breakIf") {
      if (this.repeatDepth <= 0) throw this.fail("INVALID_ARGUMENT", path, "breakIf is only valid inside a repeat step", "place breakIf inside a repeat body");
      this.predicate(raw.predicate, `${path}.predicate`, defined, local);
      return 0;
    }
    if (kind === "let") {
      this.refs(raw.expr, `${path}.expr`, defined, local);
      if (typeof raw.expr === "string" && raw.expr.includes("${") && !raw.expr.startsWith("$${")) {
        for (const m of raw.expr.matchAll(REF_INLINE)) {
          if (!defined.has(m[1]) && !local.has(m[1])) {
            throw this.fail("INVALID_ARGUMENT", `${path}.expr`, `\${${m[1]}} is undefined here or defined later`, "reference only inputs, earlier saveAs names and enclosing repeat indices");
          }
        }
      }
      if (raw.saveAs) { this.define(raw.saveAs, `${path}.saveAs`); defined.add(raw.saveAs); }
      if (raw.appendTo) this.defineAppend(raw.appendTo, `${path}.appendTo`, defined);
      return 0;
    }
    const pins = this.program.descriptionDigests;
    if (pins && ["invoke", "read", "waitUntil"].includes(kind) && !this.devices.has(raw.deviceId)) {
      const id = raw.deviceId;
      if (!Object.hasOwn(pins, id)) {
        throw this.fail("INVALID_ARGUMENT", "program.descriptionDigests", `missing reviewed description for ${id}`,
          "include every device addressed by the program");
      }
      const device = this.srv.visibleDevice(this.principal, id, `${path}.deviceId`);
      const current = this.srv.descriptionDigest?.(this.principal, id) ?? device.description().digest;
      if (pins[id] !== current) {
        throw this.fail("STALE", `program.descriptionDigests.${id}`, `${id} changed since program review`,
          "describe the device again and review units, constraints and dependent steps", current);
      }
    }
    if (kind === "invoke") {
      const device = this.srv.visibleDevice(this.principal, raw.deviceId, `${path}.deviceId`);
      const action = device.actions.get(raw.action);
      if (!action) {
        throw new BhmsError("UNKNOWN_ACTION", `${raw.deviceId} has no action ${JSON.stringify(raw.action)}`, { field: `${path}.action`, bound: [...device.actions.keys()].sort(), hint: `the actions are: ${[...device.actions.keys()].sort().join(", ") || "(none)"}` });
      }
      if (!this.principal.canInvoke(device.deviceId, action.name, device.capabilities, action.effect)) {
        throw new BhmsError("UNAUTHORIZED", `the principal may not invoke ${raw.deviceId}/${raw.action}`, { field: `${path}.action`, hint: `missing scope invoke:${raw.deviceId}/${raw.action} (BHMS-PRG-006)` });
      }
      step.device = device;
      step.action = action;
      this.arguments(device.deviceId, action, raw.arguments, `${path}.arguments`, defined, local);
      if (raw.maxSampleAgeMs !== undefined) {
        if (this.program.bhmsProgram < "2027-01-15") {
          throw this.fail("INVALID_ARGUMENT", path + ".maxSampleAgeMs", "maxSampleAgeMs needs a v0.4 program",
            "use bhmsProgram 2027-01-15 or later");
        }
        for (const name of Object.keys(raw.maxSampleAgeMs)) {
          if (!defined.has(name) || !this.samples.has(name)) {
            throw this.fail("INVALID_ARGUMENT", path + ".maxSampleAgeMs." + name,
              name + " is not a saved observation in scope", "name an earlier read or waitUntil saveAs");
          }
        }
      }
      if (raw.require !== undefined && this.program.bhmsProgram < "2027-01-15") {
        throw this.fail("INVALID_ARGUMENT", `${path}.require`, "invoke.require needs a v0.4 program",
          "set bhmsProgram to 2027-01-15 or later on a supporting server");
      }
      if (raw.require !== undefined && action.completionEvidence !== "measured") {
        throw this.fail("UNSUPPORTED", `${path}.require`, `${raw.deviceId}/${raw.action} cannot verify its effect`,
          "choose an action with measured completion evidence");
      }
      this.effects.push(action.effect);
      this.devices.add(device.deviceId);
      for (const r of action.resources) this.resources.add(r);
      if (action.requiresLease) for (const r of action.resources) this.leaseResources.add(r);
      else if (action.resources.length > 0) this.sharedSteps.push({ path, action: action.name, resources: [...action.resources] });
      if (raw.saveAs) { this.define(raw.saveAs, `${path}.saveAs`); defined.add(raw.saveAs); }
      if (raw.appendTo) this.defineAppend(raw.appendTo, `${path}.appendTo`, defined);
      return action.maxDurationMs;
    }
    if (kind === "read" || kind === "waitUntil") {
      const device = this.srv.visibleDevice(this.principal, raw.deviceId, `${path}.deviceId`);
      const property = this.srv.observations.spec(device, raw.property, `${path}.property`);
      step.device = device;
      step.property = property;
      this.devices.add(device.deviceId);
      const acquires = kind === "waitUntil" || raw.fresh || raw.maxAgeMs !== undefined || raw.challenge !== undefined;
      if (property.readEffect === "transaction" && acquires) {
        if (!this.principal.canInvoke(device.deviceId, property.name, device.capabilities)) {
          throw this.fail("UNAUTHORIZED", `${path}.property`, `a fresh read of ${device.deviceId}.${property.name} starts a device transaction`, `missing scope invoke:${device.deviceId}/${property.name} (BHMS-PRG-006)`);
        }
        const pRes = property.resources.length > 0 ? property.resources : device.resources;
        for (const r of pRes) this.resources.add(r);
        if (property.requiresLease) for (const r of pRes) this.leaseResources.add(r);
      }
      if (kind === "waitUntil") this.predicate(raw.predicate, `${path}.predicate`, defined, new Set([...local, "observed"]));
      if (raw.saveAs) {
        this.define(raw.saveAs, `${path}.saveAs`);
        defined.add(raw.saveAs);
        this.samples.add(raw.saveAs);
      }
      if (raw.appendTo) this.defineAppend(raw.appendTo, `${path}.appendTo`, defined);
      return kind === "waitUntil" ? raw.timeoutMs : (raw.timeoutMs ?? 1000);
    }
    if (kind === "assert") { this.predicate(raw.predicate, `${path}.predicate`, defined, local); return 0; }
    return raw.durationMs; // sleep
  }

  private repeat(step: PlanStep, depth: number, multiplier: number, defined: Set<string>, local: Set<string>): number {
    const { raw, path } = step;
    if (depth + 1 > this.limits.maxDepth) throw this.fail("OUT_OF_RANGE", path, `repeat nesting exceeds ${this.limits.maxDepth}`, "flatten nested repeats", { maxDepth: this.limits.maxDepth });
    const times = raw.times;
    const maxRepeat = this.limits.maxRepeat;
    let count: number;
    if (typeof times === "string") {
      const found = reference(times);
      const name = found && !found[1] ? found[0] : undefined;
      const spec = name ? this.inputs[name] : undefined;
      if (!spec || !this.required.has(name!) || spec.type !== "integer" || (spec.minimum ?? 0) < 1 || (spec.maximum ?? maxRepeat + 1) > maxRepeat) {
        throw this.fail(!spec || spec.type !== "integer" ? "INVALID_ARGUMENT" : "OUT_OF_RANGE", `${path}.times`,
          `repeat.times ${times} must name a required integer input with minimum >= 1 and maximum <= ${maxRepeat}`,
          `declare the input as {"type": "integer", "minimum": 1, "maximum": ${maxRepeat}, "x-bhms-unit": "1"} and list it in required (BHMS-PRG-003)`, { minimum: 1, maximum: maxRepeat });
      }
      step.timesInput = name;
      count = spec.maximum;
    } else {
      if (times > maxRepeat) throw this.fail("OUT_OF_RANGE", `${path}.times`, `repeat.times ${times} is above ${maxRepeat}`, `repeat at most ${maxRepeat} times`, { maximum: maxRepeat });
      count = times;
    }
    const inner = new Set(local);
    if (raw.as) { this.define(raw.as, `${path}.as`); inner.add(raw.as); }
    this.repeatDepth += 1;
    let body: PlanStep[], bodyWorst: number;
    try {
      [body, bodyWorst] = this.walkSteps(raw.steps, `${path}.steps`, depth + 1, multiplier * count, defined, inner);
    } finally {
      this.repeatDepth -= 1;
    }
    step.body = body;
    return count * bodyWorst;
  }

  private arguments(deviceId: string, action: ActionSpec, args: Obj, path: string, defined: Set<string>, local: Set<string>): void {
    const members = (action.input.properties ?? {}) as Record<string, Obj>;
    const policy = this.principal.boundsFor(deviceId, action.name);
    const empty = policy ? emptyEnvelopeMember(action.input, policy) : undefined;
    if (empty !== undefined) throw emptyEnvelope(deviceId, action.name, empty, `${path}.${empty}`);
    for (const name of Object.keys(args)) {
      if (!(name in members)) {
        throw this.fail("INVALID_ARGUMENT", `${path}.${name}`, `${name} is not an argument of ${action.name}`, `${action.name} accepts only: ${Object.keys(members).sort().join(", ") || "no members"}`);
      }
    }
    for (const name of (action.input.required ?? []) as string[]) {
      if (!(name in args)) throw this.fail("INVALID_ARGUMENT", `${path}.${name}`, `${path}.${name} is required`, `add ${name} to the step arguments`);
    }
    for (const [name, node] of Object.entries(members)) {
      if (!(name in args) && "default" in node) {
        const single = { type: "object", additionalProperties: false, properties: { [name]: node } };
        admitArguments(single as JsonSchema, {}, path, policy?.[name] ? { [name]: policy[name] } : undefined);
      }
    }
    for (const [name, value] of Object.entries(args)) {
      this.refs(value, `${path}.${name}`, defined, local);
      const found = reference(value);
      if (found) {
        if (found[0] in this.inputs && !found[1]) this.inputEnvelope({ ...members[name], ...(policy?.[name] ? effectiveBounds(members[name], policy[name]) : {}) }, this.inputs[found[0]], `${path}.${name}`);
        continue; // saved results are checked when the step is admitted
      }
      if (references(value).length > 0) continue;
      const single = { type: "object", additionalProperties: false, properties: { [name]: members[name] } };
      admitArguments(single as JsonSchema, { [name]: value }, path, policy?.[name] ? { [name]: policy[name] } : undefined);
    }
  }

  /** An argument that is exactly an input reference: the input's bounds must lie inside the action's envelope (BHMS-PRG-005). */
  private inputEnvelope(node: Obj, source: Obj, path: string): void {
    const unit = node["x-bhms-unit"];
    if (unit !== undefined && source["x-bhms-unit"] !== unit) {
      throw this.fail("UNIT_MISMATCH", path, `the input feeding ${path} is in ${JSON.stringify(source["x-bhms-unit"])}, the action takes ${unit}`, `declare the input in ${unit}`, unit);
    }
    const problems: string[] = [];
    if ("minimum" in node && !("minimum" in source && source.minimum >= node.minimum)) problems.push("minimum");
    if ("maximum" in node && !("maximum" in source && source.maximum <= node.maximum)) problems.push("maximum");
    if ("enum" in node && !("enum" in source && (source.enum as unknown[]).every((v) => (node.enum as unknown[]).some((e) => canonicalString(e) === canonicalString(v))))) problems.push("enum");
    if (problems.length > 0) {
      const bound = Object.fromEntries(problems.map((k) => [k, node[k]]));
      throw this.fail("OUT_OF_RANGE", path, `the input feeding ${path} allows values outside the action's envelope (${problems.join(", ")})`,
        `narrow the input's bounds to ${Object.entries(bound).map(([k, v]) => `${k} ${JSON.stringify(v)}`).join(", ")} (BHMS-PRG-005)`, bound);
    }
  }
}

// ------------------------------------------------------------------------------------------------ execution

class StepFailed extends Error {
  constructor(readonly error: ReturnType<BhmsError["toOperationError"]>) { super(error.message); }
}
class StepUnknown extends Error {}
class BreakLoop extends Error {}
class Halted extends Error {}
/** The server is closing: the program stays in flight and is settled at restart (BHMS-PRG-017). */
class Shutdown extends Error {}

/** A latch with a timed wait: `set()` wakes all parallel waiters early. */
class Wake {
  private flag = false;
  private readonly waiters = new Set<() => void>();
  set(): void { this.flag = true; for (const wake of this.waiters) wake(); }
  clear(): void { this.flag = false; }
  wait(ms: number): Promise<void> {
    if (this.flag) return Promise.resolve();
    return new Promise((resolve) => {
      const done = () => { clearTimeout(t); this.waiters.delete(done); resolve(); };
      const t = setTimeout(done, Math.max(0, ms));
      this.waiters.add(done);
    });
  }
}

/** Give every branch its own append buffers, then commit completed results in declaration order. */
export function parallelVariables(parent: Obj, plan: Plan, count: number) {
  const before = { ...parent };
  const lengths = new Map<string, number>();
  for (const key of plan.listVars) lengths.set(key, before[key]?.length ?? 0);
  const snapshots = Array.from({ length: count }, () => {
    const copy = { ...before };
    for (const key of plan.listVars) if (Array.isArray(before[key])) copy[key] = [...before[key]];
    return copy;
  });
  const merge = () => {
    for (const snapshot of snapshots) {
      for (const [key, value] of Object.entries(snapshot)) {
        const start = lengths.get(key);
        if (start !== undefined) (parent[key] ??= []).push(...value.slice(start));
        else if (!Object.is(value, before[key])) parent[key] = value;
      }
    }
  };
  return { snapshots, merge };
}

interface Run {
  rec: OperationRecord;
  plan: Plan;
  principal: Principal;
  leaseId?: string;
  variables: Record<string, unknown>;
  samples: SampleClock;
  deadlineMono: number;
  wake: Wake;
  halted: boolean;
  shutdown: boolean;
  stopped?: boolean;
  done: number;
  task?: Promise<void>;
}

const derivedKey = (parentId: string, path: string): string => "d-" + createHash("sha256").update(`${parentId}/${path}`).digest("hex").slice(0, 40);

/**
 * BHMS-PRG-006 with BHMS-LSE-014: a step that does not require a lease but uses a resource the program's own lease holds runs
 * under that lease, so the lease must cover all of that step's resources. Refused at `programs/run`, before anything is
 * recorded, naming the step: at run time the step would be refused by the program's own lease, which reads as a conflict
 * with nobody.
 */
function checkSharedSteps(plan: Plan, lease: Lease): void {
  const held = new Set(lease.resources);
  for (const { path, action, resources } of plan.sharedSteps) {
    const covered = [...new Set(resources)].filter((r) => held.has(r)).sort();
    const missing = [...new Set(resources)].filter((r) => !held.has(r)).sort();
    if (covered.length === 0 || missing.length === 0) continue;
    throw new BhmsError("LEASE_CONFLICT", `${path} (${action}) uses ${resources.join(", ")}; the lease you run the program under holds ${covered.join(", ")} but not ${missing.join(", ")}`, {
      field: "leaseId", bound: missing,
      hint: `acquire one lease that also covers ${missing.join(", ")} and run the program under it: a step that uses a leased resource must present a lease covering all of its resources (BHMS-PRG-006, BHMS-LSE-014)`,
    });
  }
}

/** `effect` (and, when `verified`, the carried-up `evidence`) of a program from its children (BHMS-PRG-016). */
export function programOutcome(children: OperationRecord[]): { effect: Effect; evidence?: Operation["evidence"] } {
  const effectful = children.filter((c) => c.data.effectClass !== "none" && c.dispatched);
  if (effectful.length === 0) return { effect: "none" };
  if (effectful.some((c) => c.state === "unknown" || c.op.effect === "unknown")) return { effect: "unknown" };
  if (!effectful.every((c) => c.op.effect === "verified")) return { effect: "unverified" };
  const observations: Record<string, Observation> = {};
  effectful.forEach((child, i) => {
    for (const [prop, obs] of Object.entries(child.op.evidence?.observations ?? {})) observations[`s${i + 1}_${prop}`] = obs;
  });
  return { effect: "verified", evidence: { kind: "measured", observations } };
}

export class ProgramRunner {
  private readonly runs = new Map<string, Run>();
  private readonly programs = new Map<string, StoredProgram>();
  private readonly registrySearch = new RegistrySearch();

  search(principal: Principal, params: Record<string, unknown>): Promise<Record<string, unknown>> {
    return this.registrySearch.search(principal, params, this.programs, this.server.opts.maxPageSize);
  }

  constructor(private readonly server: DeviceServer, loaded: StoredProgram[]) {
    for (const p of loaded) this.programs.set(p.digest, p);
  }

  // ------------------------------------------------------------------------------------------------ validation and registry

  validate(principal: Principal, program: Obj): Plan {
    if (program.resumable === true && (!this.server.store.durable || !this.server.store.metaSet || !this.server.store.metaGet)) {
      throw new BhmsError("UNSUPPORTED", "this journal cannot persist checkpoints", { field: "program.resumable" });
    }
    return new Validator(this.server, principal, program).run();
  }

  validateOnly(principal: Principal, program: Obj, args?: Obj): Plan {
    const runner = principal.programGrant(digest(program)) ? grantedPrincipal(principal, program) : principal;
    const plan = this.validate(runner, program);
    if (args !== undefined) admitArguments(plan.program.input, args);
    return plan;
  }

  register(principal: Principal, program: Obj): Obj {
    if (!principal.has("programs:register")) throw new BhmsError("UNAUTHORIZED", "programs/register needs the programs:register scope", { hint: "missing scope programs:register" });
    const plan = this.validate(principal, program);
    const existing = this.programs.get(plan.digest);
    if (existing) return existing.info;
    const stored: StoredProgram = { digest: plan.digest, program, info: plan.info };
    try {
      this.server.store.writeProgram(stored);
    } catch (e) {
      if (e instanceof StoreError) { this.server.journalFailed(e); throw this.server.journalBusy(); }
      throw e;
    }
    this.programs.set(plan.digest, stored);
    return stored.info;
  }

  get(principal: Principal, programDigest: string): StoredProgram {
    if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "programs/get needs the read scope", { hint: "missing scope read" });
    const stored = this.programs.get(programDigest);
    if (!stored) throw new BhmsError("INVALID_ARGUMENT", `no registered program ${programDigest}`, { field: "digest", hint: "register it with programs/register, or run it inline (BHMS-PRG-020)" });
    return stored;
  }

  list(principal: Principal, after: string | undefined, limit: number): { infos: Obj[]; next?: string } {
    if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "programs/list needs the read scope", { hint: "missing scope read" });
    const rows = [...this.programs.values()].sort((a, b) => (a.digest < b.digest ? -1 : 1)).filter((p) => after === undefined || p.digest > after);
    const page = rows.slice(0, limit);
    return { infos: page.map((p) => p.info), next: rows.length > limit ? page[page.length - 1].digest : undefined };
  }

  // ------------------------------------------------------------------------------------------------ run

  /** `programs/run` from key lookup to the start of execution (BHMS-PRG-022). */
  async run(principal: Principal, params: Obj): Promise<{ rec: OperationRecord; replayed: boolean }> {
    const programDigest: string = params.digest ?? digest(params.program);
    const intent: Obj = { method: "programs/run", digest: programDigest, arguments: params.arguments };
    if (params.deadlineMs !== undefined) intent.deadlineMs = params.deadlineMs;
    const requestDigest = digest(intent);
    return this.server.executor.keyed(principal, params.operationKey, requestDigest, params.waitMs, (key, origin) => this.admit(principal, params, programDigest, key, origin, requestDigest));
  }

  private async admit(principal: Principal, params: Obj, programDigest: string, key: string, origin: "client" | "server", requestDigest: string): Promise<OperationRecord> {
    const srv = this.server;
    let program: Obj | undefined = params.program;
    if (program === undefined) {
      const stored = this.programs.get(programDigest);
      if (!stored) throw new BhmsError("INVALID_ARGUMENT", `no registered program ${programDigest}`, { field: "digest", hint: "register it with programs/register, or send it inline (BHMS-PRG-020)" });
      program = stored.program;
    }
    if (!principal.canRunProgram(programDigest)) {
      throw new BhmsError("UNAUTHORIZED", "the principal may not run this program", {
        field: "program", hint: `missing scope programs:run or the exact grant programs:run:${programDigest}`,
      });
    }
    if (principal.programGrant(programDigest)) principal = grantedPrincipal(principal, program);
    const plan = this.validate(principal, program);
    const { admitted, differs } = admitArguments(plan.program.input, params.arguments);
    let lease: Lease | undefined;
    if (plan.leaseResources.length > 0 || params.leaseId !== undefined) lease = srv.leases.check(principal.id, params.leaseId, plan.leaseResources);
    if (lease) checkSharedSteps(plan, lease);
    srv.requireJournal();
    const now = Date.now();
    const op: Operation = {
      operationId: newId("op"), operationKey: key, keyOrigin: origin, kind: "program", programDigest, arguments: params.arguments, requestDigest,
      state: "accepted", cancel: { state: "none" }, effect: "none", progress: { stepsCompleted: 0, stepsTotal: plan.info.maxExecutedSteps },
      createdAt: iso(now), updatedAt: iso(now),
    };
    if (differs) op.admittedArguments = admitted;
    if (lease) { op.leaseId = lease.leaseId; op.fence = lease.fence; }
    const data: StoredOperation = {
      id: op.operationId, principal: principal.id, op, history: [], resources: plan.info.resources, effectClass: plan.info.effect, cancelSupported: true,
      onLeaseLoss: "finish", completionEvidence: "none", maxDurationMs: plan.program.maxDurationMs, admitted, lastCompletedStep: null,
    };
    let bound = plan.program.maxDurationMs as number;
    if (plan.program.resumable) {
      const { scopes, bounds, gateway, budgets } = principal;
      data.programContext = {
        authority: { scopes, bounds, gateway, budgets },
        equipment: Object.fromEntries(plan.info.devices.map((id: string) => [id, srv.devices.get(id)!.digest])),
      };
    }
    if (params.deadlineMs !== undefined) {
      data.deadlineMs = now + params.deadlineMs;
      op.deadlineAt = iso(now + params.deadlineMs);
      bound = Math.min(bound, params.deadlineMs);
    }
    let rec: OperationRecord;
    try {
      rec = srv.journal.create(data);
    } catch (e) {
      if (e instanceof StoreError) { srv.journalFailed(e); throw srv.journalBusy(); }
      throw e;
    }
    try {
      srv.journal.makeDurable(rec); // durable before it is answered or announced (Ruling R57)
    } catch (e) {
      if (!(e instanceof StoreError)) throw e;
      srv.journalFailed(e); // written, not durable: never run; it ends rejected
      srv.journal.transition(rec, "rejected", { error: new BhmsError("INTERNAL", `the program operation could not be made durable (${e.message}); no step was run`, { mayHaveActed: false, hint: "retry later with a new operationKey" }).toOperationError() });
      return rec;
    }
    const run: Run = { rec, plan, principal, leaseId: lease?.leaseId, variables: { ...admitted }, samples: new SampleClock(), deadlineMono: mono() + bound, wake: new Wake(), halted: false, shutdown: false, done: 0 };
    if (plan.program.resumable) {
      try { this.saveCheckpoint(run, 0); }
      catch (error) {
        if (!(error instanceof StoreError)) throw error;
        srv.journalFailed(error);
        try {
          this.failRun(run, new BhmsError("INTERNAL", "could not persist the initial checkpoint", { mayHaveActed: false }).toOperationError());
        } catch (failure) {
          if (failure instanceof StoreError) throw srv.journalBusy();
          throw failure;
        }
        return rec;
      }
    }
    this.runs.set(rec.id, run);
    run.task = this.execute(run);
    return rec;
  }

  private checkpointChecksum(rec: OperationRecord, checkpoint: Obj): string {
    return digest({ checkpoint, owner: rec.principal, request: rec.op.requestDigest, context: rec.data.programContext,
      createdAt: rec.op.createdAt, duration: rec.data.maxDurationMs, deadline: rec.data.deadlineMs ?? null });
  }

  private saveCheckpoint(run: Run, nextIndex: number): void {
    const { rec, variables, done } = run;
    const checkpoint = { nextIndex, variables, done, program: run.plan.program, operationId: rec.id,
      children: this.server.journal.children(rec.id).map(c => c.id).sort() };
    this.server.store.metaSet!(`prog:${rec.id}`, JSON.stringify({ ...checkpoint, checksum: this.checkpointChecksum(rec, checkpoint) }));
    this.server.store.sync();
  }

  private clearCheckpoint(opId: string): void {
    try {
      this.server.store.metaDelete?.(`prog:${opId}`);
    } catch { /* ignore */ }
  }

  // ------------------------------------------------------------------------------------------------ execution

  private invalidateCheckpoint(run: Run): void {
    // Neither cleanup nor an effectful read has a replayable child operation.
    if (!run.plan.program.resumable) return;
    this.server.store.metaSet!(`prog:${run.rec.id}`, "");
    this.server.store.sync();
  }

  private async execute(run: Run, startIndex = 0): Promise<void> {
    const j = this.server.journal;
    let isShutdown = false;
    try {
      let failure: unknown;
      try { await this.steps(run, run.plan.steps, "", startIndex); }
      catch (error) { failure = error; }
      if (run.shutdown || failure instanceof Shutdown) { isShutdown = true; return; }
      if (run.plan.finallySteps.length && !run.stopped && run.rec.state !== "accepted" && !(failure instanceof StoreError)) {
        this.invalidateCheckpoint(run);
        run.halted = false;
        if (run.plan.program.cleanupDurationMs !== undefined) {
          run.deadlineMono = Math.min(run.deadlineMono, mono() + run.plan.cleanupDurationMs);
        }
        try { await this.steps(run, run.plan.finallySteps, "finally/"); }
        catch (error) {
          if (!(failure instanceof StepUnknown) || error instanceof StoreError) failure = error;
        }
      }
      if (run.shutdown || failure instanceof Shutdown) { isShutdown = true; return; }
      if (failure instanceof StepUnknown) {
        j.transition(run.rec, "unknown", { error: unknownError("a child outcome is unknown; the program stopped") });
      } else if (failure instanceof StepFailed) this.failRun(run, failure.error);
      else if (failure instanceof Halted || (!failure && run.halted)) this.halt(run);
      else if (failure) throw failure;
      else {
        const output = resolve(run.plan.program.output ?? {}, run.variables);
        const o = this.outcome(run);
        j.transition(run.rec, "completed", { result: output, hasResult: true, effect: o.effect, evidence: o.evidence });
      }
    } catch (e) {
      if (e instanceof StoreError) {
        this.server.journalFailed(e);
        try {
          if (!run.rec.settled) this.failRun(run, new BhmsError("INTERNAL", "program journal failed").toOperationError());
        } catch { this.server.log(`could not record the outcome of program ${run.rec.id}; it is settled at restart`); }
      } else {
        this.server.log(`program ${run.rec.id} failed unexpectedly: ${e instanceof Error ? e.stack : String(e)}`);
        try {
          if (run.rec.state === "accepted") j.transition(run.rec, "rejected", { error: new BhmsError("INTERNAL", "the program could not start", { hint: "this is a server bug" }).toOperationError() });
          else if (!run.rec.settled) j.transition(run.rec, "unknown", { error: unknownError("the program coordinator failed") });
        } catch { /* nothing more can be recorded */ }
      }
    } finally {
      if (!isShutdown) this.clearCheckpoint(run.rec.id);
      this.runs.delete(run.rec.id);
    }
  }

  private children(run: Run): OperationRecord[] { return this.server.journal.children(run.rec.id); }
  private outcome(run: Run): { effect: Effect; evidence?: Operation["evidence"] } { return programOutcome(this.children(run)); }
  private acted(children: OperationRecord[]): boolean { return children.some((c) => c.dispatched && c.data.effectClass !== "none"); }

  private failRun(run: Run, error: ReturnType<BhmsError["toOperationError"]>): void {
    const j = this.server.journal;
    const kids = this.children(run);
    const acted = !!run.rec.data.transactionRead || this.acted(kids);
    const payload = { ...error, mayHaveActed: acted };
    if ((payload.bhmsCode === "DEVICE_FAULT" || payload.bhmsCode === "UNVERIFIED") && !acted) payload.bhmsCode = "INTERNAL";
    if (run.rec.state === "accepted") {
      j.transition(run.rec, "rejected", { error: { ...payload, mayHaveActed: false } });
      return;
    }
    const o = programOutcome(kids);
    j.transition(run.rec, "failed", { error: payload, effect: o.effect, evidence: o.evidence, proof: acted ? undefined : "no effectful step was dispatched" });
  }

  private halt(run: Run): void {
    const j = this.server.journal;
    if (run.rec.settled) return;
    if (run.rec.state === "accepted") { j.transition(run.rec, "canceled", { detail: "canceled before the first step" }); return; }
    const o = this.outcome(run);
    j.transition(run.rec, "canceled", { effect: o.effect, evidence: o.evidence, detail: `no further steps after ${run.done} completed step(s)` });
  }

  private checkBoundary(run: Run, step?: PlanStep): void {
    if (run.shutdown) throw new Shutdown();
    if (run.halted) throw new Halted();
    const pins = run.plan.program.descriptionDigests;
    if (pins && step?.device && step.device.description().digest !== pins[step.device.deviceId]) {
      throw new StepFailed(new BhmsError("STALE", `${step.device.deviceId} changed during program execution`, {
        field: `program.descriptionDigests.${step.device.deviceId}`, hint: "review the current description",
      }).toOperationError());
    }
    if (mono() >= run.deadlineMono) {
      throw new StepFailed(new BhmsError("DEADLINE_EXCEEDED", "the program exceeded its maxDurationMs or deadline; no further step started", {
        mayHaveActed: true, hint: "inspect the child operations before running a compensating program",
      }).toOperationError());
    }
    if (run.leaseId !== undefined) {
      try {
        this.server.leases.check(run.principal.id, run.leaseId, run.plan.leaseResources);
      } catch (e) {
        if (e instanceof BhmsError) throw new StepFailed(e.toOperationError());
        throw e;
      }
    }
  }

  /** Move the program to `running` (a barrier commit via `dispatching`) before its first step can act. */
  private begin(run: Run): void {
    if (run.rec.state === "accepted") {
      this.server.journal.transition(run.rec, "dispatching");
      this.server.journal.transition(run.rec, "running", { detail: "first step started" });
    }
  }

  private startStep(run: Run, step: PlanStep, path: string, child?: OperationRecord): void {
    this.begin(run);
    const raw = step.raw;
    // Even a request without fresh can start a transaction on an empty cache.
    const transactionRead = step.property?.readEffect === "transaction";
    this.server.journal.annotate(run.rec, "step", `${raw.kind} ${path}`, {
      stepIndex: step.index, childOperationId: child?.id, transactionRead,
    });
    if (transactionRead) this.invalidateCheckpoint(run);
  }

  private finishStep(run: Run, step: PlanStep): void {
    run.done += 1;
    this.server.journal.setProgress(run.rec, { stepsCompleted: run.done, stepsTotal: run.plan.info.maxExecutedSteps }, step.index);
  }

  private assignTarget(vars: Obj, step: PlanStep, value: unknown): void {
    const error = qualityFailure(step, value);
    if (error) throw new StepFailed(error.toOperationError());
    const saveAs = step.raw.saveAs as string | undefined;
    const appendTo = step.raw.appendTo as string | undefined;
    if (saveAs) vars[saveAs] = value;
    if (appendTo) {
      const existing = vars[appendTo];
      if (Array.isArray(existing)) existing.push(value);
      else vars[appendTo] = [value];
    }
  }

  private async steps(run: Run, steps: PlanStep[], prefix: string, startAt = 0, vars: Obj = run.variables): Promise<void> {
    for (let position = startAt; position < steps.length; position++) {
      const step = steps[position];
      const path = `${prefix}${position}`;
      const kind = step.raw.kind as string;
      if (kind === "repeat") {
        const times = step.timesInput ? (vars[step.timesInput] as number) : (step.raw.times as number);
        const name = step.raw.as as string | undefined;
        for (let i = 0; i < times; i++) {
          if (name) vars[name] = i;
          try {
            await this.steps(run, step.body, `${path}/${i}/`, 0, vars);
          } catch (e) {
            if (e instanceof BreakLoop) break;
            throw e;
          }
        }
        if (name) delete vars[name];
        if (prefix === "" && run.plan.program.resumable) this.saveCheckpoint(run, position + 1);
        continue;
      }
      if (kind === "if") {
        this.checkBoundary(run);
        if (evaluate(step.raw.predicate, vars)) await this.steps(run, step.body, `${path}.then/`, 0, vars);
        else if (step.elseBody.length > 0) await this.steps(run, step.elseBody, `${path}.else/`, 0, vars);
        if (prefix === "" && run.plan.program.resumable) this.saveCheckpoint(run, position + 1);
        continue;
      }
      if (kind === "parallel") {
        this.checkBoundary(run);
        const { snapshots, merge } = parallelVariables(vars, run.plan, step.branches.length);
        let failure: unknown;
        await Promise.all(step.branches.map(async (branch, bi) => {
          try { await this.steps(run, branch, `${path}.b${bi}/`, 0, snapshots[bi]); }
          catch (error) {
            if (!failure || error instanceof StepUnknown || error instanceof StoreError) failure = error;
            if (!run.shutdown && !run.halted) this.interrupt(run, "parallel branch failed");
          }
        }));
        if (failure) throw failure;
        merge();
        if (prefix === "" && run.plan.program.resumable) this.saveCheckpoint(run, position + 1);
        continue;
      }
      this.checkBoundary(run, step);
      if (kind === "invoke") {
        await this.invoke(run, vars, step, path);
      } else {
        this.startStep(run, step, path);
        if (kind === "read") await this.read(run, vars, step);
        else if (kind === "waitUntil") await this.waitUntil(run, vars, step);
        else if (kind === "breakIf") {
          if (evaluate(step.raw.predicate, vars)) {
            this.finishStep(run, step);
            throw new BreakLoop();
          }
        } else if (kind === "let") {
          let val: unknown;
          try {
            val = evalLet(step, vars);
          } catch (e) {
            if (e instanceof BhmsError) throw new StepFailed(e.toOperationError());
            throw new StepFailed(new BhmsError("INVALID_ARGUMENT", `let ${path}: ${(e as Error).message}`, { field: `program.steps[${path}].expr`, hint: "check expression syntax and referenced variables" }).toOperationError());
          }
          this.assignTarget(vars, step, val);
        } else if (kind === "assert") {
          if (!evaluate(step.raw.predicate, vars)) {
            throw new StepFailed(new BhmsError("STALE", `assert failed: ${step.raw.message}`, { hint: step.raw.message }).toOperationError());
          }
        } else await this.sleep(run, step.raw.durationMs / 1000);
      }
      this.finishStep(run, step);
      if (prefix === "" && run.plan.program.resumable) this.saveCheckpoint(run, position + 1);
    }
  }

  /** Sleep the full duration (bounded by the program deadline); cancellation or stop ends it early. */
  private async sleep(run: Run, seconds: number): Promise<void> {
    const truncated = mono() + seconds * 1000 > run.deadlineMono;
    const end = Math.min(mono() + seconds * 1000, run.deadlineMono);
    for (let remaining = end - mono(); remaining > 0; remaining = end - mono()) {
      run.wake.clear();
      await run.wake.wait(remaining);
      if (run.shutdown) throw new Shutdown();
      if (run.halted) throw new Halted();
    }
    if (truncated) this.checkBoundary(run);
  }

  /**
   * The lease an invoke step presents: the program's lease when the step requires one or when that lease holds any resource
   * the step uses (a held lease refuses a request that does not present it, BHMS-LSE-014; admission made sure it then covers
   * all of them, BHMS-PRG-006). The step's admission checks it like any other request's ({@link LeaseManager.admit}).
   */
  private stepLease(run: Run, action: ActionSpec): string | undefined {
    if (run.leaseId === undefined) return undefined;
    if (action.requiresLease) return run.leaseId;
    const lease = this.server.leases.get(run.leaseId);
    return lease && action.resources.some((r) => lease.resources.includes(r)) ? run.leaseId : undefined;
  }

  private async invoke(run: Run, vars: Obj, step: PlanStep, path: string): Promise<void> {
    const srv = this.server;
    const action = step.action!;
    let args: Obj;
    let deadline: number;
    try {
      deadline = run.samples.childDeadline(step, vars, run.deadlineMono);
      args = resolve(step.raw.arguments, vars) as Obj;
    } catch (e) {
      if (e instanceof BhmsError) throw new StepFailed(e.toOperationError());
      throw new StepFailed(new BhmsError("INVALID_ARGUMENT", `step ${path}: a reference could not be resolved (${(e as Error).message})`, {
        field: `program.steps[${path}].arguments`, hint: "check the saved value the step refers to",
      }).toOperationError());
    }
    const leaseId = this.stepLease(run, action);
    const pin = run.plan.program.descriptionDigests?.[step.device!.deviceId];
    const intent = { deviceId: step.device!.deviceId, action: action.name, arguments: args,
      ...(pin !== undefined ? { descriptionDigest: pin } : {}),
      ...(step.raw.require !== undefined ? { require: step.raw.require } : {}) };
    const params = { ...intent, ...(leaseId !== undefined ? { leaseId } : {}) } as unknown as ActionsInvokeParams;
    const key = derivedKey(run.rec.id, path);
    const requestDigest = intentDigest(intent);
    const deadlineAtMs = Date.now() + Math.max(0, deadline - mono());
    // The program is durably dispatching before its first child exists, so a crash never leaves a dispatched child under a
    // program that still reads accepted (BHMS-PRG-017, BHMS-OPS-080).
    this.begin(run);
    let child: OperationRecord;
    try {
      child = await srv.executor.admit(run.principal, params, key, "derived", requestDigest, {
        parentId: run.rec.id, deadlineAtMs, beforeAcquire: () => this.checkBoundary(run, step),
      });
    } catch (e) {
      if (e instanceof BhmsError) throw new StepFailed(e.toOperationError());
      throw e;
    }
    if (run.halted && !child.settled && child.op.cancel.state === "none") srv.executor.cancel(child, "program interrupted");
    this.startStep(run, step, path, child);
    while (!child.settled) {
      let remaining = run.deadlineMono - mono();
      if (remaining <= 0 && child.op.cancel.state === "none") {
        srv.executor.cancel(child, "program maxDurationMs exceeded");
        remaining = srv.opts.cancelGraceMs;
      }
      await srv.journal.wait(child, Math.max(10, remaining));
      if (run.shutdown) throw new Shutdown();
      if (!child.settled && run.deadlineMono + srv.opts.cancelGraceMs < mono()) break;
    }
    if (child.state === "completed") {
      this.assignTarget(vars, step, child.op.result);
      return;
    }
    if (child.state === "unknown" || !child.settled) throw new StepUnknown();
    if (run.halted && child.state === "canceled") throw new Halted();
    if (mono() >= run.deadlineMono) this.checkBoundary(run);
    const error = child.op.error ?? new BhmsError("INTERNAL", `step ${path} ended ${child.state}`, { mayHaveActed: child.dispatched, hint: "inspect the child operation" }).toOperationError();
    throw new StepFailed({ ...error, message: `step ${path} (${action.name}): ${error.message}`.slice(0, 2000) });
  }

  private async acquire(run: Run, step: PlanStep, until: number, fresh?: boolean): Promise<Observation> {
    const raw = step.raw;
    const expired = () => new StepFailed(new BhmsError("DEADLINE_EXCEEDED",
      `read of ${step.device!.deviceId}.${step.property!.name} timed out`,
      { mayHaveActed: true, hint: "check the sensor" }).toOperationError());
    const remaining = until - mono();
    if (remaining <= 0) throw expired();
    let timer: NodeJS.Timeout | undefined;
    try {
      const timedOut = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(expired()), Math.ceil(remaining));
      });
      const observation = await Promise.race([
        this.server.observations.read(step.device!, step.property!.name, {
          maxAgeMs: raw.maxAgeMs, fresh, challenge: raw.challenge, principal: run.principal,
          // Promise.race cannot withdraw a pending bus reservation. Check again at the getter.
          beforeAcquire: () => {
            if (mono() >= until || run.rec.settled) throw expired();
            this.checkBoundary(run, step);
          },
          leaseId: step.property!.readEffect === "transaction" && step.property!.requiresLease ? run.leaseId : undefined,
        }),
        timedOut,
      ]);
      run.samples.record(step, observation);
      if (mono() >= until) throw expired();
      this.checkBoundary(run, step);
      return observation;
    } finally {
      clearTimeout(timer);
    }
  }

  private async read(run: Run, vars: Obj, step: PlanStep): Promise<void> {
    const until = Math.min(mono() + (step.raw.timeoutMs ?? 1000), run.deadlineMono);
    try {
      this.assignTarget(vars, step, await this.acquire(run, step, until, step.raw.fresh));
    } catch (e) {
      if (e instanceof BhmsError) throw new StepFailed(e.toOperationError());
      throw e;
    }
  }

  private async waitUntil(run: Run, vars: Obj, step: PlanStep): Promise<void> {
    const raw = step.raw;
    const poll = Math.max(10, raw.pollMs ?? 100);
    const until = Math.min(mono() + raw.timeoutMs, run.deadlineMono);
    const fresh = step.property!.getter !== undefined;
    for (;;) {
      let observation: Observation | undefined;
      try {
        this.checkBoundary(run, step);
        observation = await this.acquire(run, step, until, fresh || undefined);
      } catch (e) {
        if (!(e instanceof BhmsError)) throw e;
      }
      if (observation && observation.quality === "valid" && evaluate(raw.predicate, { ...vars, observed: observation })) {
        this.assignTarget(vars, step, observation);
        return;
      }
      if (mono() + poll > until) {
        throw new StepFailed(new BhmsError("DEADLINE_EXCEEDED", `waitUntil on ${step.device!.deviceId}.${step.property!.name} timed out after ${raw.timeoutMs} ms`, {
          mayHaveActed: true, hint: "the condition never held on a valid observation (BHMS-PRG-013)",
        }).toOperationError());
      }
      run.wake.clear();
      await run.wake.wait(poll);
      if (run.shutdown) throw new Shutdown();
      if (run.halted) throw new Halted();
    }
  }

  // ------------------------------------------------------------------------------------------------ cancel, stop, lease loss

  /** `operations/cancel` on a program: no further steps; the running child is cancelled (BHMS-PRG-014). */
  cancel(rec: OperationRecord, reason: string | undefined): void {
    if (rec.terminal) return;
    const j = this.server.journal;
    if (rec.op.cancel.state === "none" || rec.op.cancel.state === "refused") j.setCancel(rec, "requested", { reason });
    const run = this.runs.get(rec.id);
    if (!run) return;
    this.interrupt(run, reason ?? "program canceled");
  }

  private interrupt(run: Run, reason: string): void {
    run.halted = true;
    run.wake.set();
    for (const child of this.children(run)) {
      if (!child.settled && child.op.cancel.state === "none") this.server.executor.cancel(child, reason);
    }
  }

  /** Stop every running program with steps on `deviceId` (BHMS-PRG-014, BHMS-AUTH-021). */
  stopDevice(deviceId: string, reason: string): void {
    for (const run of [...this.runs.values()]) {
      if (!(run.plan.info.devices as string[]).includes(deviceId) || run.rec.settled) continue;
      try {
        this.server.journal.annotate(run.rec, "stop", `stop of ${deviceId}: ${reason}`);
        if (run.rec.op.cancel.state === "none" || run.rec.op.cancel.state === "refused") this.server.journal.setCancel(run.rec, "requested", { reason: `stop: ${reason}` });
      } catch (e) {
        if (!(e instanceof StoreError)) throw e;
        this.server.journalFailed(e);
      }
      run.stopped = true;
      this.interrupt(run, `stop: ${reason}`);
    }
  }

  /** No new step starts under an ended lease (BHMS-LSE-012): wake runs so their boundary check fails. */
  onLeaseEnd(lease: Lease): void {
    for (const run of this.runs.values()) if (run.leaseId === lease.leaseId) run.wake.set();
  }

  /** Leave running programs in flight (they are settled at restart) and stop their loops. */
  async close(timeoutMs = 1000): Promise<void> {
    const tasks = [...this.runs.values()].map((r) => { r.shutdown = true; r.wake.set(); return r.task; }).filter((t): t is Promise<void> => t !== undefined);
    await Promise.race([Promise.allSettled(tasks), new Promise((r) => setTimeout(r, timeoutMs))]);
  }

  // ------------------------------------------------------------------------------------------------ restart (BHMS-PRG-017)

  recoverAfterRestart(): void {
    const j = this.server.journal;
    for (const rec of [...j.records.values()]) {
      if (rec.op.kind === "program" && (rec.state === "accepted" || rec.state === "dispatching" || rec.state === "running")) {
        if (!this.tryResumeRecord(rec)) {
          this.settleAfterRestart(rec);
          this.clearCheckpoint(rec.id);
        }
      }
    }
    for (const rec of [...j.records.values()]) {
      if (rec.op.kind === "program" && rec.state === "unknown") this.settleAfterReconcile(rec.id);
    }
  }

  private tryResumeRecord(rec: OperationRecord): boolean {
    const raw = this.server.store.metaGet?.(`prog:${rec.id}`);
    const context = rec.data.programContext;
    if (!raw || !context || rec.op.leaseId || rec.op.cancel.state !== "none") return false;
    let ckpt: Obj, principal: Principal, plan: Plan;
    try {
      const { checksum, ...body } = JSON.parse(raw);
      ckpt = body;
      if (!ckpt.program?.resumable || ckpt.operationId !== rec.id || checksum !== this.checkpointChecksum(rec, body) ||
          ckpt.done !== rec.op.progress?.stepsCompleted || digest(ckpt.program) !== rec.op.programDigest) return false;
      const { scopes, bounds, gateway, budgets } = context.authority;
      principal = new Principal(rec.principal, scopes, bounds, gateway, budgets);
      plan = this.validate(principal, ckpt.program);
      if (!principal.canRunProgram(plan.digest) || plan.leaseResources.length ||
          plan.info.devices.some((id: string) => this.server.devices.get(id)?.digest !== context.equipment[id]) ||
          !Number.isSafeInteger(ckpt.nextIndex) || ckpt.nextIndex < 0 || ckpt.nextIndex > plan.steps.length) return false;
    } catch {
      // Unavailable devices and stale or damaged checkpoints cannot prevent other stations from starting.
      return false;
    }
    const kids = this.server.journal.children(rec.id);
    if (!Array.isArray(ckpt.children) || digest(kids.map(c => c.id).sort()) !== digest(ckpt.children) ||
        kids.some(c => c.state !== "completed" || c.principal !== rec.principal)) return false;
    const end = Date.parse(rec.op.createdAt) + rec.data.maxDurationMs;
    const bound = Math.min(end, rec.data.deadlineMs ?? end) - Date.now();
    if (!Number.isFinite(bound) || bound <= 0 || bound > rec.data.maxDurationMs) return false;
    const run: Run = {
      rec,
      plan,
      principal,
      leaseId: rec.op.leaseId,
      variables: ckpt.variables ?? { ...rec.data.admitted },
      samples: new SampleClock(),
      deadlineMono: mono() + bound,
      wake: new Wake(),
      halted: false,
      shutdown: false,
      done: ckpt.done ?? 0,
    };
    this.runs.set(rec.id, run);
    run.task = this.execute(run, ckpt.nextIndex ?? 0);
    return true;
  }

  private stepSummary(rec: OperationRecord): { last?: number; children: OperationRecord[] } {
    const children = this.server.journal.children(rec.id);
    if (rec.data.lastCompletedStep !== undefined) return { last: rec.data.lastCompletedStep ?? undefined, children };
    // Older journals tracked starts only.
    const steps = rec.data.history.filter((h) => h.kind === "step");
    const byId = new Map(children.map((c) => [c.id, c]));
    let last: number | undefined;
    steps.forEach((entry, i) => {
      const child = entry.childOperationId ? byId.get(entry.childOperationId) : undefined;
      if (i + 1 < steps.length || child?.state === "completed") last = entry.stepIndex;
    });
    return { last, children };
  }

  private settleAfterRestart(rec: OperationRecord): void {
    const j = this.server.journal;
    const kids = j.children(rec.id);
    if (rec.state === "accepted") {
      if (kids.length === 0) {
        j.transition(rec, "rejected", { error: new BhmsError("INTERNAL", "the server restarted before the program's first step", { mayHaveActed: false, hint: "no step ran; run the program again" }).toOperationError() });
        return;
      }
      j.transition(rec, "dispatching"); // a child exists although the program never recorded dispatching
    }
    const { last, children } = this.stepSummary(rec);
    if (children.some((c) => c.state === "unknown")) {
      j.transition(rec, "unknown", { error: unknownError("the server restarted during the program while a step's outcome is unknown") });
      return;
    }
    this.failInternal(rec, last, children, "state", undefined);
  }

  private failInternal(rec: OperationRecord, last: number | undefined, children: OperationRecord[], kind: "state" | "reconciliation", detail: string | undefined): void {
    const acted = !!rec.data.transactionRead || this.acted(children);
    const where = last !== undefined ? `the last completed step is stepIndex ${last}` : "no step completed";
    const error = new BhmsError("INTERNAL", "server restarted during the program", {
      mayHaveActed: acted,
      hint: `${where}; inspect the child operations (operations/list parentOperationId) before running a compensating program; this program could not resume`,
    }).toOperationError();
    const o = programOutcome(children);
    this.server.journal.transition(rec, "failed", { error, kind, detail, effect: o.effect, evidence: o.evidence, proof: acted ? undefined : "no effectful step was dispatched" });
  }

  /** When the `unknown` children of an `unknown` program are all reconciled, settle the program the same way (BHMS-PRG-017). */
  settleAfterReconcile(parentId: string): void {
    const parent = this.server.journal.get(parentId);
    if (!parent || parent.state !== "unknown" || parent.op.kind !== "program") return;
    const { last, children } = this.stepSummary(parent);
    if (children.some((c) => c.state === "unknown")) return;
    this.failInternal(parent, last, children, "reconciliation", "all unknown children were reconciled; the program is settled from its step history");
  }
}

export type { TransitionOptions };
