"""Optional MCP stdio tools for agent-directed sessions on the local TriAct console."""

import argparse
import asyncio
import base64
import hashlib
import http.client
import json
import re
from typing import Literal
from urllib.parse import urlencode, urlsplit

RUN = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}")
FRAME = re.compile(r"frames/[a-zA-Z0-9_-]+\.png")
AXIS = Literal["stage_x_knob", "stage_y_knob", "focus_fine", "focus_coarse"]


class CommandPending(Exception):
    """The local console confirms that this exact command is still running."""


class LocalConsole:
    def __init__(self, base):
        u = urlsplit(base)
        if (
            u.scheme != "http"
            or u.hostname not in ("localhost", "127.0.0.1")
            or u.username
            or u.password
            or u.path not in ("", "/")
            or u.query
            or u.fragment
        ):
            raise ValueError("Choose a local TriAct HTTP console origin")
        self.host, self.port = u.hostname, u.port or 80
        self.origin = f"http://{u.netloc}"

    def path(self, run_id):
        if not RUN.fullmatch(run_id):
            raise ValueError("Use the run ID from the console or list_sessions")
        return "/api/runs/" + run_id

    def viewer(self, run_id):
        self.path(run_id)
        return self.origin + "/#run/" + run_id

    def _request(self, path, body, image):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=35)
        try:
            payload = (
                None if body is None else json.dumps(body, allow_nan=False).encode()
            )
            headers = {} if payload is None else {"Content-Type": "application/json"}
            connection.request(
                "GET" if body is None else "POST", path, payload, headers
            )
            reply = connection.getresponse()
            data = reply.read()
            if reply.status >= 300:
                try:
                    detail = json.loads(data)
                except (ValueError, UnicodeDecodeError):
                    detail = {}
                if (
                    reply.status == 409
                    and detail.get("error")
                    == "Command pending. Retry the same key and arguments."
                ):
                    raise CommandPending()
                if "run" in detail:
                    active = detail["run"]
                    raise ValueError(
                        f"A run already owns the bench. Open {self.viewer(active['id'])}"
                    )
                raise ValueError(
                    f"Console HTTP {reply.status}: {detail.get('error', reply.reason)}"
                )
            if image:
                mime, signature = (
                    ("image/jpeg", b"\xff\xd8")
                    if image == "jpeg"
                    else (
                        "image/png",
                        b"\x89PNG\r\n\x1a\n",
                    )
                )
                if reply.getheader("Content-Type", "").split(";")[
                    0
                ] != mime or not data.startswith(signature):
                    raise ValueError(
                        "The console image response has an unexpected format."
                    )
                return data
            return json.loads(data)
        except (OSError, http.client.HTTPException) as exc:
            if body and "key" in body:
                hint = f"Inspect recover_command first. For a live session, retry only with the same key {body['key']!r} and arguments."
            else:
                hint = "List sessions to recover the console's current state."
            raise RuntimeError(
                "Local console connection was interrupted. " + hint
            ) from exc
        finally:
            connection.close()

    async def request(self, path, body=None, *, image=False):
        return await asyncio.to_thread(self._request, path, body, image)

    async def command(self, run_id, key, action, reason, **data):
        path = self.path(run_id) + "/command"
        body = dict(key=key, action=action, reason=reason, **data)
        while True:
            try:
                return (await self.request(path, body))["result"]
            except CommandPending:
                continue


def server(base):
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import CallToolResult, ImageContent, TextContent
    except ImportError as exc:
        raise SystemExit(
            "Install the optional MCP adapter dependency with python -m pip install 'mcp==1.26.0'"
        ) from exc
    console = LocalConsole(base)
    api = FastMCP(
        "TriAct microscope",
        instructions=(
            "Operate the simulated reference or a configured microscope through the local TriAct console. Open or reconnect to one "
            "run. Provide concise observable reasons and a stable command key for each intention. For a known pending live command, "
            "use recover_command or resubmit exactly the same key and arguments. Use a new key for each newly intended action. "
            "The browser and other clients can stop the session. After reconnect, inspect session_history and recover_command before considering a new action."
        ),
        log_level="WARNING",
    )

    def reply(run_id, result, image=None, mime="image/png"):
        url = console.viewer(run_id)
        data = {"run_id": run_id, "viewer": url, "result": result}
        text = (
            json.dumps(data, ensure_ascii=False)
            + "\n\n[Open this run in TriAct]("
            + url
            + ")"
        )
        blocks = [TextContent(type="text", text=text)]
        if image is not None:
            blocks.append(
                ImageContent(
                    type="image",
                    mimeType=mime,
                    data=base64.b64encode(image).decode("ascii"),
                )
            )
        return CallToolResult(content=blocks, structuredContent=data)

    @api.tool()
    async def list_sessions():
        """Discover active and recent sessions after connecting or reconnecting. Returns up to 20 recent runs."""
        rows = (await console.request("/api/runs"))["runs"][:20]
        data = {"runs": [dict(row, viewer=console.viewer(row["id"])) for row in rows]}
        return CallToolResult(
            content=[
                TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
            ],
            structuredContent=data,
        )

    @api.tool()
    async def session_history(run_id: str, after: int = 0, limit: int = 20):
        """Read the run's accepted command keys, original arguments and status. Page by next_after. Consult recover_command for a pending or final outcome. History issues no instrument action."""
        query = urlencode(dict(after=after, limit=limit))
        return reply(run_id, await console.request(console.path(run_id) + "/command-history?" + query))

    @api.tool()
    async def recover_command(run_id: str, key: str, include_preview: bool = False):
        """Recover one saved command and its original receipt after reconnect or console restart, without resending it. include_preview retrieves an originally attached specimen PNG. outcome_unknown requires fresh independent checks before deciding on any new action."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise ValueError("Use the original command key for this run.")
        packet = await console.request(console.path(run_id) + "/command-history?" + urlencode({"key": key}))
        image = None
        if include_preview:
            command = packet["command"]
            frame = (command or {}).get("receipt", {}).get("frame")
            if not isinstance(frame, str) or not FRAME.fullmatch(frame):
                raise ValueError("This command has no archived specimen preview to retrieve.")
            image = await console.request(console.path(run_id) + "/image/" + frame, image=True)
        return reply(run_id, packet, image)

    @api.tool()
    async def open_session(
        goal: str,
        seed: int = 7,
        backend: Literal["twin", "firmware", "installed"] | None = None,
        stand: Literal["reference", "gemko"] = "reference",
        cassette: bool = False,
        beam_reference: bool = False,
    ):
        """Open a session for a public goal. Use backend='installed' for configured instrument services, or stand='gemko', cassette=True for the modeled six-slot stand. Opt into the separately calibrated simulated AX08 using beam_reference=True."""
        run = (
            await console.request(
                "/api/runs",
                dict(
                    source="agent",
                    goal=goal,
                    seed=seed,
                    stand=stand,
                    backend=backend
                    or ("firmware" if stand == "gemko" or cassette else "twin"),
                    cassette=cassette,
                    beam_reference=beam_reference,
                ),
            )
        )["run"]
        return reply(run["id"], run)

    @api.tool()
    async def read_pose(run_id: str, key: str, reason: str):
        """Read fresh stage, focus and objective state. On an instrument with fitted iris and selector readers, returns each measured position, uncertainty and eligibility for motor control, including faults visible after manual use. Keys identify one intention."""
        return reply(run_id, await console.command(run_id, key, "read", reason))

    @api.tool()
    async def observe_handwheel(run_id: str, key: str, reason: str, axis: str, duration_ms: int = 1500):
        """Passively watch a fitted clutch and spindle encoder for 100–15000 ms. Reports sampled changes, the controller's latched event counter, and whether the commissioned position is still valid. Inspectable while the motor is inhibited."""
        return reply(run_id, await console.command(run_id, key, "observe_handwheel", reason, axis=axis, duration_ms=duration_ms))

    @api.tool()
    async def read_loader_dock(run_id: str, key: str, reason: str):
        """Read the loader's XY dock target, capture tolerance and whether its registration matches the installed microscope."""
        return reply(
            run_id, await console.command(run_id, key, "read_loader_dock", reason)
        )

    @api.tool()
    async def read_stage_workspace(run_id: str, key: str, reason: str):
        """Read the calibrated X/Y travel rectangle and drift from both enrolled gateways. Coordinates and distances are in millimetres."""
        return reply(
            run_id, await console.command(run_id, key, "read_stage_workspace", reason)
        )

    @api.tool()
    async def inspect_metric_field(
        run_id: str,
        key: str,
        reason: str,
        frame_keys: list[str],
        minimum_drop: float = 0.12,
        box: list[int] | None = None,
        reference_key: str | None = None,
    ):
        """Inspect compact dark features in two waypoint-bound specimen exposures. minimum_drop is a fraction of full ADC range. An optional reference field key checks whether the strongest feature was independently seen again using background texture. Returns original frame IDs and measured XY."""
        options = {}
        if box is not None:
            options["box"] = box
        if reference_key is not None:
            options["reference_key"] = reference_key
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "inspect_metric_field",
                reason,
                frame_keys=frame_keys,
                minimum_drop=minimum_drop,
                **options,
            ),
        )

    @api.tool()
    async def position_stage(run_id: str, key: str, reason: str, x_mm: float, y_mm: float, tolerance_mm: float):
        """Approach an absolute stage-carriage waypoint within a radial tolerance in mm. Requires the qualified parked instrument. Each bounded motor train has independent before and after measurements, including after a manual handover."""
        result = await console.command(
            run_id, key, "position_stage", reason,
            x_mm=x_mm, y_mm=y_mm, tolerance_mm=tolerance_mm,
        )
        return reply(run_id, result)

    @api.tool()
    async def measure_stage_datum(run_id: str, key: str, reason: str, axis: Literal["AX03", "AX04"] | None = None):
        """Photograph the fixed and carriage targets on the instrument to measure physical X/Y in millimetres. With a fitted AX03 or AX04 rotor head also bracket both photographs with direct electrical-phase readings. Works with unreferenced stage drives and an unmarked or absent slide. Acquires measurements with the motors off."""
        return reply(run_id, await console.command(run_id, key, "measure_stage_datum", reason,
                                                   **({"axis": axis} if axis is not None else {})))

    @api.tool()
    async def photograph_stage_landmark(run_id: str, key: str, reason: str, registration_run: str, registration_key: str):
        """Locate the permanently marked field against a saved stage calibration using two fresh camera exposures. Reports native pixel displacement with both XY motors off. A re-engaged clutch with a lost motor datum is eligible for observation."""
        return reply(run_id, await console.command(run_id, key, "photograph_stage_landmark", reason,
                                                    registration_run=registration_run, registration_key=registration_key))

    @api.tool()
    async def read_control_image(
        run_id: str,
        key: str,
        reason: str,
        control: Literal["iris_pct", "beam_path"],
        index: int = 2,
    ):
        """Observe the fitted control and return an original 3264×2448 JPEG from this new two-frame measurement. Use index 1 or 2. Does not turn the control or open the specimen shutter. A control can be inhibited for motion and still supply a valid image."""
        result = await console.command(
            run_id, key, "read_control_image", reason, control=control, index=index
        )
        photo = result["control_image"]
        name = photo["file"]
        if (
            not re.fullmatch(r"[0-9a-f]{64}\.jpg", name)
            or name != photo["sha256"] + ".jpg"
        ):
            raise ValueError("Unexpected control-camera image name.")
        data = await console.request(
            console.path(run_id) + "/control-images/" + name, image="jpeg"
        )
        if hashlib.sha256(data).hexdigest() != photo["sha256"]:
            raise ValueError("The control-camera image differs from its acquisition.")
        return reply(run_id, result, data, mime="image/jpeg")

    @api.tool()
    async def find_and_load_slide(run_id: str, key: str, reason: str, slide_uid: str):
        """Physically search a parked enrolled cassette for one printed UID. A match stays on the stage. Replaying this key returns the historical result."""
        result = await console.command(
            run_id, key, "find_and_load_slide", reason, slide_uid=slide_uid
        )
        if result["slide_selection"]["status"] != "loaded":
            return reply(run_id, result)
        frame = result["slide_identity"]["source_images"][0]["frame"]
        if not FRAME.fullmatch(frame):
            raise ValueError("Unexpected label camera artifact path")
        pixels = await console.request(
            console.path(run_id) + "/image/" + frame, image=True
        )
        return reply(run_id, result, pixels)

    @api.tool()
    async def read_slide_identity(run_id: str, key: str, reason: str):
        """Verify the seated glass UID with the independent parked label camera. Returns its actual exposure plus historical custody and image receipts."""
        result = await console.command(run_id, key, "read_slide_identity", reason)
        frame = result["slide_identity"]["source_images"][0]["frame"]
        if not FRAME.fullmatch(frame):
            raise ValueError("Unexpected label camera artifact path")
        image = await console.request(
            console.path(run_id) + "/image/" + frame, image=True
        )
        return reply(run_id, result, image)

    @api.tool()
    async def measure_gauge(run_id: str, key: str, reason: str, identity_key: str):
        """Measure two etched rings along the certified ruling on a physically identified slide. Supply the successful slide search or optical read key. Acquires three fresh raw exposures."""
        result = await console.command(
            run_id, key, "measure_gauge", reason, identity_key=identity_key
        )
        frame = result["gauge_measurement"]["samples"][-1]["frame"]
        if not FRAME.fullmatch(frame):
            raise ValueError("Unexpected gauge exposure path.")
        pixels = await console.request(
            console.path(run_id) + "/image/" + frame, image=True
        )
        return reply(run_id, result, pixels)

    @api.tool()
    async def read_objective_identity(run_id: str, key: str, reason: str):
        """Read the installed barrel code and physical seat, including the fresh raw optical bursts."""
        return reply(
            run_id,
            await console.command(run_id, key, "read_objective_identity", reason),
        )

    @api.tool()
    async def read_focus_reference(run_id: str, key: str, reason: str):
        """Sample the installed optical focus flag. Use a new key for a fresh reading; replay returns historical evidence."""
        return reply(run_id, await console.command(run_id, key, "focus_read", reason))

    @api.tool()
    async def home_focus(run_id: str, key: str, reason: str):
        """Find the installed optical focus datum from the witnessed park band. Reuse the key when pending."""
        return reply(run_id, await console.command(run_id, key, "home_focus", reason))

    @api.tool()
    async def park_field_focus(run_id: str, key: str, reason: str):
        """Return the loaded dry slide to its registered focus park before XY travel. Checks the physical park contact, loader clearance and carriage witnesses."""
        return reply(
            run_id, await console.command(run_id, key, "park_field_focus", reason)
        )

    @api.tool()
    async def autofocus(run_id: str, key: str, reason: str):
        """Use fresh raw images to find and confirm focus for the current commissioned dry objective and slide."""
        return reply(run_id, await console.command(run_id, key, "autofocus", reason))

    @api.tool()
    async def jog(run_id: str, key: str, reason: str, axis: AXIS, revolutions: float):
        """Turn one knob by at most 0.75 revolution. Retry a relative move with the identical key and arguments."""
        return reply(
            run_id,
            await console.command(
                run_id, key, "jog", reason, axis=axis, revolutions=revolutions
            ),
        )

    @api.tool()
    async def drive_pod(run_id: str, key: str, reason: str, axis: str, pulses: int,
                        from_frame_key: str | None = None):
        """Move one installed rotary pod by signed microsteps inside its commissioned limits. For stage X/Y, supply a capture_stage_reference key to require matching witnessed slide custody, spindles and barrel at dispatch."""
        fields = {} if from_frame_key is None else {"from_frame_key": from_frame_key}
        return reply(
            run_id,
            await console.command(
                run_id, key, "drive", reason, axis=axis, pulses=pulses, **fields
            ),
        )

    @api.tool()
    async def set_objective(
        run_id: str, key: str, reason: str, magnification: Literal[4, 10, 20, 40]
    ):
        """Select a dry objective installed on this stand: reference 10×/20×, Gemko 4×/10×/40×. Read the resulting pose before selecting a new focus range."""
        return reply(
            run_id,
            await console.command(
                run_id, key, "objective", reason, magnification=magnification
            ),
        )

    @api.tool()
    async def set_optic(
        run_id: str,
        key: str,
        reason: str,
        control: Literal["brightness_pct", "iris_pct", "beam_path", "condenser_mm"],
        value: float | Literal["camera", "ocular"],
    ):
        """Position AX06 lamp (0–100%), AX07 iris (20–100%), AX08 selector (camera/ocular), or AX09 condenser (−2…2 mm). Capture an image to assess the effect."""
        return reply(
            run_id,
            await console.command(
                run_id, key, "optic", reason, control=control, value=value
            ),
        )

    @api.tool()
    async def remember_observation(
        run_id: str,
        key: str,
        reason: str,
        topic: str,
        note: str,
        evidence_keys: list[str],
    ):
        """Save a finding under a topic for this instrument. Cite one to eight completed camera, inventory, pose or motion command keys from the same run."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "remember",
                reason,
                topic=topic,
                note=note,
                evidence_keys=evidence_keys,
            ),
        )

    @api.tool()
    async def recall_observations(run_id: str, key: str, reason: str, topic: str = ""):
        """Read up to 20 recent findings with their source run and evidence. Supply an exact topic or leave it empty for all topics."""
        return reply(
            run_id, await console.command(run_id, key, "recall", reason, topic=topic)
        )

    @api.tool()
    async def read_inventory(run_id: str, key: str, reason: str):
        """Read the six slots, stage, gripper, current transfer tick and registered slide identities in cassette mode."""
        return reply(run_id, await console.command(run_id, key, "inventory", reason))

    @api.tool()
    async def transfer_slide(
        run_id: str,
        key: str,
        reason: str,
        direction: Literal["load", "return"],
        slide_id: str,
        slot_number: int,
        expected_tick: int,
    ):
        """Park the optics, then move a registered slide between its slot and the stage. Supply the tick from read_inventory. Replay the same key after a lost reply."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "transfer",
                reason,
                direction=direction,
                slide_id=slide_id,
                slot_number=slot_number,
                expected_tick=expected_tick,
            ),
        )

    @api.tool()
    async def capture(run_id: str, key: str, reason: str, at_stage_key: str | None = None):
        """Acquire one camera exposure as an MCP image. An optional completed position_stage key binds the specimen image to the physical waypoint with fresh before/after carriage photographs. Replays return the original exposure."""
        waypoint = {"at_stage_key": at_stage_key} if at_stage_key is not None else {}
        return await camera_image(run_id, key, "capture", reason, **waypoint)

    @api.tool()
    async def capture_at_exposure(run_id: str, key: str, reason: str, exposure_us: int):
        """Capture one installed raw frame at a chosen manual exposure in µs. read_pose supplies the camera range. The camera restores its calibrated default and returns the measured exposure plus the restoration receipt."""
        return await camera_image(
            run_id, key, "capture_at_exposure", reason, exposure_us=exposure_us
        )

    @api.tool()
    async def annotate_specimen(run_id: str, key: str, reason: str, frame_key: str, frame_id: str,
                                source_sha256: str, points: list[dict]):
        """Mark one accepted capture with labeled agent observations, without moving or taking another exposure. Each point has x, y in native column/row pixel centers and a short label. Use the key and original frame ID and digest of capture, capture_at_exposure or capture_stage_reference. The operator can inspect the marks on that exact image."""
        return reply(run_id, await console.command(run_id, key, "annotate_specimen", reason,
                      frame_key=frame_key, frame_id=frame_id, source_sha256=source_sha256, points=points))

    @api.tool()
    async def inspect_specimen_region(run_id: str, frame_id: str, source_sha256: str,
                                      x: int, y: int, width: int, height: int):
        """Read an accepted installed-camera exposure at native resolution, even after the run ends. Use sensor.frame_id and sensor.sha256 from capture. Coordinates are columns and rows in the stored image, beginning at zero. Each tile is at most 1024 × 1024. The lossless PNG stores each ADC count left-shifted by png_left_shift. region_fourcc gives its first 2 × 2 photosites. Acquires no new frame."""
        if not re.fullmatch(r"[a-f0-9]{32}", frame_id) or not re.fullmatch(r"[a-f0-9]{64}", source_sha256):
            raise ValueError("Use the native frame ID and SHA-256 from the capture.")
        path = f"{console.path(run_id)}/specimen-region/{frame_id}/{source_sha256}"
        data = await console.request(f"{path}?x={x}&y={y}&width={width}&height={height}")
        region = data["region"]
        png = base64.b64decode(data["png_base64"], validate=True)
        if (region["box_xywh"] != [x, y, width, height] or region["frame_id"] != frame_id
                or region["source_sha256"] != source_sha256
                or hashlib.sha256(png).hexdigest() != region["png_sha256"]):
            raise ValueError("The returned specimen region differs from the requested exposure.")
        return reply(run_id, region, png)

    async def camera_image(run_id, key, action, reason, **fields):
        result = await console.command(run_id, key, action, reason, **fields)
        frame = result["frame"]
        if not FRAME.fullmatch(frame):
            raise ValueError("Unexpected camera artifact path")
        pixels = await console.request(
            console.path(run_id) + "/image/" + frame, image=True
        )
        return reply(run_id, result, pixels)

    @api.tool()
    async def capture_stage_reference(
        run_id: str, key: str, reason: str, exposure_us: int | None = None
    ):
        """Capture a native frame with witnessed slide, optics and stage pose. An optional exposure in µs also verifies the integration and restores the fixed setting."""
        fields = {} if exposure_us is None else {"exposure_us": exposure_us}
        return await camera_image(run_id, key, "stage_frame", reason, **fields)

    @api.tool()
    async def verify_beam_path(run_id: str, key: str, reason: str):
        """Measure AX08 camera/ocular transmission and challenge the camera return on the qualified target. Returns source evidence and final camera preview."""
        return await camera_image(run_id, key, "verify_beam_path", reason)

    @api.tool()
    async def tune_field_optics(run_id: str, key: str, reason: str):
        """Compare the commissioned iris and condenser settings on a registered high-contrast target. Returns the measured settings, repeat exposures and final image."""
        return await camera_image(run_id, key, "tune_field_optics", reason)

    @api.tool()
    async def adjust_illumination(
        run_id: str,
        key: str,
        reason: str,
        target_fraction: float,
        tolerance_fraction: float = 0.04,
    ):
        """Adjust the installed lamp to a requested median fraction of native camera range at fixed exposure. Returns source frames and the final image."""
        return await camera_image(
            run_id,
            key,
            "adjust_illumination",
            reason,
            target_fraction=target_fraction,
            tolerance_fraction=tolerance_fraction,
        )

    @api.tool()
    async def calibrate_stage(
        run_id: str, key: str, reason: str, frame_keys: list[str]
    ):
        """Measure image pixels per spindle pulse. Supply six stage reference keys in order: origin, X probe, origin, Y probe, origin, independent combined XY probe in the sampled rectangle."""
        return reply(
            run_id,
            await console.command(
                run_id, key, "calibrate_stage", reason, frame_keys=frame_keys
            ),
        )

    @api.tool()
    async def plan_stage_shift(
        run_id: str,
        key: str,
        reason: str,
        registration_run: str,
        registration_key: str,
        frame_keys: list[str],
        delta_x_px: float,
        delta_y_px: float,
    ):
        """Verify a saved map with two new reference frames spanning a combined XY move. Return signed pulses for the requested image shift from the last frame. Leaves the motors idle."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "plan_stage_shift",
                reason,
                registration_run=registration_run,
                registration_key=registration_key,
                frame_keys=frame_keys,
                delta_x_px=delta_x_px,
                delta_y_px=delta_y_px,
            ),
        )

    @api.tool()
    async def locate_stage_landmark(
        run_id: str,
        key: str,
        reason: str,
        registration_run: str,
        registration_key: str,
        frame_key: str,
    ):
        """Locate a qualified unique slide mark in a stationary reference exposure before considering stage motion. Returns measured field position and provisional local bounds. Sends no motor command."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "locate_stage_landmark",
                reason,
                registration_run=registration_run,
                registration_key=registration_key,
                frame_key=frame_key,
            ),
        )

    @api.tool()
    async def recover_stage_shift(
        run_id: str,
        key: str,
        reason: str,
        registration_run: str,
        registration_key: str,
        frame_keys: list[str],
        delta_x_px: float,
        delta_y_px: float,
    ):
        """Recheck a fitted slide's unique field landmark after suspected manual movement. Supply five ordered stage reference exposure keys (rest, X probe, X return, Y probe, Y return) from the independently allowed working area. Produces a measured shift plan without sending motion."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "recover_stage_shift",
                reason,
                registration_run=registration_run,
                registration_key=registration_key,
                frame_keys=frame_keys,
                delta_x_px=delta_x_px,
                delta_y_px=delta_y_px,
            ),
        )

    @api.tool()
    async def verify_stage_shift(
        run_id: str, key: str, reason: str, plan_key: str, observed_frame_key: str
    ):
        """Compare a planned move with the next witnessed raw image. Returns achieved image displacement, error and source acquisition IDs."""
        return reply(
            run_id,
            await console.command(
                run_id,
                key,
                "verify_stage_shift",
                reason,
                plan_key=plan_key,
                observed_frame_key=observed_frame_key,
            ),
        )

    @api.tool()
    async def finish_session(run_id: str, key: str, summary: str):
        """Finish the run and save a concise public summary supported by observations."""
        return reply(run_id, await console.command(run_id, key, "finish", summary))

    @api.tool()
    async def stop_session(run_id: str):
        """Ask the local console to stop this run at its next command boundary."""
        return reply(
            run_id, (await console.request(console.path(run_id) + "/stop", {}))["run"]
        )

    return api


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    args = parser.parse_args()
    server(args.url).run(transport="stdio")


if __name__ == "__main__":
    main()
