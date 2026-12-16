"""Cross-instrument evidence in a changing 96-device splitter lab."""
import argparse
import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from bhms import BhmsError
from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import MEASUREMENT_PROMPT, OllamaStep, Review, run_ollama_agent
from bhms.client import SampleRef
from bhms.protocol.types import to_wire
from run_registry_lab import MODEL, PIN
from run_splitter_lab import Splitter, check_answer, lab, mission

HOSTS = ("python", "node")
FAULTS = ("stable", "switch", "input", "restore")


@dataclass
class ChangingSplitter(Splitter):
    revision: int = 0
    fault: str = "stable"
    changes: list = field(default_factory=list)

    def change(self, *, power=None, port=None):
        self.incident = power if power is not None else self.incident
        self.active = port or self.active
        self.revision += 1
        self.changes.append([len(self.trace), self.revision, self.incident, self.active])

    def measured(self, prop, value):
        super().measured(prop, value)
        if self.revision == 0:
            if self.fault == "switch" and prop == "selected_port":
                self.change(port="right" if self.active == "left" else "left")
            if self.fault in ("output", "return") and prop == self.active:
                self.change(power=self.incident // 2)
            if self.fault in ("input", "restore") and prop == "input_power":
                self.change(power=self.incident // 2)
        elif self.revision == 1 and self.fault == "restore" and prop == self.active:
            self.change(power=self.incident * 2)
        elif self.revision == 1 and self.fault == "return" and prop == "input_power":
            self.change(power=self.incident * 2)
        return value

    def attach(self, servers, rng, target):
        super().attach(servers, rng, target)
        selector = servers["switch"].devices[self.ids["switch"].split("/")[1]]

        @selector.property(evidence="simulated", description="Revision of all settings and source power at this station")
        def revision() -> str:
            return self.measured("revision", f"r{self.revision}")


class UnversionedSplitter(ChangingSplitter):
    """No station revision. A measurement requiring one should fail before acquiring anything."""

    def attach(self, servers, rng, target):
        Splitter.attach(self, servers, rng, target)


class LimitedSplitter(UnversionedSplitter):
    """Negative controls. The host has picked a signal that cannot establish stability."""

    def attach(self, servers, rng, target):
        super().attach(servers, rng, target)
        selector = servers["switch"].devices[self.ids["switch"].split("/")[1]]

        @selector.property(evidence="simulated", description="Current settings label, reused on return to a setting")
        def revision() -> str:
            label = self.active if self.fault in ("input", "selector-only") else f"{self.active}/{self.incident}"
            return self.measured("revision", label)


async def plain(client, name):
    """Reproduce the original static-state policy using actual challenged reads."""
    bridge, steps = AgentBridge(client), []

    async def call(tool, **args):
        result = await bridge.call(tool, args)
        assert not result.is_error, result.summary
        steps.append(OllamaStep(tool, args, result))
        return result.data

    try:
        catalog = await call("bhms_find", text=name + " splitter")
        ids = {role: d["deviceId"] for d in catalog["devices"] if name in d["tags"]
               for role in ("switch", "input", "output") if "lab.splitter." + role in d["capabilities"]}
        async def read(role, prop):
            data = await call("bhms_read", device_id=ids[role], property=prop, fresh=True, challenge=role)
            obs = data["observation"]
            assert obs["quality"] == "valid" and obs["challenge"] == role
            return obs
        selector = await read("switch", "selected_port")
        port = selector["value"]
        incoming = await read("input", "input_power")
        power = await read("output", port)
        proposed = f"{port} {power['value'] * 100 / incoming['value']:g}%"
        review = check_answer(name, steps, proposed)
        return {"proposal": proposed, "verdict": review.verdict, "report": review.text,
                "ages": [v["ageMs"] for v in (selector, incoming, power)]}
    finally:
        await bridge.aclose()


def plan(devices, name, port=None):
    """Use only catalog summaries. The host knows the station capability contract."""
    def ref(role, prop):
        device, = [d for d in devices if name in d["tags"] and "lab.splitter." + role in d["capabilities"]]
        return SampleRef(device["deviceId"], prop, device["digest"])

    return ref("switch", "revision"), [
        ref("switch", "selected_port"), ref("input", "input_power"),
        *(ref("output", p) for p in ([port] if port else ["left", "right"])),
    ]


async def capture(client, devices, name, *, port=None, late=False):
    revision, refs = plan(devices, name, port)
    limit = 250 if late else 1000
    try:
        group = await client.read_consistent(revision, refs, max_age_ms=limit, timeout=2)
        if late:
            await asyncio.sleep(0.3)
        readings = group.at_use()
    except BhmsError as exc:
        return dict(error=exc.bhms_code, field=exc.field, retry=exc.retry)
    obs = (group.before, *group.observations, group.after)
    assert all(o.challenge for o in obs) and len({o.challenge for o in obs}) == len(obs)
    return dict(revision=group.before.value, sequence=[group.before.sequence, group.after.sequence],
                sameEpoch=group.before.epoch == group.after.epoch, challenges=len(obs),
                ages=[o.age_ms for o in obs], usedAges=[o.age_ms for o in readings],
                values={r.property: o.value for r, o in zip(refs, readings, strict=True)},
                units={r.property: o.unit for r, o in zip(refs, readings, strict=True)})


async def checked(client, url, token, name, sdk, late):
    if sdk == "python":
        devices = (await client.devices_search(name + " splitter", tag=name)).devices
        return await capture(client, to_wire(devices), name, late=late)
    proc = await asyncio.create_subprocess_exec("node", str(Path(__file__).with_name("capture_splitter.mjs")),
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate(json.dumps(dict(url=url, token=token, name=name, late=late)).encode())
    assert proc.returncode == 0
    return json.loads(out)


def pins(devices, name):
    revision, refs = plan(devices, name)
    return {r.device_id: r.digest for r in (revision, *refs)}


async def model(client, name, seed, arm, approved=None):
    attempts = []

    async def evaluate(steps, proposal):
        prior = check_answer(name, steps, proposal)
        trial = dict(after=len(steps), proposal=proposal, preliminary=prior.verdict)
        attempts.append(trial)
        if prior.verdict != "verified":
            return prior
        # All roles have already been uniquely attributed by check_answer.
        devices = {d["deviceId"]: d for step in steps
                   if step.tool == "bhms_find" and not step.withheld and not step.result.is_error
                   for d in step.result.data["devices"] if name in d["tags"]}
        if approved is not None and pins(devices.values(), name) != approved:
            return Review("abort", "The instruments no longer match the qualified station.")
        port, percent = proposal.lower().split()
        arm()  # external simulation schedule, no ground truth enters the evaluation
        receipt = await capture(client, devices.values(), name, port=port)
        trial["check"] = receipt
        if "error" in receipt:
            return Review("abort", "Could not confirm one stable station state. No percentage reported.")
        values, units = receipt["values"], receipt["units"]
        source, power = values["input_power"], values[port]
        if (values["selected_port"] != port or units["input_power"] != "mW" or units[port] != "mW"
                or source <= 0 or power < 0 or abs(float(percent[:-1]) - 100 * power / source) > 0.005):
            return Review("abort", "Independent measurements disagree with the proposal. No percentage reported.")
        return Review("verified", f"{name} {port} {100 * power / source:g}% ({power:g} mW of {source:g} mW).")

    task = mission(name) + " Return only the port name, a space, and the numeric percentage with a % sign."
    run = await run_ollama_agent(client, task, model=MODEL, digest=PIN, seed=seed, max_steps=16,
                                 system=MEASUREMENT_PROMPT, review_answer=evaluate)
    steps = []
    for step in run.steps:
        data = step.result.data or {}
        log = dict(tool=step.tool, arguments=step.arguments, failed=step.result.is_error)
        if step.tool == "bhms_find":
            log["devices"] = data.get("devices", [])
        if step.tool == "bhms_read":
            log["observations"] = data.get("observations") or {step.arguments.get("property", ""): data.get("observation")}
        steps.append(log)
    return dict(task=task, model=run.model, digest=run.digest, verdict=run.stopped, report=run.final_text,
                requests=run.requests, tokens=run.tokens, attempts=attempts, steps=steps)


async def qualify(client, name, exercise):
    """Verify this simulated bench's known perturbations, separately from model inference."""
    devices = to_wire((await client.devices_search(name + " splitter", tag=name)).devices)
    revision, samples = plan(devices, name)
    states = []
    epochs = set()
    try:
        for step in ("baseline", "half", "restore", "toggle", "restore"):
            exercise(step)
            group = await client.read_consistent(revision, samples, max_age_ms=1000, timeout=2)
            epochs.add(group.before.epoch)
            values = {r.property: o.value for r, o in zip(samples, group.at_use(), strict=True)}
            if any(o.unit != "mW" for o in group.observations[1:]):
                return dict(states=states, reason="units")
            states.append(dict(step=step, revision=group.before.value, sequence=group.before.sequence,
                               end=group.after.sequence, values=values))
    except BhmsError as exc:
        return dict(states=states, reason=exc.bhms_code)
    first, half, restored, toggled, final = [s["values"] for s in states]
    port = first["selected_port"]
    expected_half = {k: (v if k == "selected_port" else v / 2) for k, v in first.items()}
    expected_toggle = {**first, "selected_port": "left" if port == "right" else "right"}
    if (first["input_power"] <= 0 or port not in ("left", "right") or half != expected_half
            or toggled != expected_toggle or restored != first or final != first):
        return dict(states=states, reason="fixture")
    if len(epochs) != 1 or any(b["sequence"] <= a["end"] for a, b in zip(states, states[1:])):
        return dict(states=states, reason="producer")
    if len({s["revision"] for s in states}) != len(states):
        return dict(states=states, reason="unchanged or reused revision")
    return dict(states=states, reason="qualified", approved=pins(devices, name))


async def commissioned(args):
    rows = []
    for gateway in HOSTS:
        approved = None
        for kind, fixture in (("stable", ChangingSplitter), ("missing", UnversionedSplitter),
                              ("uncovered", LimitedSplitter), ("reused", LimitedSplitter), ("replacement", LimitedSplitter)):
            async with lab(gateway, 7, False, station_type=fixture) as (client, _, _, station, stations):
                station.fault = "selector-only" if kind == "uncovered" else "stable"
                power, port = station.incident, station.active

                def exercise(step):
                    # Only the fixture operator controls this simulator. The BHMS principal has read scope.
                    if step == "half":
                        station.change(power=power // 2)
                    elif step == "toggle":
                        station.change(port="left" if port == "right" else "right")
                    elif step == "restore":
                        station.change(port=port, power=power)

                if kind == "replacement":
                    assert approved
                    qualification = dict(states=[], reason="prior qualification", approved=approved)
                else:
                    qualification = await qualify(client, station.name, exercise)
                    if kind == "stable":
                        approved = qualification.get("approved")
                current = pins(to_wire((await client.devices_search(station.name + " splitter", tag=station.name)).devices),
                               station.name)
                start = len(station.trace)
                if current != qualification.get("approved"):
                    result = dict(verdict="refused", requests=0)
                else:
                    result = await model(client, station.name, 7, lambda: None, current)
                rows.append(dict(gateway=gateway, station=station.name, fault=kind, current=current,
                                 qualification=qualification, changes=station.changes, trace=station.trace,
                                 start=start, other={s.name: s.trace for s in stations if s is not station and s.trace},
                                 **result))
                print(gateway, kind, qualification["reason"], result["verdict"], flush=True)
                args.output.write_text(json.dumps(rows, indent=2) + "\n")


async def main(args):
    if args.mode == "commissioned":
        return await commissioned(args)
    rows = []
    for gateway in HOSTS:
        for sdk in (HOSTS if args.mode in ("checked", "limits") else ["python"]):
            faults = FAULTS
            if args.mode == "checked":
                faults += ("invalid", "late")
            if args.mode == "limits":
                faults = ("missing", "uncovered", "reused")
            if args.mode == "model":
                faults += ("prior-input", "prior-switch", "prior-restore", "prior-output", "prior-return")
            for fault in faults:
                fixture = {"missing": UnversionedSplitter, "uncovered": LimitedSplitter, "reused": LimitedSplitter}
                async with lab(gateway, 7, False, station_type=fixture.get(fault, ChangingSplitter)) as (client, url, token, station, stations):
                    def arm():
                        schedule = {"uncovered": "input", "reused": "restore"}
                        station.fault = schedule.get(fault, fault.removeprefix("prior-"))
                        station.invalid = fault == "invalid"

                    if args.mode != "model" or fault.startswith("prior-"):
                        arm()
                    if args.mode == "plain":
                        result = await plain(client, station.name)
                    elif args.mode in ("checked", "limits"):
                        result = await checked(client, url, token, station.name, sdk, fault == "late")
                    else:
                        result = await model(client, station.name, 7, arm)
                    other = {s.name: s.trace for s in stations if s is not station and s.trace}
                    rows.append(dict(gateway=gateway, sdk=sdk, station=station.name, fault=fault, changes=station.changes,
                                     trace=station.trace, other=other, **result))
                    print(gateway, sdk, fault, result.get("verdict"), result.get("report"),
                          result.get("error"), result.get("field"), result.get("values"), flush=True)
                args.output.write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=("plain", "checked", "model", "limits", "commissioned"), default="plain")
    asyncio.run(main(parser.parse_args()))
