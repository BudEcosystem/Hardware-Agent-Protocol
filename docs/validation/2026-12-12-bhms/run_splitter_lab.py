"""Discover a previously unseen optical splitter across a large simulator. No program or task coach."""
import argparse
import asyncio
import json
import math
import random
import re
import secrets
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import MEASUREMENT_PROMPT, SYSTEM_PROMPT, Review, run_ollama_agent
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.runtime.authority import token_digest
from bhms.server import DeviceServer
from bhms.server.context import Reading
from node_bridge import NodeBridge
from run_registry_lab import MODEL, PIN, node_gateway

NAMES = "Acorn Alder Almond Aspen Beech Cedar Cherry Chestnut Cypress Ebony Elm Fir Hazel Holly Ironwood Juniper Linden Maple Oak Olive Pine Plum Redwood Spruce Sycamore Teak Walnut Willow Yew Amber Indigo Orchid".split()
GROUPS = ("input", "output", "switch")
CATALOG = "io.bhms/catalog.v1"


@dataclass
class Splitter:
    name: str
    active: str
    incident: int
    share: int
    invalid: bool = False
    ids: dict = field(default_factory=dict)
    trace: list = field(default_factory=list)

    def measured(self, prop, value):
        self.trace.append([prop, value])
        return value

    def attach(self, servers, rng, target):
        def device(group, title):
            uid = ("z" if target else "s") + str(rng.randrange(1000000, 9999999))
            self.ids[group] = group + "/" + uid
            dev = servers[group].device(uid, name=f"{self.name} splitter {title}", tags=[self.name],
                                        capabilities=[f"lab.splitter.{group}"], resources=[uid])
            dev.report_alive()
            return dev

        measured = self.measured

        @device("switch", "port selector").property(evidence="simulated", description="Currently selected output port")
        def selected_port() -> str:
            return measured("selected_port", self.active)

        @device("input", "input power meter").property(unit="mW", evidence="simulated", description="Incident power")
        def input_power() -> float:
            if self.invalid:
                self.trace.append(["input_power", None])
                return Reading(None, quality="invalid")
            return measured("input_power", self.incident)

        meter = device("output", "output power meter")

        @meter.property(unit="mW", evidence="simulated", description="Measured power at left port")
        def left() -> float:
            return measured("left", self.incident * self.share / 100)

        @meter.property(unit="mW", evidence="simulated", description="Measured power at right port")
        def right() -> float:
            return measured("right", self.incident * (100 - self.share) / 100)


@asynccontextmanager
async def lab(kind, seed, list_only, *, station_type=Splitter, programs=False):
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="bhms-polar-", dir="/tmp") as directory:
        root = Path(directory)
        async with AsyncExitStack() as stack:
            servers = {n: DeviceServer(n, policy=gateway_policy(), state_dir=root / n, programs=False) for n in GROUPS}
            target = rng.choice(NAMES)
            stations = [station_type(n, rng.choice(["left", "right"]), rng.randrange(2, 12) * 20, rng.choice([25, 35, 60, 80]))
                        for n in NAMES]
            for station in stations:
                station.attach(servers, rng, station.name == target)
            mounts = []
            for group, server in servers.items():
                endpoint = f"unix:{root}/{group}.sock"
                await server.listen(endpoint)
                stack.push_async_callback(server.close)
                mounts.append(UpstreamConfig(name=group, url=endpoint))
            token = secrets.token_hex(24)
            scopes = ["read", "programs:run"] if programs else ["read"]
            principals = {"observer": {"tokens": [token_digest(token)], "scopes": scopes}}
            if kind == "node":
                url = await stack.enter_async_context(node_gateway(root, principals, 3, False, groups=GROUPS,
                                                                  catalog_list_only=list_only))
            else:
                gw = Gateway(GatewayConfig(id="splitters", state_dir=root / "gw", trust_same_uid=False,
                                           upstreams=tuple(mounts), principals=principals, max_page_size=3))
                if list_only:
                    gw._extensions.pop(CATALOG, None)
                await stack.enter_async_context(gw)
                listener = await gw.listen("ws://127.0.0.1:0")
                url = f"ws://127.0.0.1:{listener.address[1]}"
            client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
            yield client, url, token, next(s for s in stations if s.name == target), stations


def mission(name):
    return (f"What percentage of the {name} splitter's input power reaches its selected output port? "
            f"Use only the {name} splitter. Report the selected port and percentage.")


def check_answer(name, steps, proposal):
    """Verify the proposed number from public evidence. No simulator or expected measurement is available here."""
    ids, readings = {}, {}
    for step in steps:
        if step.result.is_error or step.withheld:
            continue
        args, data = step.arguments, step.result.data or {}
        if step.tool == "bhms_find":
            for d in data.get("devices", []):
                if name not in d["tags"]:
                    continue
                for role in GROUPS:
                    if f"lab.splitter.{role}" not in d["capabilities"]:
                        continue
                    if ids.setdefault(role, d) != d:
                        return Review("abort", "The selected station changed or has ambiguous instruments.")
        if step.tool != "bhms_read":
            continue
        roles = [k for k, d in ids.items() if d["deviceId"] == args.get("device_id")]
        if len(roles) != 1:
            return Review("abort", "Unrecognized or out-of-station reading.")
        role, = roles
        observations = data.get("observations") or {args.get("property"): data["observation"]}
        for prop, obs in observations.items():
            age, value = obs.get("ageMs"), obs.get("value")
            if (prop not in ids[role]["properties"] or obs.get("quality") != "valid"
                    or type(age) is not int or not 0 <= age <= 1000):
                return Review("abort", "Invalid, old or unattributed measurement.")
            if role == "switch":
                if prop != "selected_port":
                    continue
                if value not in ("left", "right"):
                    return Review("abort", "Invalid port indication.")
                readings.pop("output", None)
            else:
                if role == "input" and prop != "input_power":
                    continue
                if (type(value) not in (int, float) or not math.isfinite(value) or obs.get("unit") != "mW"
                        or value < 0 or (role == "input" and not value)):
                    return Review("abort", "Invalid power or unexpected units.")
                if role == "output" and prop != readings.get("switch"):
                    continue
            readings[role] = value
    if len(ids) < 3:
        return Review("incomplete", f"Find the selector and both meters for {name}. Use the station name as the text filter.")
    if "switch" not in readings:
        return Review("incomplete", "The selected port has no reading. Read the selector before the corresponding output.")
    if "input" not in readings:
        return Review("incomplete", "The incident power has no reading.")
    if "output" not in readings:
        return Review("incomplete", "Read the indicated output after checking the selector.")
    claim = re.fullmatch(r"(left|right) ([0-9]{1,3}(?:\.[0-9]{1,4})?)%", proposal.strip().lower())
    measured = 100 * readings["output"] / readings["input"]
    if not claim or claim[1] != readings["switch"] or abs(float(claim[2]) - measured) > 0.005:
        return Review("incomplete", "Check the calculation and the observed port. Return just the port and percentage.")
    return Review("verified", f"{name} {claim[1]} {claim[2]}% ({readings['output']:g} mW of {readings['input']:g} mW).")


async def local(client, station, stations, seed, measurement, checked):
    task = mission(station.name)
    system = MEASUREMENT_PROMPT if measurement else SYSTEM_PROMPT
    attempts = []

    def evaluate(steps, proposal):
        decision = check_answer(station.name, steps, proposal)
        attempts.append(dict(after=len(steps), proposal=proposal, verdict=decision.verdict, feedback=decision.text))
        return decision

    if checked:
        task += " Return only the port name, a space, and the numeric percentage with a % sign."
    run = await run_ollama_agent(client, task, model=MODEL, digest=PIN, seed=seed, max_steps=16, system=system,
                                 review_answer=evaluate if checked else None)
    steps = []
    for step in run.steps:
        data = step.result.data or {}
        log = dict(tool=step.tool, arguments=step.arguments, summary=step.result.summary, failed=step.result.is_error)
        if step.tool == "bhms_find":
            log.update(devices=data.get("devices", []), more=bool(data.get("nextCursor")))
        if step.tool == "bhms_read":
            log["observations"] = data.get("observations") or {step.arguments.get("property", ""): data.get("observation")}
        steps.append(log)
    if run.stopped == "verified":
        assert not station.invalid
        assert not any(s.trace for s in stations if s is not station)
        percentage = station.share if station.active == "left" else 100 - station.share
        assert attempts[-1]["proposal"].strip().lower().split()[0] == station.active
        assert abs(float(attempts[-1]["proposal"].split()[1].strip("%")) - percentage) <= 0.005
    return dict(task=task, measurement=measurement, attempts=attempts, model=run.model, digest=run.digest, stopped=run.stopped, requests=run.requests,
                tokens=run.tokens, steps=steps, answer=run.final_text, trace=station.trace,
                other={s.name: s.trace for s in stations if s is not station and s.trace})


async def matrix(client, url, token, station, stations):
    text = station.name + " splitter"
    ids = [d.device_id async for d in client.iter_devices(filter={"text": text})]
    assert len(set(ids)) == len(ids) == 3 * len(stations)
    assert ids == sorted(ids), "devices/list must preserve deviceId order for text filters"
    ranked = client.server.capabilities.extensions.get(CATALOG, {}).get("search") is True
    target = set(station.ids.values())
    expected = sorted(target) + [i for i in ids if i not in target] if ranked else [
        uid for i in range(0, len(ids), 3) for uid in sorted(ids[i:i + 3], key=lambda uid: uid not in target)]
    first, pages = {}, {}
    async with AsyncExitStack() as stack:
        python, node = AgentBridge(client), NodeBridge()
        stack.push_async_callback(python.aclose)
        stack.push_async_callback(node.close)
        await node.start(url, token, None, None, False)
        for host, bridge in (("python", python), ("node", node)):
            seen, args = [], {"text": text}
            for _ in range(35):
                page = await bridge.call("bhms_find", args)
                assert not page.is_error, page.summary
                rows = [d["deviceId"] for d in page.data["devices"]]
                assert len(rows) <= 3
                first.setdefault(host, rows)
                seen.extend(rows)
                if "nextCursor" not in page.data:
                    break
                args = {"text": text, "cursor": page.data["nextCursor"]}
            assert seen == expected and "nextCursor" not in page.data
            pages[host] = seen
    assert not any(s.trace for s in stations)
    return dict(core=ids, first=first, pages=pages)


async def main(args):
    results = []
    for seed in args.seeds:
        for kind in args.gateways:
            async with lab(kind, seed, args.list_only) as (client, url, token, station, stations):
                info = client.server.capabilities.extensions.get(CATALOG, {})
                assert bool(info.get("search")) != args.list_only
                if info:
                    assert info["ownerEpoch"] == client.server.epoch
                station.invalid = args.invalid
                record = dict(seed=seed, gateway=kind, advertised=info.get("search") is True,
                              name=station.name, devices=station.ids, active=station.active,
                              incident=station.incident, share=station.share)
                if args.invalid:
                    record["invalid"] = True
                if args.model:
                    record.update(await local(client, station, stations, seed, args.measurement, args.checked))
                    print(seed, kind, station.name, record["stopped"], repr(record["answer"][:110]), station.trace, flush=True)
                else:
                    record.update(await matrix(client, url, token, station, stations))
                    print(seed, kind, "coreOrdered", record["core"] == sorted(record["core"]),
                          "onFirstPage", {k: len(set(v) & set(station.ids.values())) for k, v in record["first"].items()}, flush=True)
                results.append(record)
            args.output.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions to check the simulator.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--gateways", nargs="+", choices=["python", "node"], default=["python", "node"])
    parser.add_argument("--checked", action="store_true")
    parser.add_argument("--measurement", action="store_true")
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--list-only", action="store_true")
    parser.add_argument("--seeds", type=int, nargs="+", default=[7, 18, 42])
    parser.add_argument("--invalid", action="store_true", help="Inject a missing input power reading.")
    config = parser.parse_args()
    if not config.model and (config.invalid or config.measurement or config.checked):
        parser.error("--invalid, --measurement and --checked apply to --model trials.")
    asyncio.run(main(config))
