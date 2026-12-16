import assert from "node:assert/strict";
import { test } from "node:test";
import { BhmsError } from "../src/errors.js";
import { compatible, convert, lookupUnit } from "../src/units.js";

test("single rounding of decimal readings at hard limits, affine offsets and fractional factors", () => {
  assert.equal(convert(.13, "mW", "uW"), 130);
  assert.equal(convert(32, "[degF]", "Cel"), 0);
  assert.equal(convert(25, "Cel", "[degF]"), 77);
  assert.equal(convert(212, "[degF]", "Cel"), 100);
  assert.equal(convert(760, "Torr", "Pa"), 101325);
  assert.equal(convert(3.6, "km/h", "m/s"), 1);
  assert.equal(convert(5e-321, "mm", "m"), Number.MIN_VALUE);
  assert.equal(convert(0, "mm", "m"), 0);
});

test("no non-finite values or nonzero underflows in registered unit conversions", () => {
  for (const value of [Infinity, NaN, -Infinity]) {
    assert.throws(() => convert(value, "m", "m"), (e: BhmsError) => e.bhmsCode === "INVALID_ARGUMENT");
  }
  for (const value of [Number.MIN_VALUE, -Number.MIN_VALUE]) {
    assert.throws(() => convert(value, "mm", "m"), (e: BhmsError) => e.bhmsCode === "OUT_OF_RANGE");
  }
  assert.throws(() => convert(1e308, "m", "mm"), (e: BhmsError) => e.bhmsCode === "OUT_OF_RANGE");
});

test("compound volume, molar concentration, derived SI dimensions, and torque/energy disambiguation", () => {
  // Volume: cubic length <-> liters (exact parity with Python units.py)
  assert.equal(convert(1, "dm3", "L"), 1);
  assert.equal(convert(1, "L", "dm3"), 1);
  assert.equal(convert(1, "cm3", "mL"), 1);
  assert.equal(convert(1, "mL", "cm3"), 1);
  assert.equal(convert(1, "m3", "L"), 1000);
  assert.equal(convert(1000, "L", "m3"), 1);
  assert.equal(convert(2.5, "dm3", "mL"), 2500);

  // Substance concentration: mol/m3 <-> mol/L
  assert.equal(convert(1, "mol/L", "mol/m3"), 1000);
  assert.equal(convert(1, "mol/m3", "mol/L"), 0.001);
  assert.equal(convert(500, "mmol/L", "mol/m3"), 500);

  // Torque vs Energy disambiguation: N.m and kN.m must never convert to J
  assert.equal(compatible("N.m", "J"), false);
  assert.equal(compatible("kN.m", "J"), false);
  assert.equal(compatible("kN.m", "N.m"), true);
  assert.equal(convert(1, "kN.m", "N.m"), 1000);
  assert.equal(convert(1, "W.s", "J"), 1);
  assert.throws(() => convert(1, "N.m", "J"), (e: BhmsError) => e.bhmsCode === "UNIT_MISMATCH");
  assert.throws(() => convert(1, "kN.m", "J"), (e: BhmsError) => e.bhmsCode === "UNIT_MISMATCH");

  // Derived SI dimensions mapped cleanly in DIM_NAMES
  assert.equal(lookupUnit("V/A").dimension, "resistance");
  assert.equal(convert(2, "V/A", "Ohm"), 2);
  assert.equal(lookupUnit("A/V").dimension, "conductance");
  assert.equal(convert(1, "A/V", "S"), 1);
  assert.equal(lookupUnit("C/V").dimension, "capacitance");
  assert.equal(convert(1, "C/V", "F"), 1);
  assert.equal(lookupUnit("V.s/A").dimension, "inductance");
  assert.equal(convert(1, "V.s/A", "H"), 1);
  assert.equal(lookupUnit("lm/m2").dimension, "illuminance");
  assert.equal(convert(1, "lm/m2", "lx"), 1);
});
