"""Read two repeatable six-pixel strip measurements from three stationary shutters."""

import argparse
import asyncio
import json
import math
from functools import partial
from hashlib import sha256

import numpy as np
from joint_mount_chd_axis_readout import eligible
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_native_spot import refine
from joint_mount_chd_registered_focus import TrackedFocus
from joint_mount_chd_registered_spot import window
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from ollama_decision import chat, receipt
from rack_bead_focus import Inconclusive

LETTERS = "ABCDEFGHI"
GAP = 0.05


def strips(raws):
    if len(raws) != 3:
        raise ValueError("three exposures required")
    pixels = np.stack([decoded(b) for b in raws])
    signal = np.maximum(0, pixels - np.median(pixels, axis=(1, 2), keepdims=True))
    result = []
    for axis in (0, 1):
        line = signal.sum(axis=axis + 1)
        choices = []
        for start in (0, 3):
            edges = sorted({0, 48, *range(start, 48, 6)})
            profiles = np.stack(
                [line[:, lo:hi].sum(axis=1) for lo, hi in zip(edges, edges[1:])], axis=1
            )
            indices = np.argmax(profiles, axis=1)
            top = np.sort(profiles, axis=1)[:, -2:]
            gap = float(np.min((top[:, 1] - top[:, 0]) / np.maximum(1, top[:, 1])))
            if len(set(indices)) != 1 or gap < GAP:
                continue
            choices.append(
                dict(
                    edges=edges, counts=profiles.tolist(), gap=gap, bin=int(indices[0])
                )
            )
        if not choices:
            raise Inconclusive("no repeatable, separated strip on both axes")
        result.append(max(choices, key=lambda c: c["gap"]))
    return result


def prompt(meter):
    lines = [
        "The microscope integrated light into strips. For each axis identify the letter with the largest measured count. Return hold for an unreadable axis."
    ]
    for axis, m in zip("XY", meter, strict=True):
        entries = [
            f"{LETTERS[i]}={value:g}"
            for i, value in enumerate(np.median(m["counts"], axis=0))
        ]
        lines.append(axis + " counts: " + ", ".join(entries))
    return "\n".join(lines)


def assess(raws, meter, answer):
    xy = []
    for name, m in zip(("x", "y"), meter, strict=True):
        reported = answer.get(name)
        if reported != LETTERS[m["bin"]]:
            return dict(status="hold", x=0, y=0), dict(
                reason="model did not confirm both measured maxima"
            )
        i = m["bin"]
        xy.append((m["edges"][i] + m["edges"][i + 1] - 1) / 2)
    fits = [refine(b, dict(status="located", x=xy[0], y=xy[1])) for b in raws]
    if any(f["status"] != "located" for f, _ in fits):
        return dict(status="hold", x=0, y=0), dict(
            reason="native spot did not confirm all three shutters"
        )
    final = fits[-1][0]
    if any(
        math.hypot(f["x"] - final["x"], f["y"] - final["y"]) > 0.75 for f, _ in fits
    ):
        return dict(status="hold", x=0, y=0), dict(
            reason="native centroid moved during the burst"
        )
    return final, dict(
        reason="three shutter positions confirmed",
        coarse_xy=xy,
        shutters=[d for _, d in fits],
    )


async def consult(model, meter):
    names = [*LETTERS, "hold"]
    schema = dict(
        type="object",
        properties={a: dict(type="string", enum=names) for a in ("x", "y")},
        required=["x", "y"],
        additionalProperties=False,
    )
    question = prompt(meter)
    rr = await chat(
        dict(
            model=model,
            stream=False,
            format=schema,
            options=dict(seed=42, temperature=0, num_ctx=4096, num_predict=48),
            messages=[dict(role="user", content=question)],
        )
    )
    answer = json.loads(rr["message"]["content"])
    if (
        not isinstance(answer, dict)
        or set(answer) != {"x", "y"}
        or any(v not in names for v in answer.values())
    ):
        raise ValueError("invalid two-axis readout")
    return dict(**receipt(rr), reply=rr, strip_reading=answer, prompt=question)


class StripInspection(TrackedFocus):
    async def locate(self, model, trace):
        frame = self.last
        pose = dict(self.dials)
        fid = frame["frame_id"]

        def pixels(f):
            raw = (self.folder / "frames" / (f["frame_id"] + ".png")).read_bytes()
            if sha256(raw).hexdigest() != f["sha256"]:
                raise Inconclusive("strip input differs from camera receipt")
            return raw

        raw = pixels(frame)
        try:
            xy = await ImageInspection.locate(self, model, trace)
        except Inconclusive:
            self.require_healthy()
            reason = (
                trace[-1].get("native_spot_fit", {}).get("reason")
                if trace and trace[-1].get("frame_id") == fid
                else None
            )
            if reason not in self.fallback_reasons:
                raise
            call = next(
                c for c in reversed(self.op.calls) if c["name"] == "stream_frames"
            )
            burst = call["result"]
            if len(burst) != 3 or burst[-1] != frame:
                raise Inconclusive("strip readings lack the active camera burst")
            views = [pixels(f) for f in burst]
            evidence = dict(
                frame_ids=[f["frame_id"] for f in burst],
                frame_id=fid,
                source_sha256=frame["sha256"],
            )
            if reason == "model and native positions differ" and eligible(
                self.returned_focus, pose, self.score
            ):
                evidence["focus_reference"] = self.returned_focus
            elif self.anchor:
                anchor, previous = self.anchor
                views = [
                    window(
                        b,
                        previous,
                        anchor["xy"],
                        anchor["dials"],
                        pose,
                        calibrated_gain=True,
                    )[0]
                    for b in views
                ]
                evidence["tracking_anchor"] = anchor
            else:
                raise
            meter = strips(views)
            await self.verify_pose("strip measurement")
            try:
                entry = await consult(model, meter)
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                raise Inconclusive("unusable model strip reading") from exc
            fitted, detail = assess(views, meter, entry["strip_reading"])
            trace.append(
                dict(
                    **entry,
                    **evidence,
                    meter=meter,
                    confirmed_measurement=fitted,
                    confirmed_fit=detail,
                )
            )
            await self.verify_pose("strip measurement")
            if fitted["status"] != "located":
                raise Inconclusive(detail["reason"])
            xy = [fitted["x"], fitted["y"]]
        if self.anchor:
            from bead_volume import SCALE

            a = self.anchor[0]
            predicted = np.array(a["xy"]) - [
                SCALE[i] * (pose[k] - a["dials"][k])
                for i, k in enumerate(("stage_x", "stage_y"))
            ]
            if math.dist(xy, predicted) > 2.5:
                raise Inconclusive("new optical observation lost the tracked bead")
        self.anchor = (dict(frame_id=fid, xy=xy, dials=pose), raw)
        return xy


async def run(field, name):
    folder, profile = await selected_inspection(
        field,
        name,
        lambda _: partial(StripInspection, confirm_axes=False),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "strip-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "field",
        choices=(
            "zeiss-fs050",
            "zeiss-fs000",
            "zeiss-fw040",
            "liu-row-8",
            "zeiss-lls7",
        ),
    )
    cli.add_argument("name")
    a = cli.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        cli.error("invalid episode name")
    asyncio.run(run(a.field, a.name))
