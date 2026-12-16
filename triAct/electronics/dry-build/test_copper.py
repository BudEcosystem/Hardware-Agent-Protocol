"""The four-layer loader must reject missing inner, header-only, and incomplete track material."""

import re
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from copper import audit

BASE = Path(__file__).resolve().parents[2] / "loader/electronics"
PCB = BASE / "loader-carrier.kicad_pcb"
ARCHIVE = BASE / "fab/gerbers-drill.zip"
INNER = "loader-carrier-In1_Cu.g1"


class CopperMaterial(unittest.TestCase):
    def test_native_and_damaged_inner(self):
        self.assertEqual(audit(PCB, ARCHIVE)["In1.Cu"]["matched_segments"], 393)
        with tempfile.TemporaryDirectory() as td:
            for mode, reason in (
                ("missing", "Missing enabled"),
                ("empty", "Header-only"),
                ("truncated", "track strokes missing"),
            ):
                path = Path(td) / (mode + ".zip")
                with ZipFile(ARCHIVE) as src, ZipFile(path, "w") as out:
                    for member in src.namelist():
                        data = src.read(member)
                        if member == INNER:
                            if mode == "missing":
                                continue
                            if mode == "empty":
                                data = (
                                    b"\n".join(
                                        x
                                        for x in data.splitlines()
                                        if x.startswith(b"%")
                                    )
                                    + b"\nM02*\n"
                                )
                            else:
                                # Preserve flashes and plane fill; remove the physical route commands.
                                data = re.sub(
                                    rb"^(?:X-?\d+)?(?:Y-?\d+)?D01\*$",
                                    b"D02*",
                                    data,
                                    flags=re.M,
                                )
                        out.writestr(member, data)
                with self.assertRaisesRegex(ValueError, reason):
                    audit(PCB, path)
