"""Bind independently reduced serial measurements to the ordered powered modules."""

import hashlib
import json

from inertia_fit import OUT, estimate
from inertia_gain import witness
from kit import Layout, ROOT
from coupon_route_trial import LAYOUT, EXTENDED


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    cal_file = OUT / "calibration.json"
    cal = json.loads(cal_file.read_text())
    bench = json.loads((OUT / "benchmark.json").read_text())
    force_cal = OUT / "force-calibration.json"
    force_by_serial = {
        r["serial"]: r
        for r in json.loads((OUT / "force-witness.json").read_text())["specimens"]
    }
    qualifications = []
    joints = []
    receipts = []
    by_serial = {r["serial"]: r for r in bench["specimens"]}
    for axis in range(1, 7):
        serial = f"SIM-J{axis}"
        src = by_serial[serial]
        path = OUT / src["file"]
        raw = digest(path.read_bytes())
        if raw != src["sha256"]:
            raise ValueError("measurement digest differs")
        fit = estimate(path, cal)
        if fit["decision"] != "in-range":
            raise ValueError(f"{serial} not admitted: {fit['decision']}")
        force = force_by_serial[serial]
        force_path = OUT / force["force_samples"]
        if (
            force["source_sha256"] != raw
            or digest(force_path.read_bytes()) != force["force_sha256"]
        ):
            raise ValueError("force reference does not match the spindle acquisition")
        independent = witness(force_path, cal, json.loads(force_cal.read_text()), fit)
        if independent["decision"] != "in-range":
            raise ValueError(f"{serial} independent torque conversion disagrees")
        qualifications.append(
            dict(
                serial=serial,
                added_inertia_sha256=raw,
                force_calibration_sha256=digest(force_cal.read_bytes()),
                force_sha256=force["force_sha256"],
                independent_result=independent,
            )
        )
        low, high = fit["interval_kgm2"]
        receipt = dict(
            serial=serial,
            source=src["file"],
            source_sha256=raw,
            calibration_sha256=digest(cal_file.read_bytes()),
            estimate_kgm2=fit["rotor_kgm2"],
            lower_kgm2=low,
            upper_kgm2=high,
            decision=fit["decision"],
        )
        receipts.append(receipt)
        key = digest(
            json.dumps(
                receipt, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        )
        joints.append(
            dict(
                serial=serial,
                estimate_kgm2=fit["rotor_kgm2"],
                lower_kgm2=low,
                upper_kgm2=high,
                receipt_sha256=key,
            )
        )
    configs = {}
    base = ROOT / "layouts/guided-camera"
    for old in (LAYOUT, EXTENDED):
        original = base / old
        spec = json.loads(original.read_text())
        spec["joint_inertias"] = joints
        new = base / old.replace("-coupon-sim", "-inertia-sim")
        new.write_text(json.dumps(spec, indent=2, allow_nan=False) + "\n")
        layout = Layout.read(new)
        assert layout.identity != Layout.read(original).identity
        configs[new.name] = layout.identity
    (OUT / "installed.json").write_text(
        json.dumps(
            dict(
                receipts=receipts, layouts=configs, force_qualifications=qualifications
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    print(configs)


if __name__ == "__main__":
    main()
