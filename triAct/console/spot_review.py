"""Recompute a completed optical-witness inspection from its archived original photosites."""

import argparse
import json
from pathlib import Path

import numpy as np

from .camera_focus import native_pixels
from .gauge_measurement import match_glass
from .spot_cassette import empty_stage
from .spot_inspection import stable_optics_and_camera
from .spot_vision import FieldQuality, classify, features
from triAct.loader.identity.codes import decode


def replay(run_directory, result):
    if result["run_id"] != run_directory.name or len(result["frames"]) != 5:
        raise ValueError(
            "Select the five-exposure inspection's original run directory."
        )
    events = [
        json.loads(s)
        for s in (run_directory / "events.jsonl").read_bytes().splitlines()
    ]
    frames, views = [], []
    for header, key in zip(result["frames"], result["capture_keys"], strict=True):
        (event,) = (
            e
            for e in events
            if e.get("kind") == "frame" and e.get("command_key") == key
        )
        meta = event["sensor"]
        if (
            header["source_sha256"] != meta["sha256"]
            or header["operation_id"] != meta["operation_id"]
            or header["frame_id"] != event["frame_id"]
            or header["source_event"] != event["seq"]
        ):
            raise ValueError("The inspection and recorded exposure disagree.")
        full = native_pixels(run_directory / event["raw_frame"], meta)
        x, y, w, h = header["box_xywh"]
        views.append(
            features(full[y : y + h, x : x + w], header, result["minimum_drop"])
        )
        frames.append(event)
    stable_optics_and_camera(frames)
    if result.get("rejected_exposures"):
        (trial,) = result["rejected_exposures"]
        (source,) = (
            e
            for e in events
            if e["kind"] == "frame" and e.get("command_key") == trial["command_key"]
        )
        meta = source["sensor"]
        receipt = trial["source"]
        if (
            meta["sha256"] != receipt["source_sha256"]
            or source["frame_id"] != receipt["frame_id"]
            or source["seq"] >= frames[0]["seq"]
            or source["stage_reference"] != frames[0]["stage_reference"]
            or any(
                f["sensor"]["exposure_us"] != result["selected_exposure_us"]
                for f in frames
            )
        ):
            raise ValueError(
                "The rejected exposure or subsequent trial settings disagree."
            )
        original = native_pixels(run_directory / source["raw_frame"], meta)
        x, y, w, h = receipt["box_xywh"]
        try:
            features(original[y : y + h, x : x + w], receipt, result["minimum_drop"])
        except FieldQuality as error:
            if str(error) != trial["reason"] or not error.exposure_multiplier:
                raise ValueError(
                    "Original pixels do not reproduce the need to adjust exposure."
                ) from error
        else:
            raise ValueError("The original field passed the exposure check.")
    again = classify(*views)
    if again["marks"] != result["marks"]:
        raise ValueError("The reanalyzed mark identities or positions differ.")
    for a, b in zip(again["texture"], result["texture"], strict=True):
        np.testing.assert_allclose(
            a["shift_xy_px"], b["shift_xy_px"], rtol=0, atol=1e-5
        )
    ax = result["probe"]["axis"]
    positions = [f["stage_reference"]["spindles"][ax] for f in frames]
    if positions != [
        result["probe"][s]
        for s in ("origin", "origin", "displaced", "displaced", "returned")
    ]:
        raise ValueError(
            "Archived readback disagrees with the reported stage challenge."
        )
    if result.get("annotation"):
        (event,) = (
            e
            for e in events
            if e["kind"] == "annotation"
            and e.get("specimen_annotation", {}).get("frame_id")
            == frames[0]["frame_id"]
            and e.get("command_key")
            == result["capture_keys"][-1].removesuffix("return-image") + "marks"
        )
        annotation = event["specimen_annotation"]
        names = {
            "moves_with_glass": "Moves with glass",
            "image_fixed": "Image-fixed",
            "inconclusive": "Unresolved",
        }
        points = [
            dict(x=m["xy"][0], y=m["xy"][1], label=names[m["classification"]])
            for m in again["marks"]
        ]
        if (
            annotation != result["annotation"]
            or annotation["points"] != points
            or annotation["source_sha256"] != frames[0]["sensor"]["sha256"]
        ):
            raise ValueError("Recorded point labels disagree with the native analysis.")
    return views


def replay_cassette(folder, result):
    """Replay a completed cassette survey, including independent label reads and handoffs."""
    events = [
        json.loads(line) for line in (folder / "events.jsonl").read_bytes().splitlines()
    ]
    seen, frame_ids = set(), set()
    if result["status"] != "returned" or result["stage"] or not result["shelves"]:
        raise ValueError("Select a completed survey with returned glasses.")
    initial = next(
        e["loader"]
        for e in events
        if e.get("command_key", "").endswith("-inventory") and e.get("loader")
    )
    revision = initial["revision"]
    for shelf in result["shelves"]:
        term = shelf["inspection"]
        key = term["identity_key"]
        (label,) = (
            e["slide_identity"]
            for e in events
            if e.get("command_key") == key and "slide_identity" in e
        )
        loaded, returned = (
            next(
                e["loader"]
                for e in events
                if e["kind"] == "move"
                and e.get("command_key") == key.removesuffix("identity") + name
            )
            for name in ("load", "return")
        )
        match_glass(label, loaded)
        if (
            not empty_stage(returned)
            or returned["slots"] != initial["slots"]
            or not (returned["revision"] == shelf["returned_revision"] == revision + 2)
            or loaded["revision"] != revision + 1
            or label["source_slot"] != shelf["slot"]
            or not label["slide_uid"] == shelf["slide_uid"] == term["slide_uid"]
            or term["slide_uid"] in seen
        ):
            raise ValueError("Conflicting glass identity or custody.")
        seen.add(term["slide_uid"])
        revision = returned["revision"]
        if len(label["source_images"]) != 2:
            raise ValueError("The independent label exposure pair is missing.")
        for image, observation in zip(
            label["source_images"], label["raw_frames"], strict=True
        ):
            path = folder / image["raw_frame"]
            meta = json.loads(path.with_suffix(".json").read_bytes())
            pixels = native_pixels(path, meta)
            uid = decode(
                pixels,
                meta["valid_bits"],
                [0, 0, 1, 1],
                registration=observation["corners_px"],
            )["slide_uid"]
            if (
                uid != term["slide_uid"]
                or meta["frame_id"] in frame_ids
                or not meta["frame_id"] == image["frame_id"] == observation["frame_id"]
                or not meta["sha256"] == image["pixel_sha256"] == observation["sha256"]
                or (meta["camera_id"], meta["serial"])
                != (label["camera_id"], label["camera_serial"])
            ):
                raise ValueError(
                    "The independently decoded label or camera receipt differs."
                )
            frame_ids.add(meta["frame_id"])
        replay(folder, term)
        for f in term["frames"]:
            (event,) = (
                e
                for e in events
                if e["kind"] == "frame" and e["frame_id"] == f["frame_id"]
            )
            match_glass(label, event["stage_reference"]["custody"])
            if f["frame_id"] in frame_ids:
                raise ValueError("A frame was attributed to more than one observation.")
            frame_ids.add(f["frame_id"])
    if revision != result["revision"]:
        raise ValueError("The final returned inventory revision differs.")


def figure(views, result, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Circle, Rectangle

    fig, panels = plt.subplots(1, 3, figsize=(12, 4.9), constrained_layout=True)
    bg, ink = "#faf9f6", "#20302d"
    fig.set_facecolor(bg)
    x, y, w, h = result["frames"][0]["box_xywh"]
    # One intensity scale across panels. Display cell averages; all coordinates
    # refer to the original stored sensor, including its odd-pixel offset.
    low, high = np.percentile(views[0]["cells"], [0.5, 99.5])
    shift = result["texture"][1]["shift_xy_px"]
    for ax, idx, title in zip(
        panels, (0, 2, 4), ("Starting field", "After the stage move", "After return")
    ):
        ax.imshow(
            views[idx]["cells"],
            cmap="gray",
            vmin=low,
            vmax=high,
            extent=(x - 0.5, x + 2 * (w // 2) - 0.5, y + 2 * (h // 2) - 0.5, y - 0.5),
        )
        ax.set_title(title, loc="left", fontweight="bold", color=ink)
        ax.set_xlabel("Native column", color=ink)
        ax.set_ylabel("Native row", color=ink)
        ax.tick_params(colors=ink, labelsize=8)
        for mark in result["marks"]:
            kind = mark["classification"]
            if kind == "inconclusive":
                continue
            xy = mark["shifted_observations"][0][kind] if idx == 2 else mark["xy"]
            if kind == "moves_with_glass":
                ax.add_patch(Circle(xy, 13, ec="#ffba54", fill=False, lw=2))
            else:
                ax.add_patch(
                    Rectangle(
                        (xy[0] - 12, xy[1] - 12), 24, 24, ec="#61e1ff", fill=False, lw=2
                    )
                )
    fig.suptitle(
        f"Optical witness glass   /   measured field shift ({shift[0]:+.1f}, {shift[1]:+.1f}) native px",
        fontsize=17,
        fontweight="bold",
        color=ink,
    )
    fig.legend(
        [
            Line2D(
                [],
                [],
                marker="o",
                color="#b07816",
                markerfacecolor="none",
                linestyle="none",
            ),
            Line2D(
                [],
                [],
                marker="s",
                color="#1787a4",
                markerfacecolor="none",
                linestyle="none",
            ),
        ],
        ["Moves with glass", "Image-fixed"],
        loc="outside lower center",
        ncol=2,
        frameon=False,
    )
    fig.savefig(path, dpi=150, facecolor=bg)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--figure", type=Path)
    args = parser.parse_args()
    result = json.loads(args.result.read_bytes())
    if "shelves" in result:
        if args.figure:
            parser.error("Select a single field for a figure.")
        replay_cassette(args.run_directory, result)
    else:
        views = replay(args.run_directory, result)
        if args.figure:
            figure(views, result, args.figure)
    print(result["summary"])
