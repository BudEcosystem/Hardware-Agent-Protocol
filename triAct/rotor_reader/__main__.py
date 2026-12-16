"""Read a fitted rotor head or serve its read-only observations."""

import argparse
import json
from pathlib import Path
import secrets
from .reader import Calibration, RotorReader
from .transport import LineBridge


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["observe", "serve"])
    p.add_argument("--tty", required=True)
    p.add_argument("--profile", type=Path, required=True)
    p.add_argument("--gauge-record", type=Path, required=True)
    p.add_argument("--challenge")
    p.add_argument("--transport", default="stdio")
    p.add_argument("--state-dir", type=Path)
    a = p.parse_args()
    c = Calibration(**json.loads(a.profile.read_text()))
    c.check()
    if c.evidence != "physical":
        p.error("Physical USB mode requires a registered physical profile")
    from .registration import verify_registration

    record = a.gauge_record.read_bytes()
    verify_registration(c, record)
    reader = RotorReader(LineBridge(a.tty), c, gauge_record=record)
    try:
        if a.action == "serve":
            from .endpoint import build_server

            if not a.state_dir:
                p.error("Serving observations requires --state-dir")
            build_server(reader, a.state_dir).run(a.transport)
        else:
            print(
                json.dumps(
                    reader.observe(a.challenge or secrets.token_hex(16)), indent=2
                )
            )
    finally:
        reader.close()


if __name__ == "__main__":
    main()
