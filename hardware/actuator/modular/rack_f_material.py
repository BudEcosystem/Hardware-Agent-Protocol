"""Cross independently assumed cable and sleeve stiffness at the loaded and optical endpoints."""

from concurrent.futures import ProcessPoolExecutor
import json

from motor_harness import DEST, ROOT, json_at
from sleeve_trial import station_trial


def main():
    directory = DEST / "rack-f"
    load = json_at(directory / "loaded-trial.json")
    live = json_at(ROOT / "workcell/results/motor-harness/zeiss-live-f/center.json")
    assert live["assembly"] == load["assembly"]
    stations = {
        "home": load["start_deg"],
        "loaded": load["observed_deg"],
        "camera-dock": live["dock_joints"],
    }
    with ProcessPoolExecutor(3) as pool:
        rows = list(
            pool.map(
                station_trial,
                [
                    ("six-axis-360-ace-rack-f.json", name, q, 8, False)
                    for name, q in stations.items()
                ],
            )
        )
    result = dict(assembly=load["assembly"], stations=rows)
    (directory / "material-stations.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
