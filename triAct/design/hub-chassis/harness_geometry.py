"""Shared exclusions and permitted electrical mating contacts for internal harness checks."""
import numpy as np

def physical_obstacles(model):
    result = []
    for item in model["obstacles"]:
        if not item["name"].startswith("Carrier | mounting rail"):
            result.append(item)
            continue
        # A rail is a narrow column plus two bosses and its projecting foot.
        # Treating their combined bounding box as solid closes the wire channel.
        low, high = np.asarray(item["box"])
        x = (low[0] + high[0]) / 2
        pieces = [
            [[x-3.9,46.5,7.8], [x+3.9,50.3,147.8]],
            [[x-3.65,39.7,8], [x+3.65,52.5,11]],
            [[x-3.1,49.8,20.4], [x+3.1,53.4,26.6]],
            [[x-3.1,49.8,141.4], [x+3.1,53.4,147.6]],
        ]
        for index, piece in enumerate(pieces):
            result.append(dict(item, name=f"{item['name']} section {index+1}", box=piece))
    return result

def is_terminal_body(name, terminal):
    if terminal == "Pico Micro-B":
        return name.startswith(("Pico |", "CARRIER U1 |"))
    if terminal.startswith("PS."):
        return name.startswith("SD-50A-12")
    if "shell" in terminal:
        return name.startswith("FG |")
    if terminal.startswith("EXT."):
        return name.startswith("EXT |")
    if terminal.startswith(("ARM","STOP")):
        return name.startswith("Operator | " + terminal.split()[0])
    if terminal.startswith("DC "):
        return name.startswith("Supply |")
    fields = terminal.split(".")
    if len(fields)>1 and fields[0].startswith(("AX","CARRIER")):
        return name.startswith((fields[0]+" "+fields[1]+" |", fields[0]+"."+fields[1]+" |"))
    if terminal.startswith("J2"):
        return name.startswith(("CARRIER "+fields[0]+" |","CARRIER."+fields[0]+" |"))
    return False
