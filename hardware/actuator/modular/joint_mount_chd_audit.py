"""Check a CHD inspection from CAD and scanner enrollment through source pixels."""

import json
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_guide_enrollment import check_installed
from rack_bead_focus import replay

SIM = OUT / "simulation"


def read(p):
    return json.loads(p.read_bytes())


def audit():
    build = SIM / "13000"
    layout = CandidateLayout.read(build / "layout.json")
    install = SIM / "commissioning"
    batch = install / "acquisition"
    deep = read(install / "readback.json")
    fasteners = read(install / "driver-receipt.json")
    good = build / "signed-bead"
    result = read(good / "result.json")
    guard = result["installation_evidence"]
    pin = (install / "enrollment-pin.txt").read_text().strip()
    mechanics = read(good / "mechanics.json")
    assert (
        digest(batch / "enrollment.json")
        == pin
        == deep["enrollment"]
        == guard["multi_camera_scanner"]["enrollment"]
    )
    assert (
        layout.identity
        == result["assembly"]
        == fasteners["assembly"]
        == deep["rack"]
        == mechanics["assembly"]
    )
    assert fasteners["epoch"] == guard["epoch"] == deep["epoch"]
    assert (
        mechanics["scanner_enrollment_pin"] == pin
        and guard["admitted"]
        and result["passed"]
    )
    assert (
        deep["accepted_images"] == 212
        and deep["stations"] == 40
        and check_installed(batch) == 32
    )
    assert deep["clearance"]["ticks"] == deep["independent_clearance"]["ticks"]
    for key in ("external_bound_mm", "arm_bound_mm"):
        assert min(deep["clearance"][key], deep["independent_clearance"][key]) >= 3
    assert all(o["lease"] and o["state"] == "completed" for o in result["arm_moves"])
    assert {x["station"] for x in mechanics["contacts"]} == set(result["final_dials"])
    assert all(x["admitted"] for x in mechanics["contacts"])
    frames = [
        f
        for call in result["calls"]
        if call["name"] == "stream_frames" and isinstance(call["result"], list)
        for f in call["result"]
    ]
    assert min(f["sim_s"] for f in frames) > deep["park_us"] / 1e6
    check = replay(good, result)
    assert check == read(good / "replay.json") and check["positions"] == len(frames)
    stop = read(build / "powered-stop.json")
    assert (
        stop["episode"] == digest(build / "live-bead/result.json")
        and stop["assembly"] == layout.identity
    )
    soft = read(SIM / "5000/live-bead/result.json")
    assert (
        soft["passed"]
        and soft["answer"]["outcome"] == "unresolved"
        and all(x == 0 for x in soft["final_dials"].values())
    )
    assert (
        soft["arm_moves"][-1]["effect"] == "none"
        and soft["arm_moves"][-1]["error"]["mayHaveActed"] is False
    )
    refusal = read(SIM / "reference-enrollment/result.json")
    assert refusal["passed"] and refusal["decision"] == "hold"
    assert (
        refusal["before"]["value"] == refusal["after"]["value"]
        and refusal["before"]["epoch"] == refusal["after"]["epoch"]
    )
    assert (
        refusal["initial_dials"] == refusal["final_dials"]
        and refusal["arm_moves"][-1]["effect"] == "none"
    )
    summary = dict(
        assembly=layout.identity,
        service_epoch=deep["epoch"],
        scanner_enrollment=pin,
        park_s=deep["park_us"] / 1e6,
        first_stationary_exposure_s=min(f["sim_s"] for f in frames),
        range_exposures=212,
        operations=len(result["arm_moves"]),
        model_decisions=len(result["trace"]),
        moving_frames=check["during_motion"],
        stationary_frames=check["positions"],
        source_pixels=check["source_pixels"],
        max_rms_dn=check["max_rms_dn"],
        final_dials=result["final_dials"],
        specimen_error_um=result["specimen_check"]["error_um"],
        soft_refusal=soft["arm_moves"][-1]["error"]["message"],
        previous_identity_refused=refusal["passed"],
        evidence_sha256={
            p.relative_to(SIM).as_posix(): digest(p)
            for p in (
                good / "result.json",
                good / "mechanics.json",
                good / "replay.json",
                install / "readback.json",
                install / "driver-receipt.json",
                batch / "signature.json",
                build / "powered-stop.json",
            )
        },
    )
    (SIM / "acceptance.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    audit()
