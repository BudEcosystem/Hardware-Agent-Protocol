"""python -m triAct.camera list|serve|snap."""

import argparse
import asyncio
import json
import os
from pathlib import Path

from .endpoint import build_server, snap
from .owner import CameraError, CameraOwner, inventory, load_sdk


def main():
    parser = argparse.ArgumentParser(description="TriAct physical ToupCam BHMS endpoint")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="Enumerate SDK IDs without opening a camera")
    serving = commands.add_parser("serve", help="Own the exact camera and serve its BHMS device")
    for c in (listing, serving):
        c.add_argument(
            "--sdk-dir", type=Path, required=True, help="Directory containing official toupcam.py"
        )
    serving.add_argument("--camera-id", required=True)
    serving.add_argument(
        "--serial", help="Require this camera serial at initial open and after reconnection"
    )
    serving.add_argument("--output", required=True, type=Path)
    serving.add_argument(
        "--transport", default="stdio", help="BHMS stdio, unix:PATH, or loopback ws://HOST:PORT"
    )
    serving.add_argument("--exposure-us", type=int, default=10_000)
    serving.add_argument(
        "--resolution", type=int, default=0, help="SDK preview resolution index (default 0)"
    )
    serving.add_argument(
        "--timeout", type=float, default=5.0, help="Fresh-frame wait in seconds (0 to 60]"
    )
    taking = commands.add_parser(
        "snap", help="Invoke a fresh capture on an already-running BHMS server"
    )
    taking.add_argument("target")
    taking.add_argument(
        "--key", required=True, help="Keep this key when retrying an interrupted request"
    )
    args = parser.parse_args()
    try:
        if args.command == "snap":
            result = asyncio.run(snap(args.target, args.key, os.environ.get("BHMS_TOKEN")))
        else:
            sdk = load_sdk(args.sdk_dir)
            if args.command == "list":
                result = inventory(sdk)
            else:
                with CameraOwner(
                    sdk,
                    args.camera_id,
                    args.output,
                    serial=args.serial,
                    exposure_us=args.exposure_us,
                    resolution=args.resolution,
                    timeout_s=args.timeout,
                ) as owner:
                    build_server(owner).run(args.transport)
                return
        print(json.dumps(result, indent=2))
    except (CameraError, ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
