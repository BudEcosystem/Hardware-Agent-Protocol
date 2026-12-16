"""Commission or read one explicitly selected USB focus reader."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from .witness import Calibration, FocusWitness, WitnessError, commission, record


def readfile(p):
    return json.loads(p.read_text())


def write(p, value):
    with p.open("x") as f:
        f.write(json.dumps(value, indent=2) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    raw = sub.add_parser("raw", help="Read diagnostic ADC counts from the specified board")
    rec = sub.add_parser(
        "record", help="Witness one manual clear or blocked pose on the selected mount"
    )
    cal = sub.add_parser(
        "commission", help="Bind two witnessed level records into an expiring profile"
    )
    obs = sub.add_parser("observe", help="Read a fresh direct optical observation")
    serve = sub.add_parser("serve", help="Serve a commissioned sensor using BHMS")
    for p in (raw, rec, obs, serve):
        p.add_argument("--tty", required=True)
        p.add_argument(
            "--uid", required=True, help="16 lowercase hex from the board USB serial/identity"
        )
    for p in (obs, serve):
        p.add_argument("--profile", required=True, type=Path)
    rec.add_argument("--state", choices=("clear", "blocked"), required=True)
    rec.add_argument("--scope", required=True)
    rec.add_argument("--mount", required=True)
    rec.add_argument("--out", type=Path, required=True)
    cal.add_argument("--clear", type=Path, required=True)
    cal.add_argument("--blocked", type=Path, required=True)
    cal.add_argument("--valid-hours", type=float, default=24.0)
    cal.add_argument("--out", type=Path, required=True)
    serve.add_argument("--transport", default="stdio")
    serve.add_argument("--state-dir", required=True, type=Path)
    obs.add_argument("--challenge", help="32 lowercase hex, defaults to fresh secure randomness")
    a = ap.parse_args()
    try:
        if a.command == "commission":
            obj = commission(readfile(a.clear), readfile(a.blocked), a.valid_hours)
            write(a.out, asdict(obj))
            print(obj.revision)
            return
        profile = Calibration(**readfile(a.profile)) if hasattr(a, "profile") else None
        with FocusWitness(a.tty, a.uid, profile) as reader:
            if a.command == "record":
                out = record(reader, a.state, a.scope, a.mount)
                write(a.out, out)
                print(a.out)
                return
            if a.command == "serve":
                from .endpoint import build_server

                reader.sample()  # verify explicit target identity before advertising it.
                build_server(reader, a.state_dir).run(a.transport)
                return
            print(json.dumps(reader.sample(getattr(a, "challenge", None)), indent=2))
    except (ValueError, OSError, WitnessError) as exc:
        ap.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
