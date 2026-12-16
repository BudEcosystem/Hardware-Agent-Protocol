"""Diff every source geometry instance and transform, retaining multiplicity."""

from collections import Counter
from pathlib import Path
import hashlib, json, sys
import numpy as np

P = Path(__file__).resolve().parent


def run(source, saved):
    donor = json.loads(Path(source).read_text())
    actual = json.loads(Path(saved).read_text())

    def fields(n, r, h, m):
        return n, r, h, np.asarray(m).astype("<f8").round(6).tobytes()

    a = Counter(fields(*member) for member in donor["rows"])
    b = Counter(fields(*member) for member in actual["rows"])
    missing = a - b
    acceptable = {
        "Cartridge | Seat with four-way lead comb",
        "Housing • undercut service bezel",
        "Selected winding / variable shaft",
        "Housing • warm pearl jacket",
        "Stationary stay | two-hole jacket",
    }
    assert (
        set(n for n, r, h, m in missing) == acceptable and sum(missing.values()) == 36
    )
    unchanged = (a & b).total()
    assert unchanged == len(donor["rows"]) - 36
    # The only replacements have the same part name, parent and pose.
    paired = []
    for n, r, h, m in missing:
        vm = [k for k in b if k[0] == n and k[1] == r and k[3] == m]
        assert len(vm) == 1, (n, r, vm)
        paired.append((r, n, h, vm[0][2]))
    d = hashlib.sha256(
        (P / "review/Complete-workstation.blend").read_bytes()
    ).hexdigest()
    assert d == actual["native_sha256"]
    out = {
        "native_sha256": d,
        "donor_sha256": donor["native_sha256"],
        "original_geometry_instances": a.total(),
        "unchanged_mesh_and_transform_instances": unchanged,
        "original_replaced_instances": sorted(paired),
        "quantization_note": "Original/evaluated local mesh table hashing matches the released service-fit tool; complete homogeneous transform compared after rounding to six decimals.",
    }
    (P / "review/preservation.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run(*sys.argv[1:])
