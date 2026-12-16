"""Acquire an independently gauged park-contact qualification over two strict BHMS services."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime
import hashlib
from importlib import import_module
import json
import math
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

from bhms.client import Client

from .focus_park import load_survey

WITNESS = import_module("triAct.firmware.focus-sensor.witness")
FOCUS = "focus-home"
WAVEFORMS = {(0, 1, 0): "outside", (0, 2, 0): "inside"}
MAX_AGE_MS = 250
MAX_BRACKET_NS = 500_000_000


def positive(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return value


def required_strings(record, *keys):
    for key in keys:
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"Missing {key}")


async def sample_property(client, device, name):
    obs = (
        await client.properties_read(device, name, fresh=True, max_age_ms=MAX_AGE_MS)
    ).observation
    if obs.quality != "valid" or obs.age_ms is None or obs.age_ms > MAX_AGE_MS:
        raise ValueError(f"{device}/{name} did not return a current valid observation")
    return obs


def readonly(desc, properties):
    for name in properties:
        prop = desc.properties.get(name)
        if prop is None or prop.read_effect != "none" or prop.requires_lease:
            raise ValueError(
                f"Expected an independent read-only property {desc.device_id}/{name}"
            )


def config_check(cfg):
    required_strings(cfg, "station_id", "qualification_id")
    ref, gauge = cfg["focus_reference"], cfg["gauge"]
    required_strings(
        ref, "endpoint", "uid", "boot", "scope_id", "mount_id", "calibration_id"
    )
    required_strings(
        gauge, "endpoint", "device", "gauge_id", "calibration_id", "datum_id"
    )
    for address in (ref["endpoint"], gauge["endpoint"]):
        if not address.startswith("unix:/") or not Path(address[5:]).is_absolute():
            raise ValueError(
                "Both commissioning services must use local absolute Unix socket paths"
            )
    if (
        os.path.samefile(ref["endpoint"][5:], gauge["endpoint"][5:])
        or ref["uid"] == gauge["gauge_id"]
        or gauge["device"] == FOCUS
    ):
        raise ValueError("A separate, identified stage-Z gauge service is required")
    if positive(cfg["step_mm"], "step_mm") > 0.1:
        raise ValueError("step_mm cannot exceed 0.10 mm")
    positive(cfg["hold_error_mm"], "hold_error_mm")
    if positive(cfg["expires_utc"], "expires_utc") <= time.time():
        raise ValueError("Proposed qualification has expired")


class Acquisition:
    def __init__(self, cfg, focus, gauge, test_fixture):
        self.cfg, self.ref, self.g = cfg, cfg["focus_reference"], cfg["gauge"]
        self.focus, self.gauge = focus, gauge
        self.test_fixture = test_fixture
        self.focus_seq = self.gauge_seq = -1
        self.gauge_epoch = None

    async def credentials(self):
        evidence = "simulated" if self.test_fixture else "measured"
        focus_source = await sample_property(self.focus, FOCUS, "transport_source")
        if focus_source.evidence != "reported" or focus_source.value != (
            "fixture" if self.test_fixture else "hardware-usb"
        ):
            raise ValueError("Focus reader transport is incompatible with this survey")
        epoch = await sample_property(self.focus, FOCUS, "service_epoch")
        serial = await sample_property(self.focus, FOCUS, "sensor_uid")
        if serial.value != self.ref["uid"] or not epoch.value:
            raise ValueError("Focus reader UID or service epoch mismatch")
        dev = self.g["device"]
        gauge_source = await sample_property(self.gauge, dev, "transport_source")
        if gauge_source.evidence != "reported" or gauge_source.value != (
            "fixture" if self.test_fixture else "hardware"
        ):
            raise ValueError("Stage gauge transport is incompatible with this survey")
        registration = await sample_property(self.gauge, dev, "calibration")
        if registration.evidence != "reported":
            raise ValueError(
                "Gauge adapter did not report its calibration registration"
            )
        cert = registration.value
        if (
            not isinstance(cert, dict)
            or any(
                cert.get(k) != self.g[k]
                for k in ("gauge_id", "calibration_id", "datum_id")
            )
            or cert.get("scope_id") != self.ref["scope_id"]
        ):
            raise ValueError("Stage gauge calibration, serial or stand datum changed")
        start = positive(cert["calibrated_utc"], "gauge calibration timestamp")
        expiry = positive(cert["expires_utc"], "gauge calibration expiry")
        if not start <= time.time() < expiry:
            raise ValueError("Stage gauge calibration has expired or has yet to start")
        positive(cert["uncertainty_mm"], "gauge calibration uncertainty")
        # Binding the services' own observation epochs also catches a restarted adapter
        # when it fronts a gauge with an independent on-device sequence and epoch.
        return dict(
            focus_transport=focus_source.value,
            focus_epoch=epoch.value,
            focus_service_epoch=epoch.epoch,
            gauge_transport=gauge_source.value,
            gauge_service_epoch=gauge_source.epoch,
            gauge_evidence=evidence,
            calibration=cert,
        )

    async def open(self):
        fd = (await self.focus.devices_describe(FOCUS)).description
        gd = (await self.gauge.devices_describe(self.g["device"])).description
        for desc, serial in ((fd, self.ref["uid"]), (gd, self.g["gauge_id"])):
            if not desc.identity or desc.identity.serial_number != serial:
                raise ValueError(f"Incorrect device identity for {desc.device_id}")
        readonly(fd, ("transport_source", "service_epoch", "sensor_uid"))
        readonly(gd, ("stage_z", "transport_source", "calibration"))
        action = fd.actions.get("observe_park")
        if not action or action.effect != "none" or action.requires_lease:
            raise ValueError("Focus reader lacks the read-only park observation action")
        self.bound = await self.credentials()
        prop = gd.properties["stage_z"]
        if (
            prop.evidence != self.bound["gauge_evidence"]
            or prop.schema_.get("x-bhms-unit") != "mm"
        ):
            raise ValueError(
                "Stage gauge must expose the selected evidence and millimetres"
            )
        self.sources = dict(
            gauge_device=gd.device_id,
            gauge_endpoint=self.g["endpoint"],
            gauge_identity=gd.identity.model_dump(by_alias=True, exclude_none=True),
            gauge_description_digest=gd.digest,
            focus_endpoint=self.ref["endpoint"],
            focus_identity=fd.identity.model_dump(by_alias=True, exclude_none=True),
            focus_description_digest=fd.digest,
            reference=self.ref,
            **self.bound,
        )

    async def verify_sources(self):
        if await self.credentials() != self.bound:
            raise ValueError(
                "The reader, gauge service or calibration changed during the survey"
            )

    async def gauge_read(self):
        started = time.monotonic_ns()
        wall_start = time.time()
        o = await sample_property(self.gauge, self.g["device"], "stage_z")
        received = time.monotonic_ns()
        wall_end = time.time()
        acquired = (
            datetime.fromisoformat(o.acquired_at).timestamp() if o.acquired_at else None
        )
        # Same-host UTC timestamps are presented to microsecond precision by BHMS.
        if (
            acquired is None
            or not wall_start - 0.0000011 <= acquired <= wall_end
            or o.source != self.g["gauge_id"]
            or o.evidence != self.bound["gauge_evidence"]
            or o.unit != "mm"
            or type(o.value) not in (int, float)
            or not math.isfinite(o.value)
            or (self.gauge_epoch is not None and o.epoch != self.gauge_epoch)
            or o.sequence <= self.gauge_seq
            or (o.uncertainty is not None and not math.isfinite(o.uncertainty))
        ):
            raise ValueError(
                "Stage gauge supplied a stale, changed or non-measured source/sequence"
            )
        self.gauge_epoch, self.gauge_seq = o.epoch, o.sequence
        return dict(
            request_ns=started,
            response_ns=received,
            observation=o.model_dump(mode="json", by_alias=True, exclude_none=True),
        )

    async def point(self):
        await self.verify_sources()
        before = await self.gauge_read()
        nonce = secrets.token_hex(16)
        async with asyncio.timeout(0.5):
            op = (
                await self.focus.actions_invoke(
                    FOCUS,
                    "observe_park",
                    {"challenge": nonce},
                    operation_key=nonce,
                    wait_ms=100,
                )
            ).operation
            while not op.settled:
                op = (await self.focus.operations_wait(op.operation_id, 100)).operation
        if (
            op.state != "completed"
            or op.device_id != FOCUS
            or op.action != "observe_park"
            or op.operation_key != nonce
        ):
            raise ValueError(
                f"Focus reader did not complete the park challenge: {op.error}"
            )
        obs = WITNESS.consume(
            op.result,
            challenge=nonce,
            uid=self.ref["uid"],
            boot=self.ref["boot"],
            reader_epoch=self.bound["focus_epoch"],
            calibration_id=self.ref["calibration_id"],
            after_sequence=self.focus_seq,
        )
        self.focus_seq = obs["sequence"]
        state = WAVEFORMS.get(tuple(obs["contact_phases"]))
        if (
            state is None
            or state != obs["park_state"]
            or any(obs[k] != self.ref[k] for k in ("scope_id", "mount_id"))
        ):
            raise ValueError("Invalid contact challenge or focus mounting identity")
        after = await self.gauge_read()
        if not (
            before["response_ns"]
            <= obs["issued_monotonic_ns"]
            <= obs["received_monotonic_ns"]
            <= after["request_ns"]
            and after["response_ns"] - before["request_ns"] <= MAX_BRACKET_NS
        ):
            raise ValueError(
                "Gauge observations did not bracket the switch in the allotted time"
            )
        left, right = before["observation"], after["observation"]
        spread = abs(left["value"] - right["value"])
        hold_error = self.cfg["hold_error_mm"]
        if spread > hold_error:
            raise ValueError("Stage moved between bracketing gauge readings")
        uncertainty = (
            self.bound["calibration"]["uncertainty_mm"]
            + max(left.get("uncertainty", 0), right.get("uncertainty", 0))
            + spread / 2
            + hold_error
        )
        z = (left["value"] + right["value"]) / 2
        return [z, state], dict(
            gauge_before=before,
            operation_id=op.operation_id,
            switch=obs,
            gauge_after=after,
            uncertainty_mm=uncertainty,
        )


async def acquire(cfg, output, ready, *, test_fixture=False):
    """Call ready(direction, target_mm) once per hold; it authorizes observation only."""
    config_check(cfg)
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    async with AsyncExitStack() as stack:
        clients = []
        for profile in (cfg["focus_reference"], cfg["gauge"]):
            clients.append(
                await stack.enter_async_context(
                    await Client.connect(profile["endpoint"], strict=True)
                )
            )
        a = Acquisition(cfg, *clients, test_fixture)
        await a.open()
        report = dict(
            schema="triact.focus-park/1",
            evidence="fixture" if test_fixture else "measured",
            station_id=cfg["station_id"],
            qualification_id=cfg["qualification_id"],
            gauge_id=a.g["gauge_id"],
            uid=a.ref["uid"],
            mount_id=a.ref["mount_id"],
            scope_id=a.ref["scope_id"],
            started_utc=time.time(),
            expires_utc=min(cfg["expires_utc"], a.bound["calibration"]["expires_utc"]),
            hold_error_mm=cfg["hold_error_mm"],
            uncertainty_mm=0,
            sources=a.sources,
            provenance={},
        )
        segments = math.ceil(9 / cfg["step_mm"])
        for direction, indices in (
            ("rising", range(segments + 1)),
            ("falling", range(segments, -1, -1)),
        ):
            rows, trace = [], []
            for i in indices:
                await ready(direction, -6.5 + 9 * i / segments)
                row, record = await a.point()
                if rows:
                    step = (row[0] - rows[-1][0]) * (1 if direction == "rising" else -1)
                    if not 0 < step <= 0.100001:
                        raise ValueError(
                            f"Measured {direction} pass changed direction or exceeded 0.10 mm spacing"
                        )
                elif (direction == "rising" and row[0] > -6.5) or (
                    direction == "falling" and row[0] < 2.5
                ):
                    raise ValueError(
                        f"Measured {direction} pass started short of the required endpoint"
                    )
                rows.append(row)
                trace.append(record)
                report["uncertainty_mm"] = max(
                    report["uncertainty_mm"], record["uncertainty_mm"]
                )
            report[direction], report["provenance"][direction] = rows, trace
        await a.verify_sources()
        report["surveyed_utc"] = time.time()
    data = (
        json.dumps(report, sort_keys=True, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode()
    digest = hashlib.sha256(data).hexdigest()
    with tempfile.NamedTemporaryFile(dir=output.parent) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        bounds = load_survey(
            temp.name, digest, cfg["focus_reference"], test_fixture=test_fixture
        )
        os.link(temp.name, output)
    return dict(path=str(output), **bounds)


async def operator_ready(direction, target):
    print(
        f"{direction} · {target:+.4f} mm · hold stage, then send a blank line",
        file=sys.stderr,
        flush=True,
    )
    line = await asyncio.to_thread(sys.stdin.readline)
    if line not in ("\n", "\r\n"):
        raise ValueError("Survey ended without a stationary-stage trigger")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "config",
        type=Path,
        help="commissioning JSON with the two independent instrument identities",
    )
    p.add_argument(
        "output", type=Path, help="new survey JSON; the SHA-256 receipt goes to stdout"
    )
    p.add_argument(
        "--test-fixture",
        action="store_true",
        help="require fixture sources and mark the output fixture",
    )
    args = p.parse_args()
    cfg = json.loads(args.config.read_text())
    receipt = asyncio.run(
        acquire(cfg, args.output, operator_ready, test_fixture=args.test_fixture)
    )
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
