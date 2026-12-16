"""Independent electrical contacts for native USB/loader test fixtures."""

import asyncio
import time
from pathlib import Path
from triAct.loader.endpoint import SENSOR


class ContactFixture:
    def __init__(self, contacts: Path, outputs: Path):
        self.sensor, self.output = Path(contacts), Path(outputs)
        self.bits = 0
        self.switch(
            on="chain rack x_clear y_slot index_valid jaw_open slot_glass clip_closed gate_closed braked io_healthy stage_safe stage_empty grip_empty"
        )

    def switch(self, off="", on=""):
        for name in off.split():
            self.bits &= ~(1 << SENSOR.index(name))
        for name in on.split():
            self.bits |= 1 << SENSOR.index(name)
        tmp = self.sensor.with_suffix(".tmp")
        tmp.write_text(str(self.bits))
        tmp.replace(self.sensor)

    async def key(self):
        self.switch(off="key")
        await asyncio.sleep(0.018)
        self.switch(on="key")
        await asyncio.sleep(0.018)

    async def wait_action(self, action, timeout=1.7):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.output.exists() and self.output.read_text().split()[:1] == [
                str(action)
            ]:
                return
            await asyncio.sleep(0.003)
        raise AssertionError(f"Native loader failed to command action {action}")

    async def wait_index_outputs(self, pins):
        path = self.output.with_name(self.output.name + ".index")
        end = time.monotonic() + 0.4
        while time.monotonic() < end:
            if path.exists() and path.read_text().strip() == str(pins):
                return
            await asyncio.sleep(0.002)
        raise AssertionError(f"Missing native index output request {pins}")

    async def sensors_for_transfer(self, loading, slot=2, *, start_timeout=1.7):
        # Independent contacts switched at each real output. No apparatus or optical feedback in this test.
        sequence = (
            [3, 4, 11, 6, 8, 1, 12, 2, 9, 5, 10, 7, 1]
            if loading
            else [3, 4, 2, 5, 8, 9, 1, 10, 3, 11, 6, 7, 1, 12]
        )
        for index, a in enumerate(sequence):
            await self.wait_action(a, timeout=start_timeout if index == 0 else 1.7)
            if a == 1:
                self.switch(off="x_stage x_slot", on="x_clear")
                if self.bits & (1 << SENSOR.index("grip_glass")):
                    self.switch(
                        off="slot_glass" if loading else "stage_glass",
                        on="slot_empty" if loading else "stage_empty",
                    )
            elif a in (2, 3):
                self.switch(off="y_slot y_stage", on="y_stage" if a == 2 else "y_slot")
            elif a == 4:
                old = (self.bits >> SENSOR.index("index_1")) & 7
                if old != slot - 1:
                    await self.wait_index_outputs(3)
                    self.switch(off="braked", on="brake_free")
                    await self.wait_index_outputs(7)
                    self.switch(off="index_valid index_1 index_2 index_4")
                    flags = ["index_valid"] + [
                        f"index_{n}" for n in (1, 2, 4) if (slot - 1) & n
                    ]
                    self.switch(on=" ".join(flags))
                    await self.wait_index_outputs(1)
                    self.switch(off="brake_free", on="braked")
            elif a == 5:
                self.switch(off="x_slot x_clear", on="x_stage")
                if loading:
                    self.switch(off="stage_empty", on="stage_glass")
            elif a == 6:
                self.switch(off="x_stage x_clear", on="x_slot")
                if not loading:
                    self.switch(off="slot_empty", on="slot_glass")
            elif a == 7:
                self.switch(off="jaw_grip grip_glass single", on="jaw_open grip_empty")
            elif a == 8:
                self.switch(off="jaw_open grip_empty", on="jaw_grip grip_glass single")
            elif a in (9, 10):
                self.switch(
                    off="clip_closed clip_open",
                    on="clip_open" if a == 9 else "clip_closed",
                )
            elif a in (11, 12):
                self.switch(
                    off="gate_closed gate_open",
                    on="gate_open" if a == 11 else "gate_closed",
                )
