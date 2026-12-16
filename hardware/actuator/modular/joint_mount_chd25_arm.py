"""Assemble and independently reopen the six-axis CHD-25 structure and printable fits."""

import json

from joint_mount_chd25_layout import OUT, REVISION, Fitted25
from joint_mount_chd_six_axis_cad import export_six
from kit import Layout, ROOT


def run(reclocked=False):
    if reclocked:
        folder = OUT / "reclocked"
        folder.mkdir(exist_ok=True)
        layout = Fitted25.read(OUT / "selected-clocks.json")
        export_six(OUT, folder, layout, ("chd25-reclocked", "chd25-reclocked-exploded"))
        return
    example = Layout.read(ROOT / "layouts/six-axis.json")
    layout = Fitted25(
        example.modules,
        example.payload_kg,
        example.payload_offset_mm,
        joint_mount=REVISION,
    )
    (OUT / "six-axis.json").write_text(json.dumps(layout.to_spec(), indent=2) + "\n")
    export_six(OUT, OUT, layout, ("chd25-arm", "chd25-exploded"), export_mesh=True)


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reclocked", action="store_true")
    run(cli.parse_args().reclocked)
