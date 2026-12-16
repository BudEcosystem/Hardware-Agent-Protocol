"""Close each observed detailed-cartridge contact against a named physical interface."""

from pathlib import Path
import json, hashlib

P = Path(__file__).resolve().parent


def run():
    n = json.loads((P / "review/native.json").read_text())
    fit = json.loads((P / "review/fit.json").read_text())
    native = hashlib.sha256(
        (P / "review/Rotor-workstation.blend").read_bytes()
    ).hexdigest()
    assert fit["native_sha256"] == n["native_sha256"] == native
    r = json.loads((P / "cad/parts.json").read_text())
    pin = ["3V3", "RTN", "SDA0", "SCL0", "SDA1", "SCL1"]
    labels = lambda key: r[key]["label"]
    eng = json.loads(
        (P.parents[1] / "electronics/rotor-reader/review/geometry.json").read_text()
    )

    def pairs(scope):
        p = set()

        def add(a, b):
            p.add(tuple(sorted((a, b))))

        add(labels("RR02"), labels("RR03"))
        add(labels("RR04"), "Selected winding / variable shaft")
        add(labels("RR05"), labels("PCB"))
        add(
            labels("RR06"),
            "Housing • warm pearl jacket"
            if "Condenser" in scope
            else "Stationary stay | two-hole jacket",
        )
        for j in range(1, 5):
            add(labels("SH" + str(j)), labels("RR03"))
            add(labels("SH" + str(j)), labels("B" + str(j)))
        for j in range(1, 3):
            add(labels("F" + str(j)), labels("RR05"))
            add(labels("N" + str(j)), "Cartridge | Seat with four-way lead comb")
        for k, c in eng["components"].items():
            if k != "J1":
                add(k + " package", labels("PCB"))
            for i in c["pads"]:
                pad = f"{k} Pad {i}"
                add(pad, labels("PCB"))
                if k != "J1":
                    add(pad, k + " package")
                else:
                    net = pin[int(i) - 1]
                    add(pad, "J1 solder " + net)
                    add("J1 solder " + net, "bare " + net)
        return p

    out = {}
    for scope, v in fit["cartridges"].items():
        obs = {
            tuple(sorted(x.removeprefix("Rotor | ") for x in t))
            for t in v["contact_pairs_at_pose"]
        }
        allowed = pairs(scope)
        bad = obs - allowed
        assert not bad, (scope, bad)
        assert {
            tuple(sorted(("J1 solder " + net, "bare " + net))) for net in pin
        } <= obs
        assert v["all_rotor_phases_to_fixed_nominal_mm"][0] > 0.300
        out[scope] = {
            "matched_contact_pairs": len(obs),
            "unexpected_pairs": sorted(bad),
            "all_six_wire_to_pad_paths_matched": True,
        }
    raw = {
        "native_sha256": native,
        "scope": "Full native survey of four distinct core/host interface variants. Other shared internal part meshes checked by repeated station hashes in native.json. Surface contacts only; fitted nuts and pin use nominal thread/press envelopes.",
        "variants": out,
    }
    (P / "review/first-article-interfaces.json").write_text(
        json.dumps(raw, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
