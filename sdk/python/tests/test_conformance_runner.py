"""The conformance runner against the Python reference targets, its report format, the CLI and every broken fixture."""

from __future__ import annotations

import asyncio
import json
import shlex
import sys

import pytest
from typer.testing import CliRunner

from bhms.cli.main import app
from bhms.conformance import coverage, requirements
from bhms.conformance.core import REGISTRY, CheckResult, Status
from bhms.conformance.runner import RunOptions, run
from bhms.testing.broken_devices import DEFECTS


_REPORT = None


async def test_stdio_cannot_support_an_http_or_websocket_claim_or_relabel_a_fixture():
    report = await run(RunOptions(target="conformance-device", profiles=("http", "ws"),
                                  physical=True, commit="fixture-build", seed=7))
    assert not report.fatal and report.meta["devices"] == "simulated"
    assert report.meta["transport"] == "stdio" and len(report.rows) == 7
    assert all(r.status is Status.NOT_APPLICABLE and "tested stdio" in r.reason for r in report.rows)
    assert all(not c["claimable"] and not c["automatedMustPassed"] for c in report.claims.values())
    conflict = await run(RunOptions(target="conformance-device", simulated=True, physical=True))
    assert conflict.exit_code == 2 and "cannot be combined" in conflict.fatal


async def test_standalone_ws_requires_actual_checks_build_and_complete_evidence():
    from bhms.conformance.runner import Report

    report = await run(RunOptions(target="conformance-device:ws", profiles=("ws",), seed=0, commit="fixture-build"))
    assert not report.fatal and report.exit_code == 0
    assert {row.id for row in report.rows} == {"BHMS-TRN-030", "BHMS-TRN-031", "BHMS-TRN-032"}
    assert {r.id for r in report.rows if r.status is Status.PASSED} == {"BHMS-TRN-030", "BHMS-TRN-032"}
    assert report.claims["ws"]["claimable"], report.to_json()
    for key, value, field in (("devices", "unknown", "devices"), ("seed", None, "seed"),
                              ("implementation", {**report.meta["implementation"], "commit": "unknown"}, "implementation.commit")):
        claim = Report({**report.meta, key: value}, report.checks, report.rows).claims["ws"]
        assert claim["automatedMustPassed"] and not claim["claimable"] and claim["missingEvidence"] == [field]
    for partial in (report.rows[:-1], [*report.rows, report.rows[0]]):
        claim = Report(report.meta, report.checks, partial).claims["ws"]
        assert not claim["claimable"] and not claim["completeIndex"]


@pytest.mark.parametrize("combined", [False, True])
async def test_reproduction_command_records_seed_and_flags_without_bearer(tmp_path, combined):
    from bhms.conformance.runner import _reproduction_command

    destination = tmp_path / "with space.json"
    token = "fixture-only-bearer-marker"
    secret = [f"--token={token}"] if combined else ["--token", token]
    args = ["conformance", "conformance-device", "--only", "lifecycle.nan-tokens", "--strict",
            "--allow-unproven", "--commit", "local build", "--json", str(destination), *secret]
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "bhms", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, stderr = await asyncio.wait_for(process.communicate(), 60)
    assert process.returncode == 0, stderr
    content = destination.read_bytes()
    assert token.encode() not in content + stdout + stderr
    meta = json.loads(content)["conformance"]
    command = shlex.split(meta["command"])
    assert command[:3] == ["bhms", "conformance", "conformance-device"]
    assert "--token" not in command and "--json" not in command and "--strict" in command
    assert meta["credentialEnvironment"] == "BHMS_TOKEN"
    for option, expected in (("--seed", str(meta["seed"])), ("--commit", "local build"),
                             ("--only", "lifecycle.nan-tokens"), ("--profile", "core")):
        assert command[command.index(option) + 1] == expected
    custom = RunOptions("conformance-device", argv=("bhms", "conformance", *args), token=token)
    assert token not in _reproduction_command(custom, 77)


async def reference():
    """One full core-profile run against the conformance device over stdio, shared by the report tests."""
    global _REPORT
    if _REPORT is None:
        import bhms.conformance.checks  # noqa: F401

        _REPORT = await run(RunOptions(target="conformance-device", seed=7, strict=True))
    return _REPORT


async def invoke(*args, env=None):
    """One CLI command in a thread of its own (its asyncio.run must not meet the loop of the test)."""
    return await asyncio.to_thread(lambda: CliRunner().invoke(app, list(args), env=env, catch_exceptions=False))


@pytest.mark.timeout(900)
async def test_python_reference_server_passes_every_core_check():
    reference_report = await reference()
    failed = [(c.name, c.message) for c in reference_report.checks if c.status is Status.FAILED]
    assert failed == []
    assert not reference_report.must_failed
    # All automated MUST checks pass. Core inspections still need independent evidence.
    assert reference_report.exit_code == 0 and not reference_report.unproven_must
    assert all(claim["automatedMustPassed"] for claim in reference_report.claims.values())
    assert not any(claim["claimable"] for claim in reference_report.claims.values())
    assert "core" in reference_report.claims["registry"]["blockedBy"]
    assert set(reference_report.claims) == {"core", "leases", "events", "programs", "registry"}
    assert reference_report.meta["authority"].startswith("single-principal") and reference_report.meta["reportKind"] == "conformance"
    passed = [c for c in reference_report.checks if c.status is Status.PASSED]
    assert len(passed) >= 70
    skipped = [c.name for c in reference_report.checks if c.status is Status.SKIPPED]
    # a stdio conformance device offers faults, restart and a state directory; only the multi-principal checks need the gateway fixture
    assert skipped == []  # nothing the reference device offers is left unrun
    assert {r.status for r in reference_report.rows} <= {Status.PASSED, Status.SKIPPED, Status.NOT_APPLICABLE}
    assert not any(r.status is Status.FAILED for r in reference_report.rows)


async def test_report_states_what_bhms_cnf_001_to_005_require():
    report = (await reference()).to_json()
    meta = report["conformance"]
    assert meta["protocolVersion"] == "2027-01-15"                                   # CNF-001
    assert {"core", "leases", "events", "programs", "registry"} <= set(meta["profiles"])
    assert meta["transport"] == "stdio" and meta["implementation"]["name"] == "conformance-device"
    assert meta["schemaDigest"].startswith("sha256:") and meta["seed"] == 7        # CNF-003
    assert meta["command"] and meta["devices"] == "simulated"                       # CNF-003, CNF-005
    claimed = set(meta["profiles"])
    wanted = {row["id"] for row in requirements.load() if row["profile"] in claimed}
    assert {r["id"] for r in report["requirements"]} == wanted                       # CNF-002: one row per requirement
    assert {r["status"] for r in report["requirements"]} <= {"passed", "failed", "skipped", "not-applicable"}
    for row in report["requirements"]:
        if row["status"] in ("skipped", "not-applicable"):
            assert row["reason"], row["id"]                                          # a skipped row says why
    assert report["formatVersion"] == 1 and report["exitCode"] == 0 and report["summary"]["mustFailed"] == 0
    assert report["summary"]["mustUnproven"] == 0 and report["claims"]["core"]["automatedMustPassed"]
    assert not report["claims"]["core"]["claimable"] and meta["reportKind"] == "conformance"


def test_every_core_must_is_covered_or_has_a_recorded_reason():
    import bhms.conformance.checks  # noqa: F401

    covered = coverage.covering()
    for row in requirements.load():
        if row["profile"] == "core" and row["level"] == "MUST":
            assert row["id"] in covered or row["id"] in coverage.EXEMPT, row["id"]
    for rid, (kind, reason) in coverage.EXEMPT.items():
        assert rid not in covered, f"{rid} has a check; remove its exemption"
        assert kind in {"inspection", "not-yet-testable", "not-applicable"} and reason
    for spec in REGISTRY:
        assert set(spec.ids) <= {r["id"] for r in requirements.load()}, spec.name
    assert len({s.name for s in REGISTRY}) == len(REGISTRY)


def test_measured_compact_check_cannot_replace_inspection_or_hide_a_contradiction():
    import bhms.conformance.checks  # noqa: F401

    rid = "BHMS-CMP-036"
    name = "compact.gateway-measured-effect"
    assert rid not in coverage.EXEMPT
    assert any(s.name == name and s.ids == (rid,) for s in REGISTRY)

    def row(status):
        result = CheckResult(name, status, (rid,), "compact", True, message="sensor disagreed")
        return next(r for r in coverage.rows([result], ["compact"], {}) if r.id == rid)

    passed = row(Status.PASSED)
    assert passed.status is Status.SKIPPED and passed.reason.startswith("inspection:")
    assert passed.checks == (name,) and not passed.unproven
    failed = row(Status.FAILED)
    assert failed.status is Status.FAILED and failed.checks == (name,) and failed.reason == "sensor disagreed"
    assert row(Status.SKIPPED).unproven


def test_inspection_exemptions_match_the_index_so_nothing_is_silently_downgraded():
    index = requirements.by_id()
    for rid, (kind, _) in coverage.EXEMPT.items():
        if kind == "inspection":
            assert index[rid]["method"] == "inspection", f"{rid} is exempt as inspection but the index says {index[rid]['method']}"
        assert kind != "not-applicable" or rid == "BHMS-EVT-013"  # the one row that v0.1 cannot exercise (read is one global scope)


async def test_cli_runs_one_check_and_writes_the_json_report(tmp_path):
    out = tmp_path / "report.json"
    result = await invoke("conformance", "conformance-device", "--only", "lifecycle.nan-tokens", "--json", str(out), "--seed", "3", "--allow-unproven",
                          env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    report = json.loads(out.read_text())
    assert [c["check"] for c in report["checks"] if c["status"] == "passed"][:1] == ["lifecycle.nan-tokens"]
    assert "lifecycle.nan-tokens" in result.output and "passed" in result.output


async def test_json_to_stdout_is_parseable_and_the_table_goes_to_stderr():
    result = await invoke("conformance", "conformance-device", "--only", "lifecycle.nan-tokens", "--json", "-", "--seed", "3",
                          env={"COLUMNS": "200"})
    report = json.loads(result.stdout)
    assert report["formatVersion"] == 1 and report["conformance"]["seed"] == 3 and report["claims"]
    assert "lifecycle.nan-tokens" in result.stderr and result.exit_code == 3  # one check run: the claim is unsupported


async def test_cli_exit_status_two_for_an_unreachable_target_and_a_bad_profile(tmp_path):
    result = await invoke("conformance", f"unix:{tmp_path}/nothing.sock")
    assert result.exit_code == 2 and "cannot reach" in result.output
    result = await invoke("conformance", "conformance-device", "--profile", "nonsense")
    assert result.exit_code == 2
    result = await invoke("conformance", "--coverage", "--profile", "core")
    assert result.exit_code == 0 and "BHMS-LIF-001" in result.output and "UNCOVERED" not in result.output


async def test_cli_exit_status_one_when_a_must_fails():
    command = f"stdio:{sys.executable} -m bhms.testing.broken_devices batch-accepted"
    result = await invoke("conformance", command, "--only", "transport.batch-rejected", env={"COLUMNS": "200"})
    assert result.exit_code == 1 and "FAILED BHMS-TRN-002" in result.output


async def test_every_broken_server_fails_the_expected_checks():
    """Each deliberately broken server, run against its own checks (plus those that drive observer defects), fails exactly them."""
    import bhms.conformance.checks  # noqa: F401

    assert len(DEFECTS) >= 20

    async def one(name: str):
        defect = DEFECTS[name]
        only = tuple(c for c in (*defect.checks, *defect.drive) if c != "observers.all-traffic")
        target = f"stdio:{sys.executable} -m bhms.testing.broken_devices {name}"
        return name, await run(RunOptions(target=target, only=only or ("none",), seed=5))

    for name, report in await asyncio.gather(*(one(n) for n in DEFECTS)):
        defect = DEFECTS[name]
        failed_checks = {c.name for c in report.checks if c.status is Status.FAILED}
        failed_rows = {r.id for r in report.rows if r.status is Status.FAILED}
        assert failed_checks == set(defect.checks), f"{name}: failed {sorted(failed_checks)}"
        assert set(defect.requirements) <= failed_rows, f"{name}: rows {sorted(failed_rows)}"
        assert report.exit_code == 1, name


@pytest.mark.slow
@pytest.mark.timeout(1800)
async def test_every_broken_server_fails_exactly_the_expected_checks_in_the_full_set():
    """Slow (about 5 minutes): every defect against the FULL applicable check set fails exactly ``Defect.full``.
    Run it with ``python3 -m pytest -m slow`` (nightly), not in the default suite."""
    import bhms.conformance.checks  # noqa: F401

    slots = asyncio.Semaphore(6)

    async def one(name: str):
        async with slots:
            return name, await run(RunOptions(target=f"stdio:{sys.executable} -m bhms.testing.broken_devices {name}", seed=5))

    mismatches = []
    for name, report in await asyncio.gather(*(one(n) for n in DEFECTS)):
        defect = DEFECTS[name]
        failed_checks = {c.name for c in report.checks if c.status is Status.FAILED}
        missing = set(defect.requirements) - {r.id for r in report.rows if r.status is Status.FAILED}
        if failed_checks != set(defect.full) or missing or report.exit_code != 1:
            details = {c.name: c.message[:200] for c in report.checks if c.name in failed_checks - set(defect.full)}
            mismatches.append(f"{name}: missing checks={sorted(set(defect.full) - failed_checks)}, "
                              f"additional failures={details}, missed requirements={sorted(missing)}, exit={report.exit_code}")
    assert not mismatches, "\n".join(mismatches)


async def test_a_multi_principal_target_is_reported_as_multi_principal():
    """``capabilities.authority`` is an empty object: its presence, not its truth value, says a scope policy is enforced."""
    import io

    from rich.console import Console

    from bhms.conformance.runner import render

    report = await run(RunOptions(target="conformance-device:principals", only=("none",), seed=5))
    assert not report.fatal, report.fatal
    assert report.meta["authority"] == "multi-principal: a scope policy is enforced"
    assert report.to_json()["conformance"]["authority"].startswith("multi-principal")
    out = io.StringIO()
    render(report, console=Console(file=out, width=200, highlight=False))
    assert "authority: multi-principal" in out.getvalue() and "single-principal" not in out.getvalue()


def test_device_command_replaces_the_command_of_every_conformance_device_fixture():
    from bhms.conformance.targets import TargetError, resolve

    base = ["node", "/opt/dev.js"]
    for flavour in ("stdio", "ws", "unix", "principals"):
        target = resolve(f"conformance-device:{flavour}", device_command="node /opt/dev.js")
        assert target.command[:2] == base and "bhms.testing.conformance_device" not in " ".join(target.command), flavour
        if target.extra_command:
            assert target.extra_command[:2] == base
    default = resolve("conformance-device")
    assert default.command[1:3] == ["-m", "bhms.testing.conformance_device"]
    with pytest.raises(TargetError, match="conformance-device fixtures only"):
        resolve("gateway", device_command="node x.js")
    with pytest.raises(TargetError, match="empty"):
        resolve("conformance-device", device_command="  ")


async def test_a_device_command_with_relative_paths_runs_from_the_callers_directory(tmp_path, monkeypatch):
    """Task 14: `--device-command "node dist/src/testing/conformanceDevice.js"`, as the TypeScript README writes it, failed
    with "cannot reach conformance-device: connection closed": the runner starts the device in its own workspace."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "device.py").write_text("import runpy\nrunpy.run_module('bhms.testing.conformance_device', "
                                                 "run_name='__main__', alter_sys=True)\n")
    (tmp_path / "broken.py").write_text("import sys\nprint('the device needs a licence file', file=sys.stderr)\n"
                                        "sys.exit(1)\n")
    monkeypatch.chdir(tmp_path)
    from bhms.conformance.targets import resolve

    assert resolve("conformance-device", device_command="python3 bin/device.py --x").command[:3] == [
        "python3", str(tmp_path / "bin" / "device.py"), "--x"]
    assert resolve("conformance-device", device_command="node dev.js").command[:2] == ["node", "dev.js"]  # not a file here
    ran = await invoke("conformance", "conformance-device", "--device-command", f"{sys.executable} bin/device.py", "--only",
                       "lifecycle.nan-tokens", "--allow-unproven", env={"COLUMNS": "200"})
    assert ran.exit_code == 0, ran.output
    broken = await invoke("conformance", "conformance-device", "--device-command", f"{sys.executable} broken.py",
                          env={"COLUMNS": "200"})
    assert broken.exit_code == 2 and "the device needs a licence file" in broken.output, broken.output


async def test_a_durable_server_script_passes_the_fresh_connection_check(tmp_path):
    """Task 14: against `bhms conformance server.py` (a durable server), BHMS-LIF-030 failed with "the server closed the
    connection": the second stdio process found the first one's journal locked and exited. Further processes now get a
    state directory of their own, which the runner removes afterwards."""
    script = tmp_path / "server.py"
    script.write_text("from bhms import DeviceServer\nsrv = DeviceServer('durable-script')\nsrv.device('d-1')\n"
                      "srv.run()\n")
    out = tmp_path / "report.json"
    result = await invoke("conformance", str(script), "--only", "lifecycle.stateless-connection", "--allow-unproven",
                          "--json", str(out), env={"COLUMNS": "200", "BHMS_STATE_DIR": str(tmp_path / "state")})
    assert result.exit_code == 0, result.output
    checks = {c["check"]: c["status"] for c in json.loads(out.read_text())["checks"]}
    assert checks["lifecycle.stateless-connection"] == "passed"
    assert (tmp_path / "state" / "durable-script.sqlite3").exists()  # the first process used the script's own state


async def test_cli_device_command_launches_the_given_device_with_the_runners_fixtures(tmp_path):
    out = tmp_path / "report.json"
    command = f"{sys.executable} -m bhms.testing.conformance_device"  # any implementation's device goes here
    result = await invoke("conformance", "conformance-device", "--device-command", command, "--only", "lifecycle.nan-tokens", "--json", str(out),
                          "--seed", "3", "--allow-unproven", "--simulated", env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    meta = json.loads(out.read_text())["conformance"]
    assert meta["devices"] == "simulated" and "--simulated" in meta["command"]
    assert "lifecycle.nan-tokens" in [c["check"] for c in json.loads(out.read_text())["checks"] if c["status"] == "passed"]
    refused = await invoke("conformance", "gateway", "--device-command", command, "--json", "-", env={"COLUMNS": "200"})
    assert refused.exit_code == 2, refused.output


async def test_gateway_command_uses_fixture_config_and_independent_simulators(tmp_path, monkeypatch):
    from bhms.conformance.targets import TargetError, resolve

    monkeypatch.chdir(tmp_path)
    launch = tmp_path / "fixture.mjs"
    launch.touch()
    for flavour in ("ws", "http", "stdio"):
        target = resolve(f"gateway:{flavour}", gateway_command="node fixture.mjs")
        try:
            assert target.command == ["node", str(launch), str(target.config_path)]
            assert target.config_path.exists()
            assert set(target.upstreams) == {"u0", "u1"}
            assert all("bhms.testing.conformance_device" in up.command for up in target.upstreams.values())
            if flavour == "stdio":
                assert target.extra_command[:2] == ["node", str(launch)]
                assert target.extra_command[-1] != target.command[-1]
        finally:
            await target.aclose()
    with pytest.raises(TargetError, match="gateway fixtures only"):
        resolve("conformance-device", gateway_command="node fixture.mjs")
    with pytest.raises(TargetError, match="empty"):
        resolve("gateway", gateway_command=" ")


@pytest.mark.parametrize("too_fast", [False, True])
async def test_subscription_rate_is_measured_over_actual_delivery_time(monkeypatch, too_fast):
    """A delayed read extends the window. A peer ignoring the requested rate must still fail."""
    from bhms.conformance.context import Context
    from bhms.conformance.wire import Wire

    name = "observations.subscription-delivery"
    read, listen = Context.read, Wire.listen
    delay = False

    async def subscribe(wire, notifications, **kw):
        nonlocal delay
        delay = True
        if too_fast:
            # Emulate a server honoring only its own 20 ms limit.
            notifications = {"observations": [{**sub, "minIntervalMs": 20} for sub in notifications["observations"]]}
        return await listen(wire, notifications, **kw)

    async def delayed(context, device, prop, **members):
        nonlocal delay
        result = await read(context, device, prop, **members)
        if delay and prop == "position":
            delay = False
            await asyncio.sleep(1.65)
        return result

    monkeypatch.setattr(Wire, "listen", subscribe)
    monkeypatch.setattr(Context, "read", delayed)
    report = await run(RunOptions(target="conformance-device", only=(name,), strict=True, seed=7))
    [check] = [c for c in report.checks if c.name == name]
    assert check.status is (Status.FAILED if too_fast else Status.PASSED), check.message
    if too_fast:
        assert "position notifications" in check.message


async def test_subscription_check_detects_even_a_single_unrequested_fifo_read(monkeypatch):
    from bhms.conformance.wire import Wire

    name = "observations.subscription-delivery"
    listen = Wire.listen

    async def consume_at_subscribe(wire, notifications, **kwargs):
        # Model one unintended FIFO pop on the single-principal simulator.
        stream, ack = await listen(wire, notifications, **kwargs)
        fifo = next(o for o in notifications["observations"] if o["property"] == "fifo")
        axis = fifo["deviceId"]
        acquired = await wire.request("leases/acquire", {"resources": [f"{axis}/motion"], "ttlMs": 30000})
        try:
            response = await wire.request("properties/read", {"deviceId": axis, "property": "fifo", "fresh": True})
            assert response.result["observation"]["value"] > 0
        finally:
            await wire.request("leases/release", {"leaseId": acquired.result["lease"]["leaseId"]})
        return stream, ack

    monkeypatch.setattr(Wire, "listen", consume_at_subscribe)
    report = await run(RunOptions(target="conformance-device", only=(name,), strict=True, seed=7))
    [check] = [c for c in report.checks if c.name == name]
    assert check.status == Status.FAILED and "FIFO" in check.message, check
