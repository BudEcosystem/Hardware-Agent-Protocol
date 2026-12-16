#!/usr/bin/env python3
"""Regenerate the TypeScript budget conversion table from the shared Python UCUM registry."""
import json
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "sdk/python/src"))
from bhms.protocol.units import UNITS  # noqa: E402

registry = {key: [unit.dimension, float(unit.factor), float(unit.offset)] for key, unit in UNITS.items()}
# Most factors round-trip via their shortest decimal. Preserve the remaining exact ratios.
exact = {key: [str(unit.factor), str(unit.offset)] for key, unit in UNITS.items()
         if any(Fraction(repr(float(q))) != q for q in (unit.factor, unit.offset))}
(ROOT / "sdk/typescript/src/generated/budgetUnits.ts").write_text(
    "// Generated from sdk/python/src/bhms/protocol/units.py; shared BHMS UCUM subset.\n"
    "export const BUDGET_UNITS: Record<string, readonly [string, number, number]> = "
    + json.dumps(registry, indent=2) + ";\n"
    "export const EXACT_RATIOS: Record<string, readonly [string, string]> = "
    + json.dumps(exact, indent=2) + ";\n"
)
