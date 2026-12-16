import argparse, json
from contextlib import closing
from pathlib import Path
from .hardware import commissioned_camera, record, qualify
from .reader import Reader, canonical, sha
from .endpoint import build_server


def main():
    parser = argparse.ArgumentParser(
        description="Read-only, separately enrolled mechanical stage camera"
    )
    commands = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("record", "qualify", "serve"):
        args = commands.add_parser(cmd)
        args.add_argument("profile", type=Path)
        if cmd != "qualify":
            args.add_argument("--helper", type=Path, required=True)
        if cmd == "record":
            args.add_argument("--xy", type=float, nargs=2, required=True)
            args.add_argument("--direction", choices=[-1, 1], required=True, type=int)
            args.add_argument("--gauge-id", required=True)
            args.add_argument("--out", type=Path, required=True)
        else:
            args.add_argument("--records", type=Path, required=True)
            if cmd == "qualify":
                args.add_argument("--out", type=Path, required=True)
            else:
                args.add_argument("--receipt-sha256", required=True)
                args.add_argument("--transport", required=True)
                args.add_argument("--state-dir", type=Path, required=True)
                args.add_argument("--device-id", default="stage-datum")
    a = parser.parse_args()
    p = json.loads(a.profile.read_text())
    if a.cmd == "record":
        record(p, a.helper, a.out, a.xy, a.direction, a.gauge_id)
        return
    if a.cmd == "qualify":
        result = qualify(p, a.records)
        with a.out.open("xb") as f:
            f.write(canonical(result))
        print(sha(canonical(result)))
        return
    with closing(
        commissioned_camera(p, a.helper, a.records, a.receipt_sha256)
    ) as source:
        build_server(Reader(source, a.state_dir), a.state_dir, a.device_id).run(
            a.transport
        )


if __name__ == "__main__":
    main()
