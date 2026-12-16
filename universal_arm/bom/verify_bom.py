#!/usr/bin/env python3
"""
TendoBrick v1.3.1 Supply-Chain BOM Cross-Verification Audit
===========================================================
Verifies 100% line-by-line agreement across all three sources of truth:
  1. universal_arm/bom/bom_inr.csv
  2. universal_arm/spec/architecture.json
  3. universal_arm/proofs/UniversalArmTheorems.lean

Exit code 0 iff ALL checks pass with zero drift.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "bom" / "bom_inr.csv"
JSON_PATH = ROOT / "spec" / "architecture.json"
LEAN_PATH = ROOT / "proofs" / "UniversalArmTheorems.lean"

EXPECTED_ROW_COUNT = 42
EXPECTED_TOTAL_INR = 9943
HARD_CEILING_INR = 10000
EXPECTED_BLANK_PLATE_INR = 55


def parse_csv(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        expected_cols = [
            "line",
            "primitive",
            "category",
            "description",
            "sku",
            "vendor",
            "qty",
            "unit_inr",
            "subtotal_inr",
        ]
        if reader.fieldnames != expected_cols:
            raise ValueError(
                f"CSV columns mismatch: got {reader.fieldnames}, expected {expected_cols}"
            )
        for row in reader:
            rows.append(
                {
                    "line": int(row["line"]),
                    "primitive": row["primitive"],
                    "category": row["category"],
                    "description": row["description"],
                    "sku": row["sku"],
                    "vendor": row["vendor"],
                    "qty": int(row["qty"]),
                    "unit_inr": int(row["unit_inr"]),
                    "subtotal_inr": int(row["subtotal_inr"]),
                }
            )
    return rows


def parse_lean_bom(path: Path) -> tuple[list[dict[str, Any]], list[tuple[str, int]]]:
    text = path.read_text(encoding="utf-8")

    # Extract canonicalBomItems block
    m_bom = re.search(
        r"def canonicalBomItems\s*:\s*List BomItem\s*:=\s*\[(.*?)\n\s*\]",
        text,
        re.DOTALL,
    )
    if not m_bom:
        raise ValueError("Could not locate canonicalBomItems in Lean file")
    bom_block = m_bom.group(1)

    item_re = re.compile(
        r"⟨\s*(\d+)\s*,\s*\"([^\"]+)\"\s*,\s*\"([^\"]+)\"\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*⟩"
    )
    lean_items: list[dict[str, Any]] = []
    for m in item_re.finditer(bom_block):
        lean_items.append(
            {
                "line": int(m.group(1)),
                "category": m.group(2),
                "sku": m.group(3),
                "qty": int(m.group(4)),
                "unit_inr": int(m.group(5)),
                "subtotal_inr": int(m.group(6)),
            }
        )

    # Extract blankKdockAdapterLines block
    m_ad = re.search(
        r"def blankKdockAdapterLines\s*:\s*List AdapterCostLine\s*:=\s*\[(.*?)\n\s*\]",
        text,
        re.DOTALL,
    )
    if not m_ad:
        raise ValueError("Could not locate blankKdockAdapterLines in Lean file")
    ad_re = re.compile(r"⟨\s*\"([^\"]+)\"\s*,\s*(\d+)\s*⟩")
    lean_adapter = [(m.group(1), int(m.group(2))) for m in ad_re.finditer(m_ad.group(1))]

    return lean_items, lean_adapter


def main() -> int:
    errors: list[str] = []

    csv_rows = parse_csv(CSV_PATH)
    spec = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    json_bom = spec["bom_inr"]
    json_items = json_bom["items"]
    lean_items, lean_adapter = parse_lean_bom(LEAN_PATH)

    # 1. Exact row counts
    for name, count in [
        ("bom_inr.csv", len(csv_rows)),
        ("architecture.json bom_inr.items", len(json_items)),
        ("architecture.json headline_metrics.bom_item_count", spec["standard"]["headline_metrics"]["bom_item_count"]),
        ("UniversalArmTheorems.lean canonicalBomItems", len(lean_items)),
    ]:
        if count != EXPECTED_ROW_COUNT:
            errors.append(f"Row count mismatch in {name}: got {count}, expected {EXPECTED_ROW_COUNT}")

    # 2. Line-by-line agreement across CSV, JSON, and Lean
    n = min(len(csv_rows), len(json_items), len(lean_items))
    for i in range(n):
        c = csv_rows[i]
        j = json_items[i]
        l = lean_items[i]
        expected_line = i + 1

        if c["line"] != expected_line or j["line"] != expected_line or l["line"] != expected_line:
            errors.append(f"Row {i}: line numbers non-sequential: csv={c['line']} json={j['line']} lean={l['line']}")

        # Exact arithmetic on each row
        if c["qty"] * c["unit_inr"] != c["subtotal_inr"]:
            errors.append(
                f"CSV Line {c['line']} ({c['sku']}): qty*unit ({c['qty']}*{c['unit_inr']}) != subtotal ({c['subtotal_inr']})"
            )

        # CSV vs JSON verbatim check (all 9 columns)
        for field in ("line", "primitive", "category", "description", "sku", "vendor", "qty", "unit_inr", "subtotal_inr"):
            if c[field] != j[field]:
                errors.append(
                    f"Line {expected_line} field '{field}' CSV vs JSON mismatch: csv={c[field]!r} != json={j[field]!r}"
                )

        # CSV vs Lean check (all 6 Lean fields)
        for field in ("line", "category", "sku", "qty", "unit_inr", "subtotal_inr"):
            if c[field] != l[field]:
                errors.append(
                    f"Line {expected_line} field '{field}' CSV vs Lean mismatch: csv={c[field]!r} != lean={l[field]!r}"
                )

    # 3. Totals & ceiling checks
    csv_sum_sub = sum(r["subtotal_inr"] for r in csv_rows)
    csv_sum_calc = sum(r["qty"] * r["unit_inr"] for r in csv_rows)
    json_sum = sum(r["subtotal_inr"] for r in json_items)
    lean_sum = sum(r["subtotal_inr"] for r in lean_items)

    for label, val in [
        ("CSV subtotal sum", csv_sum_sub),
        ("CSV qty*unit sum", csv_sum_calc),
        ("JSON items sum", json_sum),
        ("JSON bom_inr.total_inr", json_bom["total_inr"]),
        ("JSON headline_metrics.total_bom_inr", spec["standard"]["headline_metrics"]["total_bom_inr"]),
        ("Lean canonicalBomItems sum", lean_sum),
    ]:
        if val != EXPECTED_TOTAL_INR:
            errors.append(f"Total mismatch for {label}: got ₹{val}, expected ₹{EXPECTED_TOTAL_INR}")

    if csv_sum_calc > HARD_CEILING_INR:
        errors.append(f"BOM total ₹{csv_sum_calc} exceeds hard ceiling ₹{HARD_CEILING_INR}")

    if HARD_CEILING_INR - csv_sum_calc != json_bom["buffer_below_hard_ceiling_inr"]:
        errors.append("Buffer below ₹10,000 ceiling mismatch")

    # 4. Blank K-DOCK adapter plate cross-verification (₹55)
    t5_cost = spec["adapters"]["T5_UNIVERSAL_BLANK_MOUNT"]["blank_plate_cost_inr"]
    json_ad_items = list(t5_cost["itemized_maker_inr"].items())
    json_ad_sum = sum(v for _, v in json_ad_items)
    lean_ad_sum = sum(v for _, v in lean_adapter)
    headline_plate = spec["standard"]["headline_metrics"]["kdock_blank_plate_cost_inr"]

    if json_ad_items != lean_adapter:
        errors.append(f"Blank K-DOCK itemized lines mismatch: json={json_ad_items} != lean={lean_adapter}")
    for label, val in [
        ("JSON blank_plate_cost_inr.maker_100pc_batch", t5_cost["maker_100pc_batch"]),
        ("JSON itemized_maker_inr sum", json_ad_sum),
        ("JSON headline kdock_blank_plate_cost_inr", headline_plate),
        ("Lean blankKdockAdapterLines sum", lean_ad_sum),
    ]:
        if val != EXPECTED_BLANK_PLATE_INR:
            errors.append(f"Blank K-DOCK plate mismatch for {label}: got ₹{val}, expected ₹{EXPECTED_BLANK_PLATE_INR}")

    # 5. Anti-regression SKU & category checks (mirrors Theorem 8)
    sku_qty: dict[str, int] = {}
    cats: set[str] = set()
    for r in csv_rows:
        sku_qty[r["sku"]] = sku_qty.get(r["sku"], 0) + r["qty"]
        cats.add(r["category"])

    expected_skus = {
        "JGY-370-12V-23RPM": 2,
        "JGY-370-12V-40RPM": 2,
        "MTR-QC6224": 1,
        "N20-12V-60RPM": 1,
        "N20-12V-600RPM": 1,
        "QC-BRASS-HEX-6X18": 4,
        "ESP32-38PIN": 1,
        "TB6612FNG-MOD": 4,
        "SN74HC595N-3X-KIT": 1,
        "CJMCU-9548": 1,
        "AS5600-MOD": 6,
        "CJMCU-219": 3,
        "74HC4053-MUX": 1,
        "SHIM-SS-M8X19X0P5": 1,
        "6002ZZ": 2,
        "6802ZZ": 2,
        "608ZZ": 4,
        "688ZZ": 10,
        "625ZZ": 15,
    }
    for sku, qty in expected_skus.items():
        if sku_qty.get(sku, 0) != qty:
            errors.append(f"Key SKU {sku} quantity mismatch: got {sku_qty.get(sku, 0)}, expected {qty}")

    for banned in ("INA219-LM358-KIT", "CD4053B-DIP16"):
        if sku_qty.get(banned, 0) != 0:
            errors.append(f"Disqualified SKU {banned} found in BOM!")

    if len(cats) != 22:
        errors.append(f"Category count mismatch: got {len(cats)}, expected 22")

    # Summary output
    print("=== TendoBrick v1.3.1 BOM Cross-Verification ===")
    print(f"  CSV  : {CSV_PATH} ({len(csv_rows)} lines, sum = ₹{csv_sum_calc:,} INR)")
    print(f"  JSON : {JSON_PATH} ({len(json_items)} lines, total = ₹{json_bom['total_inr']:,} INR)")
    print(f"  Lean : {LEAN_PATH} ({len(lean_items)} lines, sum = ₹{lean_sum:,} INR)")
    print(f"  Hard Ceiling : ₹{HARD_CEILING_INR:,} INR (buffer = ₹{HARD_CEILING_INR - csv_sum_calc} INR)")
    print(f"  Blank K-DOCK : ₹{lean_ad_sum} INR (JSON & Lean exact 5-part match)")
    print(f"  Categories   : {len(cats)}/22 present; ZERO LM358; ZERO CD4053B")

    if errors:
        print(f"\nFAIL ({len(errors)} error(s)):")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("\nPASS: 100% verbatim line-by-line agreement across bom_inr.csv, architecture.json, and UniversalArmTheorems.lean!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
