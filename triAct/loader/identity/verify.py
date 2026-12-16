"""Seal a native run and independently reproduce its pixel observations from the archive."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import numpy as np
from .codes import decode, require
from .collector import compare_corners


def pack(root, bundle):
    report = json.loads((root / "six-slot-observations.json").read_text())
    with ZipFile(bundle, "w", ZIP_DEFLATED, compresslevel=7) as z:
        z.writestr("audit.json", json.dumps(report, indent=2) + "\n")
        profile = json.loads((root / "fixture-profile.json").read_text())
        z.writestr(
            "optical-registration.json",
            json.dumps(
                {
                    k: profile[k]
                    for k in (
                        "shape",
                        "corners_px",
                        "camera_id",
                        "camera_serial",
                        "position_tolerance_px",
                    )
                },
                indent=2,
            )
            + "\n",
        )
        for o in report["mapped_slots"].values():
            for f in o["raw_frames"]:
                raw = Path(f["raw"])
                for path in (raw, raw.parent / "frame.json"):
                    z.write(root / "camera" / path, str(path))


def verify(bundle):
    with ZipFile(bundle) as z:
        report = json.loads(z.read("audit.json"))
        p = json.loads(z.read("optical-registration.json"))
        rows = []
        require(
            report["evidence"] == "fixture-pixels" and report["status"] == "verified",
            "Missing native fixture audit",
        )
        transfers = report["transfers"]
        require(
            len(transfers) == 12 and len({r["operation"] for r in transfers}) == 12,
            "Unconfirmed loader round trips",
        )
        revision = report["initial_revision"]
        uids = set()
        frame_ids = set()
        raw_hashes = set()
        for slot in range(1, 7):
            a, b = transfers[2 * (slot - 1) : 2 * slot]
            o = report["mapped_slots"][str(slot)]
            alias = f"shelf-{slot:02d}"
            require(
                (a["direction"], a["revision"], b["direction"], b["revision"])
                == ("load", revision + 1, "return", revision + 2)
                and all(
                    t["rail_off"]
                    and t["reported_landed"]
                    and t["slot"] == slot
                    and t["slide_id"] == alias
                    for t in (a, b)
                )
                and o["source_slot"] == slot
                and o["slot_alias"] == alias
                and o["loader_revision"] == a["revision"]
                and o["controller_boot"] == report["controller_boot"]
                and o["custody_epoch"] == report["custody_epoch"],
                "Custody/observation mismatch",
            )
            revision += 2
            read = []
            for f in o["raw_frames"]:
                data = z.read(f["raw"])
                meta = json.loads(z.read(f["raw"].replace("sensor.raw", "frame.json")))
                digest = hashlib.sha256(data).hexdigest()
                require(
                    f["frame_id"] not in frame_ids
                    and digest not in raw_hashes
                    and digest == meta["sha256"] == f["sha256"]
                    and (meta["serial"], meta["camera_id"]) == (p["camera_serial"], p["camera_id"])
                    and meta["valid_bits"] == meta["storage_bits"] == 8
                    and (meta["height"], meta["width"]) == tuple(p["shape"])
                    and (meta["operation_id"], meta["frame_id"])
                    == (f["operation_id"], f["frame_id"]),
                    "Native archive provenance mismatch",
                )
                frame_ids.add(f["frame_id"])
                raw_hashes.add(digest)
                native = np.frombuffer(data, dtype=np.uint8).reshape(p["shape"])
                ev = decode(native, 8, [0, 0, 1, 1], registration=p["corners_px"])
                require(
                    ev["slide_uid"] == o["slide_uid"]
                    and compare_corners(ev["corners_px"], p["corners_px"])
                    <= p["position_tolerance_px"],
                    "Independent native decode disagrees",
                )
                read.append(
                    dict(
                        sha256=digest,
                        min_pixels_per_module=ev["min_pixels_per_module"],
                        contrast=ev["normalized_contrast"],
                        module_errors=ev["module_errors"],
                    )
                )
            require(
                len(read) == 2 and o["slide_uid"] not in uids,
                "Duplicate UID/frame or missing observation",
            )
            uids.add(o["slide_uid"])
            rows.append(dict(slot=slot, alias=alias, decoded_uid=o["slide_uid"], raw=read))
        require(revision == report["terminal_revision"], "Incorrect final custody")
    return dict(
        schema="triact.native-slide-identity-check/1",
        fixture=True,
        archive_sha256=hashlib.sha256(bundle.read_bytes()).hexdigest(),
        transfer_receipts=len(transfers),
        raw_frames=len(frame_ids),
        terminal_revision=revision,
        observations=rows,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--pack-run", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.pack_run:
        pack(a.pack_run, a.archive)
    out = json.dumps(verify(a.archive), indent=2) + "\n"
    if a.out:
        a.out.write_text(out)
    else:
        print(out)
