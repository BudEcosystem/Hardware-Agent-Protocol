"""Materialize the stage 15 fps variant from the audited transport, checking every timing edit."""

from pathlib import Path
import argparse

P = Path(__file__).resolve().parent


def variant(source, changes):
    text = source.read_text()
    for old, new, count in changes:
        if text.count(old) != count:
            raise ValueError(
                f"Review common transport before rebuilding; {old!r} changed."
            )
        text = text.replace(old, new)
    return text


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    old = P.parent / "distal_reader"
    common = old / "uvc_burst.c"
    changes = [
        ("{1, 30}", "{1, 15}", 1),
        ("p.numerator * 30", "p.numerator * 15", 1),
        ("[1,30]", "[1,15]", 1),
        ("33333333LL", "66666667LL", 1),
        ("value > 333", "value > 666", 1),
        ("30 fps frame period", "15 fps frame period", 1),
    ]
    (out / "stage_uvc.c").write_text(variant(common, changes))
    (out / "uvc_io.h").write_bytes((old / "uvc_io.h").read_bytes())
    (out / "stage_double.c").write_text(
        variant(
            old / "tests/uvc_fake.c",
            [("../uvc_io.h", "uvc_io.h", 1), ("33333333", "66666667", 2)],
        )
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    build(ap.parse_args().out)
