"""Offline qualification and deployment of an independently pinned metric-stage travel instrument."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from triAct.console.installed import read_config
from triAct.firmware.gateway import load_commission
from triAct.firmware.stage_navigation import XY, bindings
from triAct.loader.endpoint import LoaderCommission
from .reader import canonical
from .travel import load_receipt, qualify, receipt_digest


def read(path):
    return json.loads(Path(path).read_text())


def write_new(path, data):
    """Publish a complete new JSON or leave a previous operator file untouched."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(canonical(data))
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(name, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            name.unlink(missing_ok=True)


def install(
    instrument, profiles, loader_path, receipt, trusted, clearance_id, simulated
):
    cfg = read_config(instrument)
    if cfg.get("test_fixture", False) != simulated:
        raise ValueError(
            "Selected physical or simulated mode differs from the installed instrument."
        )
    loaded = [load_commission(p, simulated=simulated) for p in profiles]
    if len({c.axis for c in loaded}) != len(loaded) or len(
        {c.uid for c in loaded}
    ) != len(loaded):
        raise ValueError("Repeated axis commission or silicon UID.")
    axes = {c.axis: c for c in loaded}
    if not set(XY) <= set(axes) or not set(axes) <= set(cfg["axes"]):
        raise ValueError("Supply both installed stage pod commissions.")
    for axis, c in axes.items():
        a = cfg["axes"][axis]
        if (
            c.uid != a["uid"]
            or c.boot != a["boot"]
            or (axis in XY and (c.clutch_epoch is None or not a.get("clutch_required")))
        ):
            raise ValueError(
                "Installed pod identity, boot or clutch requirement differs from rotary commission."
            )
    metrology = cfg["stage_metrology"]
    if set(metrology["rotors"]) != set(XY):
        raise ValueError("Both independent rotor readers must be installed.")
    loader = LoaderCommission(**read(loader_path))
    if any(
        cfg["loader"].get(k) != getattr(loader, k)
        for k in ("cassette_id", "registration_id")
    ):
        raise ValueError(
            "Cassette or loader registration differs from the installed instrument."
        )
    if (
        "controller_boot" in cfg["loader"]
        and cfg["loader"]["controller_boot"] != loader.controller_boot
    ):
        raise ValueError("Loader boot differs from installed instrument.")
    identity = bindings(metrology, axes, loader, clearance_id)
    verified = load_receipt(
        receipt,
        identities=identity,
        source="fixture" if simulated else "hardware",
        expected_sha256=trusted,
    )
    if any(axes[a].period_ms != verified["drive_period_ms"] for a in XY):
        raise ValueError(
            "Both commissioned pulse periods must match independently qualified timing."
        )
    return dict(
        stage_metrology=metrology,
        clearance_id=clearance_id,
        travel_receipt=verified,
        travel_sha256=trusted,
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("qualify", help="Verify original independently gauged records")
    q.add_argument("registration", type=Path)
    q.add_argument("records", type=Path)
    q.add_argument("--out", type=Path, required=True)
    i = sub.add_parser(
        "install",
        help="Write gateway configuration from a separately trusted travel receipt",
    )
    i.add_argument("instrument", type=Path)
    i.add_argument("--profile", type=Path, action="append", required=True)
    i.add_argument("--loader-profile", type=Path, required=True)
    i.add_argument("--receipt", type=Path, required=True)
    i.add_argument("--receipt-sha256", required=True)
    i.add_argument("--clearance-id", required=True)
    i.add_argument("--out", type=Path, required=True)
    i.add_argument(
        "--simulated",
        action="store_true",
        help="Require fixture-source evidence throughout",
    )
    args = ap.parse_args(argv)
    try:
        if args.cmd == "qualify":
            if not args.records.is_dir():
                raise ValueError(
                    "Expected a directory of individual held-out gauge record JSON files."
                )
            result = qualify(
                read(args.registration),
                (read(p) for p in sorted(args.records.glob("*.json"))),
            )
            digest = receipt_digest(result)
            write_new(args.out, result)
            print(
                json.dumps(
                    {
                        "receipt_sha256": digest,
                        "source": result["source"],
                        "qualified_cases": result["qualified_cases"],
                    }
                )
            )
        else:
            result = install(
                args.instrument,
                args.profile,
                args.loader_profile,
                read(args.receipt),
                args.receipt_sha256,
                args.clearance_id,
                args.simulated,
            )
            write_new(args.out, result)
            print(
                json.dumps(
                    {
                        "stage_travel_sha256": result["travel_sha256"],
                        "samples": result["stage_metrology"]["stage"]["samples"],
                        "gateway_stage_travel": str(args.out.resolve()),
                    }
                )
            )
    except (ValueError, KeyError, TypeError, OSError) as exc:
        ap.exit(2, f"Travel configuration refused: {exc}\n")


if __name__ == "__main__":
    main()
