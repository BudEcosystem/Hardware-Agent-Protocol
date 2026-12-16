"""Drive the CAD linkage and measure its rendered physical flags through the installed MCP stack."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
from datetime import timedelta
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

import cv2
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import numpy as np

from triAct.console.remote_optics import (
    CAMERA_MM,
    IRIS_CLOSED_DEG,
    IRIS_OPEN_DEG,
    LinkageSettings,
)
from triAct.console.test_field_optics import RuledField, installed_field
from triAct.console.test_installed_distal import registration_for_bench
from triAct.design import beam_geometry, iris_geometry
from triAct.firmware.hub.load_fixture import load_profiles, plant_snapshot
from .acquisition import Acquisition
from .endpoint import build_server
from .fixture import Fixture, fixture_registration
from .reader import Reader

HERE = Path(__file__).resolve().parents[1]
SETTINGS = LinkageSettings(42)
IRIS_END = SETTINGS.target("iris_pct", 68)[0]
BEAM_END = SETTINGS.beam_marks["camera"]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lever(pulses):
    return iris_geometry.lever_angle_deg(SETTINGS.angle("iris_pct", pulses))


def selector(pulses):
    return beam_geometry.selector_travel_mm(
        SETTINGS.angle("beam_path", BEAM_END - pulses)
    )


class OpticalPlant(RuledField):
    """Use the C load plant's downstream knob at each exposure. A disconnected linkage holds still."""

    def __init__(self, rack):
        super().__init__(rack)
        self.detached = {}

    def pulses(self, axis):
        if axis in (7, 8):
            return plant_snapshot(self.rack.plants[axis])["knob_pulses"]
        return super().pulses(axis)

    def distal(self, control):
        if control in self.detached:
            return self.detached[control]
        return (
            lever(self.pulses(7)) if control == "iris_pct" else selector(self.pulses(8))
        )

    def __call__(self, seq):
        original = super().__call__(seq)
        field = np.frombuffer(original, dtype="<u2").astype(float)
        transmission = 0.03 if abs(self.distal("beam_path") - CAMERA_MM) > 0.10 else 1.0
        lever_pct = 20 + 80 * (self.distal("iris_pct") - IRIS_CLOSED_DEG) / (
            IRIS_OPEN_DEG - IRIS_CLOSED_DEG
        )
        field = 80 + (field - 80) * (lever_pct / 100) * transmission
        return np.clip(np.rint(field), 0, 4095).astype("<u2").tobytes()


def configure(root, rack, endpoint, archives, acquisition):
    mount_ids = {k: acquisition.mount_id(k) for k in ("iris_pct", "beam_path")}
    options = registration_for_bench(
        root,
        rack,
        endpoint,
        archives,
        acquisition.uid,
        acquisition.calibration_id,
        mount_ids,
    )
    path = Path(options["distal_reader"]["registration"])
    reg = json.loads(path.read_text())
    reg.update(
        qualification_id="rendered-cad-sensor-and-native-load-plant",
        max_sample_age_ms=4000,
    )
    iris, beam = reg["controls"]["iris_pct"], reg["controls"]["beam_path"]
    for control in (iris, beam):
        control["gateway_datum"]["period_ms"] = 4
    iris.update(
        hard_range=[IRIS_OPEN_DEG, IRIS_CLOSED_DEG],
        motor_window=[0, IRIS_END],
        motor_sign=-1,
        max_step=0.294,
        overshoot=0.0,
        edge_uncertainty=0.0,
        max_uncertainty=0.022,
        percent_curve=[[IRIS_OPEN_DEG, 100.0], [IRIS_CLOSED_DEG, 20.0]],
    )
    iris["marks"] = {
        mark: dict(band=[lever(n) - 0.215, lever(n) + 0.215], landing_pulses=[n, n])
        for mark, n in (("42", 0), ("68", IRIS_END))
    }
    beam.update(
        hard_range=[-0.17998, CAMERA_MM + 0.17998],
        motor_window=[0, BEAM_END],
        motor_sign=-1,
        max_step=0.17147,
        overshoot=0.0,
        edge_uncertainty=0.0,
        max_uncertainty=0.0065,
    )
    beam["marks"] = {
        mark: dict(band=[x - 0.1, x + 0.1], landing_pulses=[n, n])
        for mark, n, x in (("camera", 0, CAMERA_MM), ("ocular", BEAM_END, 0.0))
    }
    path.write_text(json.dumps(reg, indent=2) + "\n")
    options["distal_reader"]["sha256"] = sha(path.read_bytes())
    axes = {}
    for i in range(1, 10):
        state = rack.connection.port(i).read()
        axes[f"AX{i:02}"] = dict(uid=state.uid, boot=state.boot)
    for axis, settings in (
        (5, {"10": 0, "40": 40}),
        (7, {"42": 0, "68": IRIS_END}),
        (8, {"camera": 0, "ocular": BEAM_END}),
        (9, {"0": 0, "0.5": 24}),
    ):
        axes[f"AX{axis:02}"]["settings"] = settings
    options["axes"] = axes
    return options


async def fitted_bench(stack, root, calibration_directory=None, *, goal):
    profile, calibration_id = fixture_registration(calibration_directory)
    field = None
    camera = Fixture(profile, lambda control: field.distal(control), seed=1369)
    source = Acquisition(camera, profile, calibration_id)
    archives = root / "originals"
    reader = Reader(source, archives)
    address = "unix:" + str(root / "distal.sock")
    server = build_server(reader, root / "reader-state")
    stack.push_async_callback(server.close)
    listener = await server.listen(address)
    stack.push_async_callback(listener.close)
    options = {}

    def start(rack):
        nonlocal field
        field = OpticalPlant(rack)
        options.update(configure(root, rack, address, archives, source))
        return field

    base = load_profiles(HERE / "console/review/beam-reference/load.json")[8]
    slope = import_module("triAct.design.remote-linkage.load_envelope").slope
    beam_load = tuple(
        (BEAM_END - row[0], row[2], row[1]) for row in reversed(base.load_knots)
    )
    radius = (29**2 + 10**2) ** 0.5
    iris_load = []
    for n in range(IRIS_END + 1):
        gain = abs(slope("AX07", SETTINGS.angle("iris_pct", n))[1]) * radius
        iris_load.append((n, 0.10 * gain, 0.13 * gain))
    loads = {
        axis: replace(
            base, upstream_backlash_pulses=0, backlash_pulses=0, load_knots=knots
        )
        for axis, knots in ((7, tuple(iris_load)), (8, beam_load))
    }
    _, _, _, rid, url = await installed_field(
        stack,
        root,
        optical_plant=start,
        instrument_options=options,
        drive_loads=loads,
        goal=goal,
    )
    return field, archives, calibration_id, rid, url


async def run(out, calibration_directory, screenshot=False):
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        field, archives, calibration_id, rid, url = await fitted_bench(
            stack,
            root,
            calibration_directory,
            goal="Open the iris and verify that the camera field returns after switching to the eyepieces.",
        )
        cfg = StdioServerParameters(
            command=sys.executable,
            args=["-m", "triAct.console.agent_stdio", "--url", url],
        )
        devnull = stack.enter_context(open(os.devnull, "w"))
        rx, tx = await stack.enter_async_context(stdio_client(cfg, errlog=devnull))
        client = await stack.enter_async_context(ClientSession(rx, tx))
        await client.initialize()

        async def request(name, key, reason, **extra):
            return await client.call_tool(
                name,
                dict(run_id=rid, key=key, reason=reason, **extra),
                read_timeout_seconds=timedelta(minutes=12),
            )

        async def checked(name, key, reason, **extra):
            reply = await request(name, key, reason, **extra)
            if reply.isError:
                raise RuntimeError(str(reply.content[0])[:1800])
            return reply.structuredContent["result"]

        records, captures, receipts = [], [], {}

        async def snap(key):
            r = await checked(
                "capture",
                key,
                "Measure the ruled reference through the currently observed camera path.",
            )
            original = root / "runs" / rid / r["raw_frame"]
            arr = np.load(original, allow_pickle=False)
            assert sha(arr.tobytes()) == r["pixel_sha256"]
            item = dict(
                frame_id=r["frame_id"],
                median=float(np.median(arr)),
                pixel_sha256=r["pixel_sha256"],
                distal_reference=r["distal_reference"],
                raw_file=key + ".npy",
            )
            captures.append(item)
            receipts[item["raw_file"]] = original.read_bytes()
            return r

        await snap("first")
        page = None
        if screenshot:
            from playwright.async_api import async_playwright

            pw = await stack.enter_async_context(async_playwright())
            browser = await pw.chromium.launch(
                executable_path=os.environ.get("TRIACT_CHROMIUM")
                or shutil.which("chromium")
                or pw.chromium.executable_path,
                args=["--no-sandbox"],
            )
            stack.push_async_callback(browser.close)
            page = await browser.new_page(viewport={"width": 1450, "height": 1000})
            await page.goto(f"{url}/#run/{rid}")
        for key, control, value, reason in (
            (
                "iris",
                "iris_pct",
                68,
                "Open the iris to 68% and read the lever before measuring brightness.",
            ),
            (
                "ocular",
                "beam_path",
                "ocular",
                "Send the light to the eyepieces and measure the residual camera signal.",
            ),
            (
                "camera",
                "beam_path",
                "camera",
                "Return light to the camera and compare the ruled field with the first bright exposure.",
            ),
        ):
            print("Seeking", key, flush=True)
            async with asyncio.TaskGroup() as tasks:
                move = tasks.create_task(
                    checked("set_optic", key, reason, control=control, value=value)
                )
                if page and key == "iris":
                    live = page.locator('article[data-kind="control_progress"]').first
                    await live.get_by_text("pulses released", exact=False).wait_for(
                        timeout=60000
                    )
                    assert not move.done(), (
                        "Pulse was only presented after the move returned"
                    )
                    assert reason in await live.inner_text()
                    await page.screenshot(path=str(out / "Live-movement.png"))
            r = move.result()
            op = r["operation"]
            assert op["distal_witness"]["registered_setting"] == str(value)
            steps = op["released_steps"]
            assert len(steps) == (IRIS_END if control == "iris_pct" else BEAM_END)
            assert all(s["motion"]["result"]["vm_off_mv"] == 0 for s in steps)
            records.append(op)
            await snap(key + "-field")
        if page:
            assert (
                await page.locator('article[data-kind="control_progress"]').count() == 3
            )
            await page.get_by_text("Selector rod ", exact=False).last.wait_for()
            await page.get_by_text(
                "Selector rod ", exact=False
            ).last.scroll_into_view_if_needed()
            await page.screenshot(path=str(out / "Agent-console.png"))
            await page.set_viewport_size({"width": 390, "height": 844})
            assert await page.evaluate(
                "document.documentElement.scrollWidth<=window.innerWidth"
            )
        field.detached["beam_path"] = field.distal("beam_path")
        failed = await request(
            "set_optic",
            "detached",
            "Check for lost motion with the distal coupling disconnected.",
            control="beam_path",
            value="ocular",
        )
        assert failed.isError, "A detached selector was accepted."
        blocked = await request(
            "capture",
            "quarantine",
            "Check whether the failed selector can certify a new image.",
        )
        assert blocked.isError
        diagnostic = await checked(
            "read_pose",
            "inspect",
            "Read the factory controls while the selector motion is inhibited.",
        )
        stations = diagnostic["state"]["distal_reader"]
        assert (
            not stations["beam_path"]["eligible"]
            and stations["beam_path"]["status"] == "motion_quarantine"
        )
        assert stations["iris_pct"]["eligible"]
        if page:
            await page.set_viewport_size({"width": 1450, "height": 1000})
            await page.locator('.reader-report[data-eligible="false"]').first.wait_for()
            await page.screenshot(path=str(out / "Inhibited-selector.png"))
        state = field.rack.connection.port(8).read()
        assert not state.permit and state.vm_mv == 0
        assert len({c["frame_id"] for c in captures}) == len(captures)
        assert captures[1]["median"] > captures[0]["median"] * 1.3
        assert captures[2]["median"] < captures[1]["median"] / 8
        assert abs(captures[1]["median"] - captures[3]["median"]) < 4
        timeline = [
            json.loads(line)
            for line in (root / "runs" / rid / "events.jsonl").read_text().splitlines()
        ]
        stream = [
            dict(
                seq=e["seq"],
                at=e["at"],
                command=e["command_key"],
                **e["control_progress"],
            )
            for e in timeline
            if e["kind"] == "control_progress"
        ]
        for op in records:
            steps = op["released_steps"]
            progress = [
                p for p in stream if p["group"] == op["id"].removeprefix("distal-")
            ]
            assert len(progress) == len(steps)
            for n, (p, step) in enumerate(zip(progress, steps), 1):
                assert (
                    p["released_count"],
                    p["operation_id"],
                    p["after_sample_sha256"],
                ) == (n, step["motion"]["id"], step["after"]["sample_sha256"])
        (out / "Control-activity.json").write_text(
            json.dumps(
                dict(
                    run=rid,
                    evidence="compiled rack and synthetic optics",
                    pulses=stream,
                    inspected_after_fault=stations,
                ),
                indent=2,
            )
            + "\n"
        )
        with ZipFile(out / "Camera-originals.zip", "w", ZIP_DEFLATED) as z:
            for path in sorted(archives.glob("*.zip")):
                assert sha(path.read_bytes()) == path.stem
                z.write(path, "samples/" + path.name)
            for name, data in receipts.items():
                z.writestr("specimen/" + name, data)
        (out / "Installed-run.json").write_text(
            json.dumps(
                dict(
                    run=rid,
                    scope="compiled rack and synthetic optics",
                    geometry="nominal fitted Gemko, zero cartridge play in this run",
                    moves=records,
                    frames=captures,
                    detached_error=failed.content[0].text,
                    quarantine_error=blocked.content[0].text,
                    failed_vm_mv=state.vm_mv,
                    failed_permit=state.permit,
                    archive_sha256=sha((out / "Camera-originals.zip").read_bytes()),
                    reader_calibration=calibration_id,
                ),
                indent=2,
            )
            + "\n"
        )
        shutil.copyfile(
            root / "distal-qualification.json", out / "Fixture-registration.json"
        )
        print(
            "Released steps:",
            [len(m["released_steps"]) for m in records],
            "field medians:",
            [f["median"] for f in captures],
            flush=True,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--calibration-directory", type=Path)
    p.add_argument("--screenshot", action="store_true")
    args = p.parse_args()
    cv2.setNumThreads(1)
    args.out.mkdir(parents=True, exist_ok=True)
    asyncio.run(run(args.out, args.calibration_directory, args.screenshot))
