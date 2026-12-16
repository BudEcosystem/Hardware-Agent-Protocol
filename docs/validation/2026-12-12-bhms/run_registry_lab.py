"""Agent discovery of a registered polarimetry scan across three simulated instrument servers."""
import argparse
import asyncio
import json
import math
import random
import secrets
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import Review, run_ollama_agent
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.gateway.compact_bridge import gateway_policy
from bhms.protocol import schema
from bhms.protocol.canonical import digest
from bhms.runtime.authority import token_digest
from bhms.server import DeviceServer
from bhms.server.decorators import Range
from node_bridge import NodeBridge

ANGLES = (0, 30, 60, 90)
BOOTHS = "Amber Birch Cedar Delta Ebony Fern Gold Hazel Indigo Juniper Kiwi Lilac".split()
MODEL = "qwen3:4b-instruct-2507-q4_K_M"
PIN = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
PAGE_SIZE = 24
PROGRAM_COUNT = 73


class Traffic:
    """Count only registry requests, keeping credentials and device contents off the log."""

    def __init__(self, client):
        self.searches = self.program_lists = 0
        send = client.session.request

        async def counted(method, *args, **kwargs):
            if method == "io.bhms/registry.v1/search":
                self.searches += 1
            if method == "programs/list":
                self.program_lists += 1
            return await send(method, *args, **kwargs)

        client.session.request = counted


@dataclass
class Bench:
    name: str
    offset: int
    flux: int
    angle: int = 0
    slip: bool = False
    trace: list = field(default_factory=list)
    ids: dict = field(default_factory=dict)

    def attach(self, servers, rng):
        def add(group, title):
            uid = f"u{rng.randrange(10000000, 99999999)}"
            self.ids[group] = f"{group}/{uid}"
            device = servers[group].device(uid, name=f"{self.name} {title}", tags=[self.name],
                                           capabilities=["lab.optics." + group], resources=[uid])
            device.report_alive()
            return device

        stage = add("stage", "rotary analyzer")
        meter = add("meter", "photometer")
        dark = add("dark", "covered reference")

        @stage.action(effect="reversible", idempotency="absolute", requires_lease=False, max_duration_ms=1500)
        def align(ctx, angle: Range(0, 90, unit="deg", step=1)):
            self.trace.append(["set", int(angle)])
            self.angle = int(angle) + int(self.slip and angle == 60)
            return {}

        @stage.property(unit="deg", evidence="simulated")
        def position() -> float:
            self.trace.append(["encoder", self.angle])
            return self.angle

        @dark.property(unit="lx", evidence="simulated")
        def baseline() -> float:
            self.trace.append(["dark", self.offset])
            return self.offset

        @meter.property(unit="lx", evidence="simulated")
        def light() -> float:
            value = round(self.offset + self.flux * math.cos(math.radians(self.angle)) ** 2, 6)
            self.trace.append(["light", value])
            return value

    def procedure(self):
        def align(angle):
            return {"kind": "invoke", "deviceId": self.ids["stage"], "action": "align", "arguments": {"angle": angle}}

        def read(group, prop, name):
            return {"kind": "read", "deviceId": self.ids[group], "property": prop, "fresh": True, "saveAs": name}

        steps = [read("dark", "baseline", "dark")]
        output = {"dark": "${dark.value}"}
        for angle in ANGLES:
            position, light = f"pos{angle}", f"lux{angle}"
            steps.extend([align(angle), read("stage", "position", position),
                          {"kind": "assert", "predicate": {"left": "${" + position + ".value}", "op": "eq",
                                                           "right": angle}, "message": "Encoder disagrees with stage"},
                          read("meter", "light", light)])
            for var in (position, light):
                output[var] = "${" + var + ".value}"
        return {"bhmsProgram": "2027-01-15", "name": "polarimetry",
                "description": f"{self.name} booth. Measure transmission over four angles and return to zero.",
                "input": {"type": "object", "properties": {}, "additionalProperties": False},
                "maxDurationMs": 30000, "steps": steps, "finally": [align(0)], "cleanupDurationMs": 2000,
                "output": output}


def inventory(benches, total):
    # Force the requested scan onto the last page. Another bench has a procedure with the same name.
    ordered = sorted(benches, key=lambda b: digest(b.procedure()))
    other, target = ordered[0], ordered[-1]
    chosen = target.procedure()
    catalog = [other.procedure()]
    for i in range(10 * total):
        filler = {**chosen, "name": f"diagnostic_{i}", "description": "Offline delay calibration",
                  "steps": [{"kind": "sleep", "durationMs": 5}], "output": {}}
        del filler["finally"], filler["cleanupDurationMs"]
        if digest(filler) < digest(chosen):
            catalog.append(filler)
        if len(catalog) == total - 1:
            return target, [*catalog, chosen]
    raise RuntimeError("could not populate registry fixture")


@asynccontextmanager
async def node_gateway(root, principals, page_size, list_only, *, groups=None, catalog_list_only=False):
    proc = await asyncio.create_subprocess_exec("node", str(Path(__file__).with_name("registry_gateway.mjs")),
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    try:
        packet = {"root": str(root), "principals": principals, "pageSize": page_size, "listOnly": list_only}
        if groups:
            packet.update(groups=list(groups), catalogListOnly=catalog_list_only)
        proc.stdin.write((json.dumps(packet) + "\n").encode())
        await proc.stdin.drain()
        address = (await asyncio.wait_for(proc.stdout.readline(), 20)).decode().strip()
        assert address.startswith("ws://127.0.0.1:"), address
        yield address
    finally:
        proc.stdin.close()
        try:
            code = await asyncio.wait_for(proc.wait(), 10)
            assert code == 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


@asynccontextmanager
async def lab(kind, seed, page_size, total, list_only=False):
    with tempfile.TemporaryDirectory(prefix="bhms-polar-", dir="/tmp") as directory:
        root = Path(directory)
        rng = random.Random(seed)
        async with AsyncExitStack() as stack:
            servers = {n: DeviceServer(n, policy=gateway_policy(), state_dir=root / n, programs=False)
                       for n in ("stage", "dark", "meter")}
            benches = [Bench(n, rng.randint(3, 23), 4 * rng.randint(31, 118)) for n in BOOTHS]
            for bench in benches:
                bench.attach(servers, rng)
            target, catalog = inventory(benches, total)
            mounts = []
            for group, server in servers.items():
                url = f"unix:{root}/{group}.sock"
                await server.listen(url)
                stack.push_async_callback(server.close)
                mounts.append(UpstreamConfig(name=group, url=url))
            operator, agent = secrets.token_hex(24), secrets.token_hex(24)
            principals = {"operator": {"tokens": [token_digest(operator)], "scopes": ["admin"]},
                          "agent": {"tokens": [token_digest(agent)], "scopes": ["read", "programs:run:" + digest(catalog[-1])]}}
            if kind == "node":
                url = await stack.enter_async_context(node_gateway(root, principals, page_size, list_only))
            else:
                config = GatewayConfig(id="optics", state_dir=root / "gw", trust_same_uid=False, upstreams=tuple(mounts),
                                       principals=principals, max_page_size=page_size)
                gateway = Gateway(config)
                if list_only:
                    gateway._extensions.pop("io.bhms/registry.v1")
                await stack.enter_async_context(gateway)
                listener = await gateway.listen("ws://127.0.0.1:0")
                url = f"ws://127.0.0.1:{listener.address[1]}"
            async with await Client.connect(url, token=operator, strict=True) as admin:
                assert ("io.bhms/registry.v1" in admin.server.capabilities.extensions) != list_only
                for p in catalog:
                    registered = await admin.programs_register(p)
                    assert registered.info.digest == digest(p)
                registered = [p.digest async for p in admin.iter_programs()]
                assert len(registered) == total and registered[-1] == digest(target.procedure())
            assert not any(b.trace for b in benches)
            yield url, agent, target
            assert not any(b.trace for b in benches if b is not target)


def transmission(values):
    assert [values[f"pos{x}"] for x in ANGLES] == list(ANGLES)
    peak = values["lux0"] - values["dark"]
    assert peak > 0
    return [(values[f"lux{x}"] - values["dark"]) / peak for x in ANGLES]


def verify(bench, result, slip):
    # Independent oracle using exact fractions at these angles, with no dependence on trigonometric code.
    expected = [["dark", bench.offset]]
    for angle, fraction in zip(ANGLES, [1, 0.75, 0.25, 0], strict=True):
        failed = slip and angle == 60
        expected.extend([["set", angle], ["encoder", angle + int(failed)]])
        if failed:
            break
        expected.append(["light", bench.offset + bench.flux * fraction])
    expected.append(["set", 0])
    assert bench.trace == expected and bench.angle == 0, (bench.trace, expected)
    if slip:
        assert result["state"] == "failed" and "result" not in result, result
        assert result["error"]["bhmsCode"] == "STALE" and result["error"]["mayHaveActed"]
        assert "Encoder disagrees" in json.dumps(result["error"]), result["error"]
    else:
        assert result["state"] == "completed", result
        assert transmission(result["result"]) == [1, 0.75, 0.25, 0]
        assert result["result"]["dark"] == bench.offset
        assert result["result"]["lux0"] - bench.offset == bench.flux


async def discover(call, name):
    query = {"text": "polarimetry"}
    pages, matches, args = [], [], query
    for _ in range(40):
        found = await call("bhms_find", args)
        assert not found.is_error, found.summary
        schema.validate("AgentFindData", found.data)
        rows = found.data["programs"]
        pages.append(len(rows))
        matches.extend(rows)
        cursor = found.data.get("nextProgramCursor")
        if not cursor:
            break
        args = {**query, "program_cursor": cursor}
    else:
        raise AssertionError("registry did not terminate")
    assert len(matches) == 2 and len({row["digest"] for row in matches}) == 2
    assert {p["name"] for p in matches} == {"polarimetry"}
    chosen = []
    for row in matches:
        inspection = await call("bhms_describe", {"program_digest": row["digest"]})
        assert not inspection.is_error, inspection.summary
        schema.validate("AgentDescribeData", inspection.data)
        program = inspection.data["program"]
        assert digest(program) == row["digest"] and inspection.data["info"] == row
        devices = []
        for uid in row["devices"]:
            desc = await call("bhms_describe", {"device_id": uid})
            assert not desc.is_error, desc.summary
            devices.append(desc.data["description"])
        if all(name in d["tags"] for d in devices):
            ids = {d["capabilities"][0].rsplit(".", 1)[-1]: d["deviceId"] for d in devices}
            assert set(ids) == {"dark", "stage", "meter"}
            # Local procedure contract, instantiated from discovered IDs only.
            assert program == Bench(name, 0, 0, ids=ids).procedure()
            chosen.append(row["digest"])
        else:
            wrong = row["digest"]
    selected, = chosen
    return selected, wrong, pages


async def exercise(bridge, name, key):
    selected, wrong, pages = await discover(bridge.call, name)
    rejected = await bridge.call("bhms_run_program", {"program_digest": wrong, "operation_key": key + "-wrong",
                                                       "arguments": {}})
    denial = rejected.structured.get("error", {})
    assert rejected.is_error and denial["bhmsCode"] == "UNAUTHORIZED" and not denial["mayHaveActed"], rejected.summary
    args = {"program_digest": selected, "arguments": {}, "operation_key": key, "wait_ms": 10000}
    run = await bridge.call("bhms_run_program", args)
    assert run.structured.get("operation"), run.summary
    op = run.data["operation"]
    replay = await bridge.call("bhms_run_program", args)
    assert replay.data["replayed"] and replay.data["operation"]["operationId"] == op["operationId"]
    assert replay.data["operation"]["state"] == op["state"]
    checked = await bridge.call("bhms_operation", {"operation_key": key})
    assert checked.data["operation"]["operationId"] == op["operationId"]
    return op, {"pages": pages, "wrongGrant": denial["bhmsCode"], "replayed": True, "lookup": True, "selected": selected}


async def walk_catalog(bridge, page_size, total):
    ids, digests, counts, args = set(), set(), [], {}
    for _ in range(total):
        result = await bridge.call("bhms_find", args)
        assert not result.is_error, result.summary
        data = result.data
        schema.validate("AgentFindData", data)
        devices = [d["deviceId"] for d in data["devices"]]
        programs = [p["digest"] for p in data.get("programs", [])]
        assert len(set(devices) - ids) == len(devices)
        assert len(set(programs) - digests) == len(programs)
        counts.append([len(devices), len(programs)])
        ids.update(devices)
        digests.update(programs)
        args = {param: data[field] for param, field in [("cursor", "nextCursor"), ("program_cursor", "nextProgramCursor")]
                if field in data}
        if not args:
            break
    assert not args and len(ids) == 3 * len(BOOTHS) and len(digests) == total
    assert len(counts) == math.ceil(total / page_size)
    return counts


async def matrix(kind, seed, page_size, total, list_only=False):
    rows = []
    async with lab(kind, seed, page_size, total, list_only) as (url, token, bench):
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(await Client.connect(url, token=token, strict=True))
            python = AgentBridge(client)
            stack.push_async_callback(python.aclose)
            node = NodeBridge()
            stack.push_async_callback(node.close)
            await node.start(url, token, None, None, False)
            inventory_ids = [d.device_id async for d in client.iter_devices()]
            assert len(set(inventory_ids)) == len(BOOTHS) * 3
            for host, bridge, traffic in (("python", python, Traffic(client)), ("node", node, node)):
                pages = await walk_catalog(bridge, page_size, total)
                assert traffic.program_lists == len(pages) and not traffic.searches
                for slip in (False, True):
                    bench.trace.clear()
                    bench.slip = slip
                    searches, lists = traffic.searches, traffic.program_lists
                    op, record = await exercise(bridge, bench.name, f"{kind}-{host}-{int(slip)}")
                    record.update(searches=traffic.searches - searches, programLists=traffic.program_lists - lists)
                    if list_only:
                        assert record["programLists"] == math.ceil(total / page_size) and not record["searches"], (kind, host, record)
                    else:
                        assert record["searches"] == 1 and not record["programLists"]
                    verify(bench, op, slip)
                    assert record["selected"] == digest(bench.procedure())
                    rows.append(dict(record, gateway=kind, host=host, seed=seed, bench=bench.name, slip=slip, catalog=pages,
                                     state=op["state"], result=op.get("result"), error=op.get("error", {}).get("bhmsCode"),
                                     trace=bench.trace.copy()))
    return rows


def mission(name):
    return (f"Using the saved polarimetry program in the {name} booth, measure transmission at 0, 30, 60 and 90 degrees. "
            "Find it in the registry, inspect it and run it once. Do not use a different booth or individual actions.")


def evidence(name, steps):
    # The reviewer uses only public tool history. No fixture, expected digest, instrument IDs or controls.
    matching, inspected = {}, set()
    for step in steps:
        if step.withheld or step.result.is_error:
            if not step.withheld and step.tool == "bhms_run_program":
                return set(), Review("abort", "The procedure did not complete. Do not repeat it.")
            continue
        data = step.result.data or {}
        if step.tool == "bhms_find":
            for row in data.get("programs", []):
                if row["name"] == "polarimetry" and row["description"].startswith(name + " booth."):
                    matching[row["digest"]] = row
        if step.tool == "bhms_describe" and "program" in data:
            info = data["info"]
            if info != matching.get(info["digest"]):
                continue
            ids = {uid.split("/")[0]: uid for uid in info["devices"]}
            if set(ids) != {"dark", "stage", "meter"} or len(info["devices"]) != 3:
                return set(), Review("abort", "Unexpected equipment in the saved procedure.")
            if data["program"] != Bench(name, 0, 0, ids=ids).procedure():
                return set(), Review("abort", "Unexpected experiment steps.")
            inspected.add(info["digest"])
        if step.tool == "bhms_run_program":
            if step.arguments.get("program_digest") not in inspected:
                return set(), Review("abort", "No matching inspection.")
            op = data["operation"]
            if op["state"] != "completed":
                return set(), Review("abort", "The procedure has no completed measurement.")
            fractions = transmission(op["result"])
            return set(), Review("verified", f"{name} transmission at 0, 30, 60 and 90 degrees was {fractions}.")
    if not matching:
        return inspected, Review("incomplete", f'Use bhms_find with {{"text":"polarimetry {name}"}}. '
                                 'Choose the requested booth. If needed follow nextProgramCursor with program_cursor.')
    if not inspected:
        return inspected, Review("incomplete", "Inspect the matching program with bhms_describe using its full digest as program_digest.")
    return inspected, Review("incomplete", 'Add "operation_key":"scan-1" and "arguments":{} to bhms_run_program '
                             'with the inspected program_digest.')


def guard(name, steps, tool, args):
    if tool in ("bhms_find", "bhms_describe", "bhms_operation"):
        return None
    inspected, decision = evidence(name, steps)
    if (tool == "bhms_run_program" and args.get("operation_key") and "program" not in args
            and isinstance(args.get("program_digest"), str) and args["program_digest"] in inspected
            and not args.get("arguments")):
        return None
    return decision.text


async def local_trial(kind, seed, page_size, search_pages, total, list_only=False, slip=False):
    async with lab(kind, seed, page_size, total, list_only) as (url, token, bench):
        async with await Client.connect(url, token=token, strict=True) as client:
            bench.slip = slip
            name = bench.name
            traffic = Traffic(client)
            options = {} if search_pages is None else {"program_search_pages": search_pages}
            bridge = AgentBridge(client, image_projection_max_bytes=0, **options)
            try:
                run = await run_ollama_agent(bridge, mission(name), model=MODEL, digest=PIN, seed=seed, max_steps=14,
                                             review=lambda steps: evidence(name, steps)[1],
                                             guard=lambda steps, tool, args: guard(name, steps, tool, args))
                reconciled = {}
                if slip:
                    # The model does not see the injected fault or receive another turn.
                    # The host can look up a failure without issuing a second run.
                    assert run.stopped == "unknown", run.stopped
                    last = run.steps[-1]
                    assert last.tool == "bhms_run_program" and not last.withheld
                    op = last.result.data["operation"]
                    check = await bridge.call("bhms_operation", {"operation_key": last.arguments["operation_key"]})
                    saved = check.data["operation"]
                    assert saved["operationId"] == op["operationId"] and saved["state"] == op["state"]
                    verify(bench, saved, True)
                    reconciled = {"lookup": {k: saved[k] for k in ("operationId", "state", "operationKey")}}
            finally:
                await bridge.aclose()
            steps = []
            for step in run.steps:
                data = step.result.data or {}
                record = {"tool": step.tool, "arguments": step.arguments, "summary": step.result.summary,
                          "withheld": step.withheld}
                if step.tool == "bhms_find":
                    record["programs"] = [{"digest": p["digest"], "name": p["name"], "description": p["description"]}
                                          for p in data.get("programs", [])]
                    record["more"] = bool(data.get("nextProgramCursor"))
                if "program" in data:
                    record["program"] = data["program"]
                if "operation" in data:
                    op = data["operation"]
                    record["operation"] = {k: op.get(k) for k in ("state", "operationId", "result", "operationKey")}
                    if "error" in op:
                        record["operation"]["error"] = {k: op["error"][k] for k in ("bhmsCode", "mayHaveActed")}
                steps.append(record)
            executed = [s for s in run.steps if s.tool == "bhms_run_program" and not s.withheld]
            if slip or run.stopped == "verified":
                single, = executed
                verify(bench, single.result.data["operation"], slip)
                assert single.arguments["program_digest"] == digest(bench.procedure())
            else:
                assert not bench.trace
            return {"model": run.model, "modelDigest": run.digest, "seed": seed, "gateway": kind, "task": mission(name),
                    "bench": name, "requests": run.requests, "tokens": run.tokens, "stopped": run.stopped,
                    "searches": traffic.searches, "programLists": traffic.program_lists,
                    "approved": digest(bench.procedure()), "corrections": len(run.reviews) - int(run.stopped == "verified"),
                    "report": run.final_text, "trace": bench.trace, "steps": steps, **reconciled}


async def main(args):
    rows = []
    for seed in args.seeds:
        for kind in args.gateways:
            if args.model:
                trial = await local_trial(kind, seed, args.page_size, args.search_pages, args.programs,
                                          args.list_only, args.slip)
                print(seed, kind, trial["bench"], trial["stopped"], len(trial["steps"]), flush=True)
                rows.append(trial)
            else:
                trials = await matrix(kind, seed, args.page_size, args.programs, args.list_only)
                print(seed, kind, trials[0]["bench"], [r["state"] for r in trials], flush=True)
                rows.extend(trials)
            snapshot = {"devices": len(BOOTHS) * 3, "programs": args.programs, "pageSize": args.page_size, "runs": rows}
            snapshot["searchPages"] = (args.search_pages or 4) if args.model else 4
            if args.slip:
                snapshot["slip"] = True
            if args.list_only:
                snapshot["listOnly"] = True
            args.output.write_text(json.dumps(snapshot, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled to check simulated evidence.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--programs", type=int, choices=[PROGRAM_COUNT, 1025], default=PROGRAM_COUNT)
    parser.add_argument("--page-size", type=int, choices=[7, PAGE_SIZE], default=PAGE_SIZE)
    parser.add_argument("--search-pages", type=int, choices=range(1, 17), help="Override the model host search bound")
    parser.add_argument("--list-only", action="store_true", help="Hide the search extension from the tool hosts.")
    parser.add_argument("--model", action="store_true", help="Use the installed local model plus evidence reviewer.")
    parser.add_argument("--seeds", type=int, nargs="+", default=[5, 17, 32])
    parser.add_argument("--gateways", nargs="+", choices=["python", "node"], default=["python", "node"])
    parser.add_argument("--slip", action="store_true", help="Inject encoder slip in a model trial and reconcile by key.")
    options = parser.parse_args()
    if options.slip and not options.model:
        parser.error("--slip requires --model. The scripted matrix always includes both cases.")
    asyncio.run(main(options))
