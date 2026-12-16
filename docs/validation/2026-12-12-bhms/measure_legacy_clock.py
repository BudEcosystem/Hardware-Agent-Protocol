"""Measure the delay of a local 10 ms timer during a burst of fixture load changes."""
import argparse
import asyncio
import json
from pathlib import Path

from run_legacy_lab import BENCH, Pan, World


async def measure(cooperative: bool, count: int):
    worlds = [World(BENCH, seed=6 + i, attach_arm=False) for i in range(count)]
    for world in worlds:
        pan = Pan(world)
        pan.coupon_g = 1.5
        pan.settled()

    async def tick(world):
        if cooperative:
            await world.advance(12)
        else:
            world.step(12)

    loop = asyncio.get_running_loop()
    delays = []
    start = loop.time()
    jobs = asyncio.gather(*(tick(world) for world in worlds))
    while not jobs.done():
        target = loop.time() + .01
        await asyncio.sleep(.01)
        delays.append(loop.time() - target)
    await jobs
    assert all(world.time_s == 12 for world in worlds)
    return {"stations": count, "cooperative": cooperative, "worldSeconds": 12, "intervalMs": 10,
            "durationMs": round(1000 * (loop.time() - start), 2), "maxLateMs": round(1000 * max(delays), 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=int, default=26, choices=range(1, 33))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    trials = [asyncio.run(measure(mode, args.stations)) for mode in (False, True)]
    args.output.write_text(json.dumps(trials, indent=2) + "\n")
