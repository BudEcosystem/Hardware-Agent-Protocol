"""Compare the original and cable-dressed pickup at the same loaded home pose."""

import argparse
import asyncio
from functools import cached_property
from hashlib import sha256
import inspect
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(
        0, str(Path(__file__).resolve().parent / "workcell/microscope_acceptance")
    )
    import acceptance

    acceptance.sources()

from joint_mount_chd_harness_loads import (
    CASES,
    LAYOUT,
    CandidateLayout,
    dressed_xml,
    routes,
    spans,
)
from joint_mount_chd_mount_trial import SixJointPlant, run


class WiredPickup(SixJointPlant):
    @staticmethod
    def build_scene(layout):
        xml, groups = SixJointPlant.build_scene(layout)
        branches = routes(layout.to_spec())
        return dressed_xml(xml, layout, branches, *CASES["extra"]), groups


class WiredLayout(CandidateLayout):
    @cached_property
    def identity(self):
        # The scene's own name includes this identity. Hash the implementation
        # and its inputs without recursively compiling a scene for self.
        signature = [
            super().identity,
            CASES["extra"],
            inspect.getsource(dressed_xml),
            inspect.getsource(spans),
            [list(spans(self, b, CASES["extra"][1])) for b in routes(self.to_spec())],
        ]
        return sha256(json.dumps(signature, separators=(",", ":")).encode()).hexdigest()


async def acquire(folder):
    folder.mkdir(parents=True, exist_ok=False)
    for name, layout, plant_type in (
        ("original", CandidateLayout, SixJointPlant),
        ("extra", WiredLayout, WiredPickup),
    ):
        result = await run(4.81, 50, layout=layout.read(LAYOUT), plant_type=plant_type)
        (folder / f"home-{name}.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )
        print(name, result["operation"]["state"], result.get("choice"), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    asyncio.run(acquire(cli.parse_args().output))
