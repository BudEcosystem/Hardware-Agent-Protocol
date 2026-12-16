"""Enroll an identified pair of cameras, validate measured positions, or serve a distal reader."""

import argparse
import json
import os
from pathlib import Path


def main():
    from .acquisition import Acquisition, calibration
    from .commission import qualify, record
    from .endpoint import build_server
    from .reader import Reader, UNITS
    from .uvc import Uvc, inventory, usb_identity

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    identify = sub.add_parser("identify", help="Read USB identity from an opened video device")
    identify.add_argument("video", type=Path)
    identify.add_argument("--helper", type=Path, help="Read current V4L2 mode and control inventory")
    enroll = sub.add_parser("record", help="Capture two native frames at an independently gauged pose")
    build = sub.add_parser("qualify", help="Validate both approaches from original gauged frames")
    serve = sub.add_parser("serve", help="Expose an independently qualified physical camera pair")
    for arg in (enroll, build, serve):
        arg.add_argument("profile", type=Path)
    for arg in (enroll, serve):
        arg.add_argument("--helper", required=True, type=Path)
    enroll.add_argument("--control", required=True, choices=UNITS)
    enroll.add_argument("--reference", required=True, type=float)
    enroll.add_argument("--reference-error", required=True, type=float)
    enroll.add_argument("--direction", required=True, type=int, choices=(-1, 1))
    enroll.add_argument("--gauge-id", required=True)
    enroll.add_argument("--out", required=True, type=Path)
    build.add_argument("records", type=Path)
    build.add_argument("--out", required=True, type=Path)
    serve.add_argument("--samples", required=True, type=Path)
    serve.add_argument("--state-dir", required=True, type=Path)
    serve.add_argument("--transport", required=True)
    args = parser.parse_args()
    if args.command == "identify":
        fd = os.open(args.video, os.O_RDONLY | os.O_NONBLOCK)
        try:
            print(json.dumps(inventory(fd, args.helper) if args.helper else usb_identity(fd), indent=2))
        finally:
            os.close(fd)
        return
    if args.command == "serve":
        config, checksum = calibration(args.profile, source="hardware")
        uvc = Uvc(config, args.helper, history=args.state_dir / "uvc-frames.sqlite3")
        src = Acquisition(uvc, config, checksum)
        build_server(Reader(src, args.samples), args.state_dir).run(args.transport)
        return
    config = json.loads(args.profile.read_text())
    if args.command == "record":
        record(config, Uvc(config, args.helper), args.control, args.out, args.reference,
               args.reference_error, args.direction, args.gauge_id)
    else:
        qualify(config, args.records, args.out)


if __name__ == "__main__":
    main()
