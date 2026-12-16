"""Plot apparent image motion during stage slip and measured GigE delivery times."""

import json
from pathlib import Path

import cv2
from matplotlib import pyplot as plt
import numpy as np


def read(path):
    return json.loads(path.read_bytes())


def plot_motion(ax, root):
    stage = (
        root / "stage-workorders/portable-udp-slip/indexed-offset-bright/stage-camera"
    )
    native = stage / "timed-focus"
    capture = read(native / "capture.json")
    request = read(stage / "camera-request.json")
    frames = capture["frames"]
    times = np.array(
        [
            (0.5 * (f["close_us"] + f["open_us"]) - capture["epoch_us"]) / 1000
            for f in frames
        ]
    )
    observations = request["frames"]
    sample_times = np.array([s["sim_s"] for s in observations])
    dial = [request["dials"][s["frame_id"]]["stage_x"] for s in observations]
    calibration = read(stage / "installed-stage-calibration.json")
    slope = calibration["matrix_px_per_degree"][0][0]
    predicted = slope * np.interp(times, (sample_times - sample_times[0]) * 1000, dial)
    pixels = [
        cv2.imread(str(native / f"{s['slot']}.png"), cv2.IMREAD_UNCHANGED).astype(
            np.float32
        )
        for s in frames
    ]
    mask = np.zeros_like(pixels[0], dtype=np.uint8)
    mask[6:-6, 6:-6] = 255
    measured = []
    for image in pixels:
        _, shift = cv2.findTransformECC(
            pixels[0],
            image,
            np.eye(2, 3, dtype=np.float32),
            cv2.MOTION_TRANSLATION,
            (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-6),
            mask,
            3,
        )
        measured.append(shift[0, 2])
    ax.axvspan(240, 260, color="#e7b55d", alpha=0.45, label="Imposed slip")
    ax.plot(
        times, predicted - predicted[0], label="Travel from stage dial", color="#157579"
    )
    ax.scatter(
        times, measured, label="Travel from received images", color="#49335e", s=14
    )
    ax.set(
        xlim=(170, 325),
        xlabel="Simulated camera time (ms)",
        ylabel="Image X travel (pixels)",
        title="20 ms slip during an X adjustment",
    )
    ax.legend(fontsize=8)


def plot_latency(ax, root):
    for mode, label, color in (
        ("default", "Default receiver", "#786382"),
        ("udp", "Direct UDP", "#157579"),
    ):
        delays = []
        for capture in (root / "stage-receiver").glob(
            f"[0-9]*-{mode}/timed-focus/capture.json"
        ):
            delays.extend(
                (f["receive_us"] - f["render_end_us"]) / 1000
                for f in read(capture)["frames"]
            )
        x = np.sort(delays)
        ax.plot(x, 100 * np.arange(1, len(x) + 1) / len(x), label=label, color=color)
    ax.set(
        xlabel="Render complete to receive (ms)",
        ylabel="Cumulative fraction of frames (%)",
        title="Native GigE frame delivery",
    )
    ax.legend(fontsize=8)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="shutter-coverage study directory")
    root = parser.parse_args().root
    fig, (motion, latency) = plt.subplots(
        1, 2, figsize=(9.8, 3.15), layout="constrained"
    )
    plot_motion(motion, root)
    plot_latency(latency, root)
    fig.savefig(root / "stage-workorders/stage-motion.png", dpi=185)
