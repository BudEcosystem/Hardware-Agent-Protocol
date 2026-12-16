"""Generate a compliance record for a custom single-body straight-link STEP."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))


def geometry_id(step):
    # OCC timestamps are in the header. Preserve every byte of the STEP data section.
    _, sep, data = step.read_bytes().partition(b"DATA;")
    if not sep:
        raise ValueError(f"STEP data section missing in {step}")
    return sha256(data).hexdigest()


def main():
    from stiffness import solve

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", type=Path)
    p.add_argument("face_spacing_mm", type=float)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    rows = [
        solve("link", h, args.step, link_length_mm=args.face_spacing_mm)
        for h in (4.0, 3.0, 2.4)
    ]
    args.output.write_text(
        json.dumps(
            {
                "geometry_id": geometry_id(args.step),
                "part": "link",
                "face_spacing_mm": args.face_spacing_mm,
                "meshes": rows,
            },
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
