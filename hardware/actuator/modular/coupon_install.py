"""Bind synthetic coupon fits to each installed lead of a separately identified simulation fixture."""

import json
from hashlib import sha256
from pathlib import Path

from coupon_fit import OUT, analyze, nominal_profiles, read_rows

BASE = OUT.parent / "rack-f"
NAME = "motor-rack-F-coupon-sim"


def compile_installation(config, profiles, fits, mapping):
    long_leads = set(config["sleeves"]["long_leads"])
    materials = {}
    for i in range(1, 7):
        for branch in ("motor", "feedback"):
            label = f"J{i}-{branch}"
            expected = branch + ("-long" if label in long_leads else "-short")
            sample = mapping[label]
            if json.loads(json.dumps(profiles[sample])) != json.loads(
                json.dumps(nominal_profiles()[expected])
            ):
                raise ValueError(
                    f"{label} coupon dimensions differ from the simulated geometry"
                )
            r = fits[sample]
            if not r["passes_coupon_screen"]:
                raise ValueError(f"{label} coupon {sample} failed characterization")
            materials[label] = dict(
                specimen=sample,
                cable_ei_nmm2=r["ei_nmm2"],
                boot_modulus_mpa=r["modulus_mpa"],
            )
    config = {
        **config,
        "revision": NAME,
        "material_evidence": "synthetic coupon benchmark",
        "sleeves": {**config["sleeves"], "by_lead": materials},
    }
    return config


def main():
    config = json.loads((BASE / "installation.json").read_text())
    profile = OUT / "synthetic-profiles.json"
    readings = OUT / "synthetic-readings.csv"
    profiles = json.loads(profile.read_text())
    fits = analyze(profiles, read_rows(readings))
    mapping = {
        f"J{i}-{b}": b
        + ("-long" if f"J{i}-{b}" in config["sleeves"]["long_leads"] else "-short")
        for i in range(1, 7)
        for b in ("motor", "feedback")
    }
    installed = compile_installation(config, profiles, fits, mapping)
    installed["source_sha256"] = {
        p.name: sha256(p.read_bytes()).hexdigest() for p in (profile, readings)
    }
    (OUT / "installation.json").write_text(json.dumps(installed, indent=2) + "\n")
    for p in (Path(__file__).resolve().parent / "layouts/guided-camera").glob(
        "*-rack-f.json"
    ):
        record = json.loads(p.read_text())
        record["motor_harness"] = NAME
        p.with_stem(p.stem + "-coupon-sim").write_text(
            json.dumps(record, separators=(",", ":")) + "\n"
        )


if __name__ == "__main__":
    main()
