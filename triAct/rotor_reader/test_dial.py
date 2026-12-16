"""Instrument-side commissioning, live BHMS round trip and at-use checks."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import secrets

import pytest
from bhms.client import Client
from triAct.rotor_reader.dial import DialReader, build_server, require_fresh_dial, verify_dial_registration
from triAct.rotor_reader.fixture import fixture_dial_profile, native_reader
from triAct.rotor_reader.reader import LSB, WitnessError


def test_commissioning_record():
    cal = fixture_dial_profile("AX01")
    rows = [
        dict(
            station_deg=a,
            gauge_deg=a,
            approach=d,
            bottom_raw=round((11.25 + a) / LSB) % 4096,
            top_raw=round((22.5 - a) / LSB) % 4096,
        )
        for a in range(-70, 71, 5)
        for d in ("CW", "CCW")
    ]
    record = dict(
        cal.binding(),
        calibration_id=cal.calibration_id,
        schema="triact.dial-registration/1",
        gauge_id="test gauge",
        knob_witness_id="test target",
        operating_envelope="test only",
        held_out_run_id="test points",
        shared_bound_deg=0.06,
        observations=rows,
    )

    def check(data):
        raw = json.dumps(data).encode()
        profile = replace(
            cal,
            evidence="physical",
            gauge_record_sha256=hashlib.sha256(raw).hexdigest(),
        )
        verify_dial_registration(profile, raw)
        return profile, raw

    profile, raw = check(record)
    with pytest.raises(WitnessError):
        verify_dial_registration(profile, raw + b" ")
    for changes in (
        dict(observations=rows[:-1]),
        dict(axis="AX03"),
        dict(shared_bound_deg=0.9),
        dict(observations=[dict(rows[0], top_raw=99), *rows[1:]]),
    ):
        with pytest.raises(WitnessError):
            check(dict(record, **changes))


def test_dial_service_and_interval_replay(tmp_path):
    async def run():
        cal = fixture_dial_profile("AX03")
        coord = 0
        with native_reader(
            tmp_path,
            lambda: coord,
            axis=cal.axis,
            pod_uid=cal.pod_uid,
            profile=cal,
            reader_type=DialReader,
        ) as reader:
            url = "unix:" + str(tmp_path / "dial.sock")
            server = await build_server(reader, tmp_path).listen(url)
            c = await Client.connect(url, strict=True)
            last_seq = 0
            try:
                for coord in (-65, -1.125, -0.1, 0, 0.1, 1.125, 65, 70):
                    nonce = secrets.token_hex(16)
                    op = (
                        await c.actions_invoke(
                            "dial-angle",
                            "observe_dial",
                            {"challenge": nonce},
                            operation_key=nonce,
                            wait_ms=600,
                        )
                    ).operation
                    while not op.settled:
                        op = (await c.operations_wait(op.operation_id, 600)).operation
                    if coord == 70:
                        assert op.state == "failed"
                        continue
                    assert op.state == "completed", op.error
                    row = op.result
                    args = dict(
                        challenge=nonce,
                        calibration=cal,
                        service_epoch=reader.service_epoch,
                        reader_boot=reader.boot,
                        after_sequence=last_seq,
                    )
                    require_fresh_dial(row, **args)
                    assert (
                        abs(row["dial_deg"] - coord) <= row["error_deg"]
                        and "phase_index" not in row
                    )
                    last_seq = row["sequence"]
                    for change in (
                        dict(after_sequence=last_seq),
                        dict(now_ns=row["valid_until_monotonic_ns"] + 1),
                        dict(reader_boot="0" * 16),
                        dict(service_epoch="a" * 32),
                        dict(challenge="0" * 32),
                        dict(calibration=fixture_dial_profile("AX04")),
                    ):
                        with pytest.raises(WitnessError):
                            require_fresh_dial(row, **(args | change))
                    for field, value in (
                        ("schema", "triact.rotor-phase/1"),
                        ("dial_deg", coord + 1),
                        ("head_uid", "f" * 12),
                    ):
                        with pytest.raises(WitnessError):
                            require_fresh_dial(dict(row, **{field: value}), **args)
                    fake = deepcopy(row)
                    fake["samples"][0]["raw"] ^= 64
                    with pytest.raises(WitnessError):
                        require_fresh_dial(fake, **args)
            finally:
                await c.close()
                await server.close()

    asyncio.run(run())
