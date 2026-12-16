"""The packaged requirement index equals spec/bhms/14-conformance.md, and the vectors are well-formed."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from bhms.conformance import requirements
from bhms.conformance.checks._util import vectors

SPEC = Path(__file__).resolve().parents[3] / "spec" / "bhms"


def test_packaged_index_equals_the_specification():
    chapter = (SPEC / "14-conformance.md").read_text()
    rows = requirements.parse_index(chapter)
    assert [dict(r) for r in requirements.load()] == rows
    assert len(rows) == 296
    counts = Counter(r["method"] for r in rows)
    breakdown = ", ".join(f"{method} {counts[method]}" for method in sorted(counts))
    assert f"The index contains {len(rows)} requirements — {breakdown}." in chapter
    added = {r["id"] for r in rows if r["since"] == "2026-11-15"}  # section 14.6: what v0.2 added
    assert len(added) == 23 and {"BHMS-AUTH-030", "BHMS-PRG-023", "BHMS-OPS-072", "BHMS-LIF-026"} <= added
    assert {r["since"] for r in rows} == {"2026-11-13", "2026-11-15", "2026-12-15", "2027-01-15"}


def test_index_rows_are_well_formed():
    for row in requirements.load():
        assert row["level"] in {"MUST", "SHOULD", "MAY"}
        assert row["method"] in {"schema", "wire", "fault", "transport", "compact", "agent", "inspection"}
        assert row["id"].startswith("BHMS-") and row["summary"] and row["test"]


def test_vector_files_load_and_reference_known_requirements():
    known = {row["id"] for row in requirements.load()}
    malformed = vectors("malformed")["vectors"]
    assert len(malformed) >= 15
    for vec in malformed:
        assert set(vec["ids"]) <= known, vec["name"]
        assert vec["expect"]["rpcCodes"]
    arguments = vectors("arguments")
    assert len(arguments["refused"]) >= 20 and arguments["accepted"]
    programs = vectors("programs")
    assert len(programs["invalid"]) >= 15
    for case in programs["invalid"]:
        assert set(case["ids"]) <= known, case["name"]
    canonical = vectors("canonical")["vectors"]
    for vec in canonical:
        assert json.dumps(vec["value"]) is not None and vec["digest"].startswith("sha256:")
