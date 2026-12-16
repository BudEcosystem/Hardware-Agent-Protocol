"""Read a commissioned instrument-side gauge on the existing RR1 serial bridge."""

import argparse
import asyncio
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import secrets

from bhms import DeviceFault, DeviceServer
from bhms.server.decorators import Range

from .endpoint import RESULT as ROTOR_RESULT
from .reader import (
    Calibration,
    DIES,
    RotorReader,
    WitnessError,
    number,
    check_envelope,
    shaft_interval,
    signed,
)
from .transport import LineBridge

AXES = {"focus": "AX01", "stage_x": "AX03", "stage_y": "AX04", "light": "AX06"}
LIMIT = 70


@dataclass(frozen=True)
class DialCalibration(Calibration):
    # Explicit discriminator prevents enrollment of a motor/winding calibration as a dial.
    application: str = ""

    def check(self):
        super().check()
        if (
            self.application != "triact.instrument-dial/1"
            or self.axis not in AXES.values()
        ):
            raise WitnessError(
                "Expected an instrument-side calibration for one microscope dial"
            )


def verify_dial_registration(cal, record):
    if (
        not isinstance(record, bytes)
        or hashlib.sha256(record).hexdigest() != cal.gauge_record_sha256
    ):
        raise WitnessError("Missing or changed instrument gauge record")
    data = json.loads(record)
    if not isinstance(data, dict) or data.get("schema") != "triact.dial-registration/1":
        raise WitnessError("Invalid dial registration record")
    for key in (
        "axis",
        "head_uid",
        "reader_uid",
        "mount_id",
        "pod_uid",
        "calibration_id",
    ):
        if data.get(key) != getattr(cal, key):
            raise WitnessError(
                "Instrument gauge record belongs to another installation"
            )
    for key in ("gauge_id", "knob_witness_id", "operating_envelope", "held_out_run_id"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise WitnessError(f"Missing commissioning field {key}")
    allowance = data.get("shared_bound_deg")
    if not number(allowance) or not 0 < allowance <= cal.shared_error_deg:
        raise WitnessError("Gauge uncertainty exceeds registered common error")
    coverage = set()
    if not isinstance(data.get("observations"), list):
        raise WitnessError("Expected held-out dial observations")
    for row in data["observations"]:
        if not isinstance(row, dict):
            raise WitnessError("Malformed gauge row")
        angle = row.get("gauge_deg")
        station = row.get("station_deg")
        direction = row.get("approach")
        if (
            not number(angle)
            or type(station) is not int
            or station not in range(-LIMIT, LIMIT + 1, 5)
            or abs(station - angle) > 0.25
            or direction not in ("CW", "CCW")
        ):
            raise WitnessError("Invalid instrument reference angle or approach")
        for die in DIES:
            raw = row.get(die + "_raw")
            if type(raw) is not int or not 0 <= raw < 4096:
                raise WitnessError("Missing physical Hall sample")
            if abs(signed(cal.angle(die, raw) - angle)) > getattr(
                cal, die + "_error_deg"
            ) + cal.quantization(die):
                raise WitnessError("Gauge residual exceeds registered die error")
        coverage.add((station, direction))
    if len(coverage) != 2 * len(range(-LIMIT, LIMIT + 1, 5)):
        raise WitnessError("Incomplete bidirectional instrument-side gauge coverage")


class DialReader(RotorReader):
    schema = "triact.dial-angle/1"
    verify_physical = staticmethod(verify_dial_registration)

    def __init__(self, transport, calibration, *, gauge_record=None):
        if not isinstance(calibration, DialCalibration):
            raise WitnessError("Expected an instrument-side calibration")
        super().__init__(transport, calibration, gauge_record=gauge_record)

    @staticmethod
    def estimate(samples, cal):
        result = shaft_interval(samples, cal)
        angle = signed(result.pop("rotor_angle_deg"))
        if abs(angle) + result["error_deg"] > LIMIT:
            raise WitnessError("Dial interval outside commissioned travel")
        return {"dial_deg": angle, **result}


def require_fresh_dial(
    observation,
    *,
    challenge,
    calibration,
    service_epoch,
    reader_boot,
    after_sequence,
    now_ns=None,
):
    if not isinstance(calibration, DialCalibration):
        raise WitnessError("Expected an instrument-side calibration")
    row = check_envelope(
        observation,
        schema=DialReader.schema,
        challenge=challenge,
        calibration=calibration,
        service_epoch=service_epoch,
        reader_boot=reader_boot,
        after_sequence=after_sequence,
        now_ns=now_ns,
    )
    actual = DialReader.estimate(row["samples"], calibration)
    if (
        not number(row.get("dial_deg"))
        or not number(row.get("error_deg"))
        or any(row.get(k) != v for k, v in actual.items())
    ):
        raise WitnessError(
            "Published dial angle disagrees with independent die intervals"
        )
    return row


def build_server(reader, state_dir):
    cal = reader.calibration
    server = DeviceServer(
        "triact-dial-" + cal.axis.lower(),
        state_dir=Path(state_dir) / cal.head_uid / cal.digest,
        strict=True,
        programs=False,
    )
    dev = server.device(
        "dial-angle",
        name=f"{cal.axis} instrument-side stationary dial",
        identity={"model": "AS5200L/24AA02E48", "serialNumber": cal.head_uid},
    )
    result = {
        k: v
        for k, v in ROTOR_RESULT.items()
        if k not in ("mechanical_bin", "phase_index", "rotor_angle_deg")
    }
    result["dial_deg"] = Range(-LIMIT, LIMIT, unit="degree")

    @dev.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=result,
        max_duration_ms=450,
    )
    async def observe_dial(ctx, challenge: str):
        """Read three pairs from a stationary dial and bound the registered angle."""
        try:
            return await asyncio.to_thread(reader.observe, challenge)
        except (ValueError, OSError) as exc:
            raise DeviceFault(
                str(exc), effect="none", proof="Read-only instrument-side acquisition"
            ) from exc

    return server


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("observe", "serve"))
    for name in ("profile", "gauge-record"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--tty", required=True)
    p.add_argument("--transport", default="stdio")
    p.add_argument("--state-dir", type=Path)
    a = p.parse_args()
    if a.action == "serve" and not a.state_dir:
        p.error("serving requires --state-dir")
    cal = DialCalibration(**json.loads(a.profile.read_text()))
    cal.check()
    if cal.evidence != "physical":
        p.error("physical serial mode needs an enrolled physical profile")
    record = a.gauge_record.read_bytes()
    verify_dial_registration(cal, record)
    port = LineBridge(a.tty)
    try:
        reader = DialReader(port, cal, gauge_record=record)
        if a.action == "serve":
            build_server(reader, a.state_dir).run(a.transport)
        else:
            print(json.dumps(reader.observe(secrets.token_hex(16)), indent=2))
    finally:
        port.close()


if __name__ == "__main__":
    main()
