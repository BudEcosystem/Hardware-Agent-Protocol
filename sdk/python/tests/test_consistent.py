"""Cross-device measurement without consuming a transactional read or blending states."""
from dataclasses import replace

import pytest

from bhms import BhmsError, DeviceServer
from bhms.client import Client, SampleRef, consistent
from bhms.protocol.version import V0_2
from bhms.testing.memory import connect_in_process


@pytest.fixture
async def bench(tmp_path):
    server = DeviceServer("bench", state_dir=tmp_path, programs=False)
    trace = []
    selector = server.device("selector")
    meter = server.device("meter")

    @selector.property(evidence="simulated")
    def revision() -> str:
        trace.append("revision")
        return "v1"

    @meter.property(evidence="simulated", unit="mW")
    def power() -> float:
        trace.append("power")
        return 72

    @meter.property(evidence="simulated", unit="1", read_effect="transaction")
    def fifo() -> int:
        trace.append("fifo")
        return 1

    async with server, await Client.from_transport(await connect_in_process(server.rpc)) as client:
        pins = {d.device_id: d.digest for d in (await client.devices_list()).devices}
        yield client, SampleRef("selector", "revision", pins["selector"]), SampleRef("meter", "power", pins["meter"]), trace


async def test_consistent_at_use_includes_all_waits_and_preserves_evidence(bench, monkeypatch):
    client, revision, power, trace = bench
    clock = 0

    async def read(*args, **kwargs):
        nonlocal clock
        result = await original(*args, **kwargs)
        clock += 3_000_001
        result.observation.age_ms = 1
        return result

    original = client.properties_read
    monkeypatch.setattr(client, "properties_read", read)
    monkeypatch.setattr(consistent, "monotonic_ns", lambda: clock)
    group = await client.read_consistent(revision, [power], max_age_ms=20)
    assert trace == ["revision", "power", "revision"]
    assert group.samples == (power,) and group.revision == revision
    obs = [group.before, *group.observations, group.after]
    assert [o.value for o in obs] == ["v1", 72, "v1"]
    assert [o.age_ms for o in obs] == [11, 8, 5]
    assert group.before.epoch == group.after.epoch and group.before.sequence < group.after.sequence
    assert len({o.challenge for o in obs if o.challenge}) == 3
    clock += 9_000_000
    assert group.at_use()[0].age_ms == 17
    assert group.observations[0].age_ms == 8
    clock += 1
    with pytest.raises(BhmsError) as err:
        group.at_use()
    assert err.value.field == "maxAgeMs"


@pytest.mark.parametrize("fault", ["revision", "epoch", "sequence", "blank", "unit", "evidence", "value", "age",
                                    "quality", "challenge", "delayed", "postflight", "digest"])
async def test_inconsistent_group_is_discarded_once(bench, monkeypatch, fault):
    client, revision, power, trace = bench
    original, describe = client.properties_read, client.devices_describe
    clock = 0

    async def read(*args, **kwargs):
        nonlocal clock
        result = await original(*args, **kwargs)
        obs = result.observation
        if len(trace) == 3:
            if fault == "revision":
                obs.value = "v2"
            if fault == "epoch":
                obs.epoch += "-reboot"
            if fault == "sequence":
                obs.sequence = 0
        if len(trace) == 1 and fault == "blank":
            obs.value = " "
        if len(trace) == 2:
            if fault == "delayed":
                clock += 1_000_000_001
            for key, value in {"unit": "W", "evidence": "commanded", "value": "72", "age_ms": None,
                               "quality": "stale", "challenge": None}.items():
                if key == fault or (key == "age_ms" and fault == "age"):
                    setattr(obs, key, value)
        return result

    async def describe_again(*args, **kwargs):
        nonlocal clock
        result = await describe(*args, **kwargs)
        if trace and args[0] == "meter":
            if fault == "postflight":
                clock += 1_000_000_001
            if fault == "digest":
                result.description.digest = "sha256:" + "0" * 64
        return result

    monkeypatch.setattr(client, "properties_read", read)
    monkeypatch.setattr(client, "devices_describe", describe_again)
    monkeypatch.setattr(consistent, "monotonic_ns", lambda: clock)
    with pytest.raises(BhmsError) as err:
        await client.read_consistent(revision, [power], max_age_ms=1000)
    assert (err.value.bhms_code, err.value.retry) == ("STALE", "never")
    assert trace == ["revision", "power", "revision"][:len(trace)] and trace
    if fault == "delayed":
        assert trace == ["revision", "power"]


async def test_whole_plan_admitted_before_first_acquisition(bench):
    client, revision, power, trace = bench
    other = replace(power, property="fifo")
    changed = replace(other, digest="sha256:" + "a" * 64)
    for samples, age, code in [([], 100, "INVALID_ARGUMENT"), ([power], True, "INVALID_ARGUMENT"),
                               ([power], -1, "INVALID_ARGUMENT"), ([power, revision], 100, "INVALID_ARGUMENT"),
                               ([power, changed], 100, "INVALID_ARGUMENT"), ([power, other], 100, "UNSUPPORTED"),
                               ([replace(power, property="absent")], 100, "UNSUPPORTED")]:
        with pytest.raises(BhmsError) as err:
            await client.read_consistent(revision, samples, max_age_ms=age)
        assert err.value.bhms_code == code
    client.version = V0_2
    with pytest.raises(BhmsError) as err:
        await client.read_consistent(revision, [power], max_age_ms=100)
    assert err.value.bhms_code == "UNSUPPORTED_VERSION"
    assert not trace


async def test_mismatched_description_body_raises_a_protocol_error_without_acquisition(bench, monkeypatch):
    client, revision, power, trace = bench
    request = client.session.request

    async def changed(method, *args, **kwargs):
        response = await request(method, *args, **kwargs)
        if method == "devices/describe":
            response["description"]["name"] = "changed since digest"
        return response

    monkeypatch.setattr(client.session, "request", changed)
    with pytest.raises(BhmsError) as err:
        await client.read_consistent(revision, [power], max_age_ms=1000)
    assert err.value.bhms_code == "INTERNAL" and err.value.field == "digest"
    assert not trace
