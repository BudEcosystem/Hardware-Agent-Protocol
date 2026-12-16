/**
 * UCUM unit registry (95+ units) + compound product/quotient dimensional conversion parity with Python `units.py`.
 */
import { BhmsError } from "./errors.js";
import { BUDGET_UNITS, EXACT_RATIOS } from "./generated/budgetUnits.js";

export interface Unit {
  readonly dimension: string;
  readonly factor: number;
  readonly offset: number;
}

export const UNITS: Record<string, Unit> = Object.fromEntries(
  Object.entries(BUDGET_UNITS).map(([k, [dimension, factor, offset]]) => [k, { dimension, factor, offset }]),
);

// 9-tuple dimension vector: [L, M, T, I, Theta, N, J, angle, rev]
type DimVec = [number, number, number, number, number, number, number, number, number];
const ZERO_DIM: DimVec = [0, 0, 0, 0, 0, 0, 0, 0, 0];

const SI_PREFIXES: Record<string, [number, Ratio]> = {
  G: [1e9, [1_000_000_000n, 1n]],
  M: [1e6, [1_000_000n, 1n]],
  k: [1e3, [1_000n, 1n]],
  h: [100, [100n, 1n]],
  d: [0.1, [1n, 10n]],
  c: [0.01, [1n, 100n]],
  m: [1e-3, [1n, 1_000n]],
  u: [1e-6, [1n, 1_000_000n]],
  n: [1e-9, [1n, 1_000_000_000n]],
  p: [1e-12, [1n, 1_000_000_000_000n]],
  f: [1e-15, [1n, 1_000_000_000_000_000n]],
};

const DEG = Math.PI / 180;
const DEG_RATIO: Ratio = [176855943800711n, 10133099161583616n];
const GRAVITY = 9.80665;
const GRAVITY_RATIO: Ratio = [196133n, 20000n];
const TORR = 101325 / 760;
const TORR_RATIO: Ratio = [20265n, 152n];
const PSI = 6894.757293168361;
const PSI_RATIO: Ratio = [8896443230521n, 1290320000n];

const ATOMS: Record<string, [DimVec, number, boolean, Ratio]> = {
  "1": [ZERO_DIM, 1, false, [1n, 1n]],
  "%": [ZERO_DIM, 0.01, false, [1n, 100n]],
  "[ppm]": [ZERO_DIM, 1e-6, false, [1n, 1_000_000n]],
  "[ppb]": [ZERO_DIM, 1e-9, false, [1n, 1_000_000_000n]],
  "m": [[1, 0, 0, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "[in_i]": [[1, 0, 0, 0, 0, 0, 0, 0, 0], 0.0254, false, [127n, 5000n]],
  "[ft_i]": [[1, 0, 0, 0, 0, 0, 0, 0, 0], 0.3048, false, [381n, 1250n]],
  "L": [[3, 0, 0, 0, 0, 0, 0, 0, 0], 0.001, true, [1n, 1000n]],
  "g": [[0, 1, 0, 0, 0, 0, 0, 0, 0], 0.001, true, [1n, 1000n]],
  "t": [[0, 1, 0, 0, 0, 0, 0, 0, 0], 1000, false, [1000n, 1n]],
  "s": [[0, 0, 1, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "min": [[0, 0, 1, 0, 0, 0, 0, 0, 0], 60, false, [60n, 1n]],
  "h": [[0, 0, 1, 0, 0, 0, 0, 0, 0], 3600, false, [3600n, 1n]],
  "d": [[0, 0, 1, 0, 0, 0, 0, 0, 0], 86400, false, [86400n, 1n]],
  "A": [[0, 0, 0, 1, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "K": [[0, 0, 0, 0, 1, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "mol": [[0, 0, 0, 0, 0, 1, 0, 0, 0], 1, true, [1n, 1n]],
  "cd": [[0, 0, 0, 0, 0, 0, 1, 0, 0], 1, true, [1n, 1n]],
  "rad": [[0, 0, 0, 0, 0, 0, 0, 1, 0], 1, true, [1n, 1n]],
  "deg": [[0, 0, 0, 0, 0, 0, 0, 1, 0], DEG, false, DEG_RATIO],
  "{rev}": [[0, 0, 0, 0, 0, 0, 0, 0, 1], 1, false, [1n, 1n]],
  "N": [[1, 1, -2, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "J": [[2, 1, -2, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "W": [[2, 1, -3, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "Pa": [[-1, 1, -2, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "bar": [[-1, 1, -2, 0, 0, 0, 0, 0, 0], 100000, true, [100000n, 1n]],
  "Torr": [[-1, 1, -2, 0, 0, 0, 0, 0, 0], TORR, true, TORR_RATIO],
  "mm[Hg]": [[-1, 1, -2, 0, 0, 0, 0, 0, 0], TORR, false, TORR_RATIO],
  "[psi]": [[-1, 1, -2, 0, 0, 0, 0, 0, 0], PSI, false, PSI_RATIO],
  "Hz": [[0, 0, -1, 0, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "V": [[2, 1, -3, -1, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "C": [[0, 0, 1, 1, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "Ohm": [[2, 1, -3, -2, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "S": [[-2, -1, 3, 2, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "F": [[-2, -1, 4, 2, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "H": [[2, 1, -2, -2, 0, 0, 0, 0, 0], 1, true, [1n, 1n]],
  "lm": [[0, 0, 0, 0, 0, 0, 1, 0, 0], 1, true, [1n, 1n]],
  "lx": [[-2, 0, 0, 0, 0, 0, 1, 0, 0], 1, true, [1n, 1n]],
  "[g]": [[1, 0, -2, 0, 0, 0, 0, 0, 0], GRAVITY, false, GRAVITY_RATIO],
};

const DIM_NAMES: Record<string, string> = {
  [ZERO_DIM.join(",")]: "dimensionless",
  "1,0,0,0,0,0,0,0,0": "length",
  "2,0,0,0,0,0,0,0,0": "area",
  "3,0,0,0,0,0,0,0,0": "volume",
  "0,1,0,0,0,0,0,0,0": "mass",
  "0,0,1,0,0,0,0,0,0": "time",
  "0,0,0,1,0,0,0,0,0": "current",
  "0,0,0,0,1,0,0,0,0": "temperature",
  "0,0,0,0,0,1,0,0,0": "amount",
  "0,0,0,0,0,0,1,0,0": "luminous",
  "0,0,0,0,0,0,0,1,0": "angle",
  "1,0,-1,0,0,0,0,0,0": "velocity",
  "1,0,-2,0,0,0,0,0,0": "acceleration",
  "0,0,-1,0,0,0,0,1,0": "angular velocity",
  "0,0,-1,0,0,0,0,0,1": "rotational speed",
  "3,0,-1,0,0,0,0,0,0": "flow",
  "1,1,-2,0,0,0,0,0,0": "force",
  "2,1,-2,0,0,0,0,0,0": "energy/torque",
  "-1,1,-2,0,0,0,0,0,0": "pressure",
  "0,0,-1,0,0,0,0,0,0": "frequency",
  "2,1,-3,0,0,0,0,0,0": "power",
  "0,1,-3,0,0,0,0,0,0": "irradiance",
  "2,1,-3,-1,0,0,0,0,0": "voltage",
  "2,1,-4,-1,0,0,0,0,0": "voltage slew",
  "2,1,-3,-2,0,0,0,0,0": "resistance",
  "-2,-1,3,2,0,0,0,0,0": "conductance",
  "-2,-1,4,2,0,0,0,0,0": "capacitance",
  "2,1,-2,-2,0,0,0,0,0": "inductance",
  "-2,0,0,0,0,0,1,0,0": "illuminance",
  "-3,0,0,0,0,1,0,0,0": "substance concentration",
  "0,0,1,1,0,0,0,0,0": "charge",
};

const COMPOUND_RATIOS = new WeakMap<Unit, Ratio>();

function gcd(a: bigint, b: bigint): bigint {
  a = a < 0n ? -a : a;
  b = b < 0n ? -b : b;
  while (b !== 0n) { const t = a % b; a = b; b = t; }
  return a || 1n;
}

function normRatio(n: bigint, d: bigint): Ratio {
  if (d < 0n) { n = -n; d = -d; }
  const g = gcd(n, d);
  return [n / g, d / g];
}

function mulRatio([a, b]: Ratio, [c, d]: Ratio): Ratio {
  return normRatio(a * c, b * d);
}

function powRatio([a, b]: Ratio, exp: number): Ratio {
  if (exp === 0) return [1n, 1n];
  if (exp < 0) return normRatio(b ** BigInt(-exp), a ** BigInt(-exp));
  return normRatio(a ** BigInt(exp), b ** BigInt(exp));
}

function addDim(a: DimVec, b: DimVec, scale: number): DimVec {
  return [
    a[0] + b[0] * scale, a[1] + b[1] * scale, a[2] + b[2] * scale,
    a[3] + b[3] * scale, a[4] + b[4] * scale, a[5] + b[5] * scale,
    a[6] + b[6] * scale, a[7] + b[7] * scale, a[8] + b[8] * scale,
  ];
}

function parseAtom(token: string): [DimVec, number, Ratio] | undefined {
  const direct = Object.hasOwn(ATOMS, token) ? ATOMS[token] : undefined;
  if (direct) return [direct[0], direct[1], direct[3]];
  if (token.length >= 2 && Object.hasOwn(SI_PREFIXES, token[0])) {
    const rest = token.slice(1);
    const base = Object.hasOwn(ATOMS, rest) ? ATOMS[rest] : undefined;
    if (base && base[2]) {
      const [pNum, pRat] = SI_PREFIXES[token[0]];
      return [base[0], base[1] * pNum, mulRatio(base[3], pRat)];
    }
  }
  return undefined;
}

export function parseCompound(expr: string): Unit | undefined {
  if (!expr || expr.includes(" ") || expr.includes("^")) return undefined;
  const parts = expr.split("/");
  if (parts.length > 2 || !parts[0] || (parts.length === 2 && !parts[1])) return undefined;
  let dim: DimVec = [...ZERO_DIM];
  let exact: Ratio = [1n, 1n];
  for (const [sign, section] of [[1, parts[0]], [-1, parts[1] ?? ""]] as const) {
    if (!section) continue;
    for (const raw of section.split(".")) {
      if (!raw) return undefined;
      let atom = parseAtom(raw);
      let exp = 1;
      if (!atom) {
        const m = /^([A-Za-z\{\}\[\]_]+?)([2-9]|1[0-9]?)$/.exec(raw);
        if (!m) return undefined;
        atom = parseAtom(m[1]);
        if (!atom) return undefined;
        exp = Number(m[2]);
      }
      dim = addDim(dim, atom[0], sign * exp);
      exact = mulRatio(exact, powRatio(atom[2], sign * exp));
    }
  }
  const dimKey = dim.join(",");
  let name = Object.hasOwn(DIM_NAMES, dimKey) ? DIM_NAMES[dimKey] : `compound(${dimKey})`;
  // Align compound dimensions whose registry base is non-SI:
  // - flow: registry base is L/min (1 m3/s = 60_000 L/min)
  // - volume: registry base is L (1 m3 = 1_000 L)
  // - substance concentration: registry base is mol/L (1 mol/m3 = 0.001 mol/L)
  if (name === "flow") {
    exact = mulRatio(exact, [60000n, 1n]);
  } else if (name === "volume") {
    exact = mulRatio(exact, [1000n, 1n]);
  } else if (name === "substance concentration") {
    exact = mulRatio(exact, [1n, 1000n]);
  } else if (name === "energy/torque") {
    // Disambiguate force*length torque compounds (e.g. N.m, kN.m, mN.m) from energy (J)
    const tokens = parts[0].split(".").map((t) => t.replace(/[0-9]+$/, ""));
    name = !parts[1] && tokens.some((t) => t.endsWith("N")) ? "torque" : "energy";
  }
  let approxFactor: number;
  try {
    approxFactor = rounded(exact[0], exact[1]);
  } catch {
    approxFactor = Number(exact[0]) / Number(exact[1]);
  }
  const unit: Unit = { dimension: name, factor: approxFactor, offset: 0 };
  COMPOUND_RATIOS.set(unit, exact);
  return unit;
}

export function lookupUnit(unit: string): Unit {
  const found = (Object.hasOwn(UNITS, unit) ? UNITS[unit] : undefined) ?? parseCompound(unit);
  if (!found) {
    throw new BhmsError("INVALID_ARGUMENT", `unknown unit ${JSON.stringify(unit)}`, {
      field: "unit",
      hint: "use a valid UCUM code",
    });
  }
  return found;
}

export function compatible(a: string, b: string): boolean {
  return lookupUnit(a).dimension === lookupUnit(b).dimension;
}

type Ratio = readonly [bigint, bigint];

function ratio(text: string): Ratio {
  if (text.includes("/")) {
    const [a, b] = text.split("/");
    return [BigInt(a), BigInt(b)];
  }
  const [digits, power] = text.split("e");
  const [whole, decimal = ""] = digits.split(".");
  const n = BigInt(whole + decimal);
  const scale = decimal.length - Number(power ?? 0);
  return scale > 0 ? [n, 10n ** BigInt(scale)] : [n * 10n ** BigInt(-scale), 1n];
}

function exactUnit(name: string, unit: Unit): [Ratio, Ratio] {
  const compound = COMPOUND_RATIOS.get(unit);
  if (compound) return [compound, [0n, 1n]];
  const pair = Object.hasOwn(EXACT_RATIOS, name) ? EXACT_RATIOS[name] : undefined;
  return [ratio(pair?.[0] ?? String(unit.factor)), ratio(pair?.[1] ?? String(unit.offset))];
}

// Round the exact rational once to binary64. New acquisitions close to a bound must
// give the same result in both SDKs, including subnormals and half-way cases.
function rounded(n: bigint, d: bigint): number {
  if (n === 0n) return 0;
  if (n < 0n) return -rounded(-n, d);
  let exponent = n.toString(2).length - d.toString(2).length;
  if ((n << BigInt(-exponent)) < d) exponent--;
  const shift = Math.min(1074, 52 - exponent);
  if (shift > 0) n <<= BigInt(shift);
  else d <<= BigInt(-shift);
  let bits = n / d;
  const twice = (n % d) * 2n;
  if (twice > d || (twice === d && (bits & 1n) !== 0n)) bits++;
  if (bits === 0n) throw new BhmsError("OUT_OF_RANGE", "nonzero value rounds to zero", { field: "value", hint: "use a smaller unit" });
  return Number(bits) * 2 ** -shift;
}

export function convert(value: number, fromUnit: string, toUnit: string): number {
  const src = lookupUnit(fromUnit);
  const dst = lookupUnit(toUnit);
  if (src.dimension !== dst.dimension) {
    throw new BhmsError("UNIT_MISMATCH", `cannot convert ${src.dimension} (${fromUnit}) to ${dst.dimension} (${toUnit})`, {
      field: "unit",
      hint: `expected a ${dst.dimension} unit`,
    });
  }
  if (!Number.isFinite(value)) throw new BhmsError("INVALID_ARGUMENT", "expected a finite number", { field: "value" });
  if (fromUnit === toUnit) return value;
  const [v, w] = ratio(String(value));
  const [[a, b], [c, d]] = exactUnit(fromUnit, src);
  const [[e, f], [g, h]] = exactUnit(toUnit, dst);
  // (value * src.factor + src.offset - dst.offset) / dst.factor
  const result = rounded((v * a * d * h + w * b * (c * h - g * d)) * f, w * b * d * h * e);
  if (!Number.isFinite(result)) throw new BhmsError("OUT_OF_RANGE", "converted value exceeds the finite range", { field: "value" });
  return result;
}
