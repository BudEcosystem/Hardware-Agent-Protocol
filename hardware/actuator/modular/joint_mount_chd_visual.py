"""Use a blinded camera exposure as the XY measurement for the simulated pickup."""

import asyncio
import base64
from hashlib import sha256
from io import BytesIO
import json
import math
import re
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rack_bead_focus import Inspection, Inconclusive, FocusBracketError

PROMPT = (
    "Locate the center of the dominant isolated fluorescent bead in this microscope image. "
    "Use the printed native-pixel rulers, increasing X to the right, Y down. The center of pixel "
    "(0,0) is at the tick marked 0 on each axis. Estimate X and Y to the nearest half pixel. "
    "If the field is blank or contains no uniquely dominant compact bead, return hold. "
    "Return JSON with status (located or hold), x and y (use zero on hold)."
)
SCHEMA = dict(
    type="object",
    additionalProperties=False,
    required=["status", "x", "y"],
    properties=dict(
        status=dict(type="string", enum=["located", "hold"]),
        x=dict(type="number"),
        y=dict(type="number"),
    ),
)


def render(raw):
    with Image.open(BytesIO(raw)) as image:
        a = np.asarray(image, dtype=float)
    if a.shape != (48, 48) or a.max() > 4095 or a.min() < 0:
        raise ValueError("expected native 48 by 48 12-bit frame")
    # One linear contrast stretch across the observed frame. Preserve X,Y, no spot annotation.
    floor, top = float(np.median(a)), float(a.max())
    v = np.uint8(np.clip(np.rint((a - floor) * 255 / max(1, top - floor)), 0, 255))
    step, start = 12, 45
    out = Image.new("RGB", (650, 650), "#20282d")
    out.paste(
        Image.fromarray(v).resize((48 * step, 48 * step), Image.Resampling.NEAREST),
        (start, start),
    )
    draw = ImageDraw.Draw(out)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 15)
    for i in range(48):
        at = start + i * step + step // 2
        length = 8 if i % 4 == 0 else 3
        draw.line((at, start - length, at, start - 1), fill="white")
        draw.line((start - length, at, start - 1, at), fill="white")
        if i % 4 == 0:
            draw.text((at, start - 11), str(i), font=font, fill="white", anchor="mb")
            draw.text((start - 11, at), str(i), font=font, fill="white", anchor="rm")
    buf = BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


async def locate(preview, model):
    content = [
        dict(type="text", text=PROMPT),
        dict(
            type="image",
            source=dict(
                type="base64",
                media_type="image/png",
                data=base64.b64encode(preview).decode(),
            ),
        ),
    ]
    message = dict(type="user", message=dict(role="user", content=content))
    with TemporaryDirectory() as cwd:
        proc = await asyncio.create_subprocess_exec(
            "claude",
            "-p",
            "--model",
            model,
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--settings",
            '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--no-session-persistence",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--json-schema",
            json.dumps(SCHEMA),
            "--system-prompt",
            "Read the supplied microscope image.",
            cwd=cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate((json.dumps(message) + "\n").encode()), 120
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
    if proc.returncode:
        raise RuntimeError(
            f"Claude vision command exited {proc.returncode} ({len(stderr)} stderr bytes)"
        )
    results = [
        event
        for line in stdout.splitlines()
        if (event := json.loads(line)).get("type") == "result"
    ]
    if len(results) != 1:
        raise ValueError("expected one completed visual result")
    reply = results[0]
    result = reply.get("structured_output")
    if reply.get("is_error"):
        raise RuntimeError("visual inference failed")
    check_measurement(result)
    return dict(
        provider="claude-code",
        model=model,
        resolved_models=list(reply["modelUsage"]),
        result_id=reply["uuid"],
        usage=reply["usage"],
        visual_measurement=result,
        preview_sha256=sha256(preview).hexdigest(),
        prompt=PROMPT,
    )


def check_measurement(result):
    if not isinstance(result, dict) or result.get("status") not in ("located", "hold"):
        raise ValueError("missing structured camera measurement")
    if any(
        type(result.get(k)) not in (int, float)
        or not math.isfinite(result[k])
        or not 0 <= result[k] <= 47
        for k in ("x", "y")
    ):
        raise ValueError("invalid camera coordinates")


COARSE_PROMPT = (
    "What are the X and Y coordinates of the brightest spot, using the printed rulers?"
)


def coarse_coordinates(text):
    # A single explicit X and Y or a single coordinate pair constitute a reading.
    # Multiple proposed positions or prose without coordinates yield a hold.
    number = r"(-?\d+(?:\.\d+)?)"
    values = []
    for axis in ("x", "y"):
        matches = re.findall(
            r"\b" + axis + r"(?:[ -]coordinate)?\s*[:=]\s*" + number, text, re.I
        )
        if len(matches) == 1:
            values.append(float(matches[0]))
        elif matches:
            return dict(status="hold", x=0, y=0)
    if not values:
        pairs = re.findall(r"\(\s*" + number + r"\s*,\s*" + number + r"\s*\)", text)
        if len(pairs) == 1:
            values = list(map(float, pairs[0]))
    if len(values) != 2 or not all(0 <= v <= 47 for v in values):
        return dict(status="hold", x=0, y=0)
    return dict(status="located", x=values[0], y=values[1])


async def local_locate(preview, model, *, coarse=False):
    from ollama_decision import chat, receipt

    prompt = COARSE_PROMPT if coarse else PROMPT
    reply = await chat(
        dict(
            model=model,
            stream=False,
            **({} if coarse else {"format": SCHEMA}),
            options=dict(temperature=0, seed=42, num_ctx=4096, num_predict=128),
            messages=[
                dict(
                    role="user",
                    content=prompt,
                    images=[base64.b64encode(preview).decode()],
                )
            ],
        )
    )
    response = reply["message"]["content"]
    result = coarse_coordinates(response) if coarse else json.loads(response)
    check_measurement(result)
    return dict(
        **receipt(reply),
        model=model,
        reply=reply,
        visual_measurement=result,
        preview_sha256=sha256(preview).hexdigest(),
        prompt=prompt,
    )


class ImageInspection(Inspection):
    def __init__(
        self,
        op,
        *,
        folder,
        local_focus=False,
        localizer=None,
        native_refinement=False,
        confirm_axes=False,
        **inspection_options,
    ):
        super().__init__(op, **inspection_options)
        self.folder = folder
        self.local_focus = local_focus
        self.localizer = localizer
        self.native_refinement = native_refinement
        self.confirm_axes = confirm_axes

    async def focus(self, positions, stage):
        if self.local_focus and stage == "refine":
            # Keep seven distinct samples inside the commissioned travel. Reuse
            # only the coarse center, since the stage may have moved since survey.
            center = float(np.clip(self.dials["focus"], -36, 36))
            local = [center + offset for offset in range(-24, 25, 8)]
            try:
                await super().focus(local, stage)
                return
            except FocusBracketError:
                # A camera/drive fault must propagate without a further move.
                for row in self.samples[-7:]:
                    row["stage"] = "local bracket insufficient"
        await super().focus(positions, stage)

    async def locate(self, model, trace):
        frame = self.last
        try:
            raw = (self.folder / "frames" / (frame["frame_id"] + ".png")).read_bytes()
        except OSError as exc:
            raise Inconclusive(
                "camera frame unavailable for visual stage control"
            ) from exc
        if sha256(raw).hexdigest() != frame["sha256"]:
            raise Inconclusive("camera pixels differ from the HMS frame receipt")
        preview = render(raw)
        path = self.folder / "visual-inputs" / (frame["frame_id"] + ".png")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(preview)
        try:
            receipt = await (self.localizer or locate)(preview, model)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            # An unavailable or malformed provider reply supplies no stage position.
            raise Inconclusive(
                f"no usable visual reading for {frame['frame_id']} ({type(exc).__name__})"
            ) from exc
        if self.native_refinement:
            from joint_mount_chd_native_spot import refine

            receipt["coarse_measurement"] = receipt["visual_measurement"]
            receipt["visual_measurement"], receipt["native_spot_fit"] = refine(
                raw, receipt["coarse_measurement"]
            )
        trace.append(
            dict(**receipt, frame_id=frame["frame_id"], source_sha256=frame["sha256"])
        )
        response = receipt["visual_measurement"]
        if (
            self.confirm_axes
            and receipt.get("native_spot_fit", {}).get("reason")
            == "model and native positions differ"
        ):
            from joint_mount_chd_axis_readout import confirm_position

            return await confirm_position(self, model, raw, frame, trace)
        if response["status"] == "hold":
            raise Inconclusive("visual localizer held the field")
        return [response["x"], response["y"]]
