"""Index a registered dry turret using bounded motor moves and independent optical stops."""


def dry_route(settings, start, target, radius):
    if type(radius) is not int or radius < 1:
        raise ValueError("The optical search needs a positive qualified pulse radius.")
    ordered = sorted(settings, key=settings.get)
    allowed = ("4", "10", "40")
    labels = tuple(str(x) for x in ordered)
    if len(ordered) < 2 or not any(
        labels == route[i : i + len(labels)]
        for route in (allowed, allowed[::-1])
        for i in range(len(route))
    ):
        raise ValueError("The dry route must contain consecutive registered barrels.")
    if any(type(v) is not int for v in settings.values()) or any(
        settings[b] - settings[a] <= 4 * radius for a, b in zip(ordered, ordered[1:])
    ):
        raise ValueError(
            "The qualified search bands need distinct dry stations and a clear approach."
        )
    i, j = ordered.index(start), ordered.index(target)
    direction = 1 if i < j else -1
    return [ordered[k] for k in range(i + direction, j + direction, direction)]


def arrival_key(station, direction):
    return f"{station}/{'+' if direction > 0 else '-'}"


def journey_receipt(group, initial, moves, stations, identity):
    """Combine released pod operations while retaining their individual identities."""
    final = moves[-1]
    result = final["result"]
    child_ids = [move["id"] for move in moves]
    stops = [stop for station in stations for stop in station["stops"]]
    if child_ids != [stop["operation_id"] for stop in stops] or len(
        set(child_ids)
    ) != len(moves):
        raise RuntimeError(
            "Optical search stops disagree with the ordered pod operations."
        )
    pulses = [move["arguments"]["pulses"] for move in moves]
    net = sum(pulses)
    measured_delta = sum(move["result"]["delta_edges"] for move in moves)
    raw_delta = result["encoder_edges"] - initial["encoder_edges"]
    sign = initial.get("encoder_sign")
    if (
        result["absolute_pulses"] != initial["absolute_pulses"] + net
        or (sign is not None and measured_delta != raw_delta * sign)
        or abs(measured_delta) != abs(raw_delta)
    ):
        raise RuntimeError(
            "Turret journey endpoints disagree with the settled child receipts."
        )
    effects = {move["effect"] for move in moves}
    if "unknown" in effects:
        effect = "unknown"
    elif effects == {"verified"} and identity["after"].get("source") == "hardware-usb":
        effect = "verified"
    else:
        effect = "unverified"
    return {
        "id": f"turret-{group}",
        "operation_key": str(group),
        "device": final["device"],
        "pod_axis": final["pod_axis"],
        "action": "seek_objective",
        "arguments": {"pulses": net},
        "effect": effect,
        "result": {
            **result,
            "start_absolute_pulses": initial["absolute_pulses"],
            "start_encoder_edges": initial["encoder_edges"],
            "delta_edges": measured_delta,
            "raw_delta_edges": raw_delta,
            "gross_commanded_pulses": sum(map(abs, pulses)),
            "move_count": len(moves),
        },
        "last_move": final,
        "child_operation_ids": child_ids,
        "stations": stations,
        "objective_identity": identity,
    }


async def find_seat(
    *,
    station,
    origin,
    origin_center,
    position,
    center,
    radius,
    lower,
    upper,
    max_move,
    learned,
    move,
    probe,
    event,
):
    """One adjacent station. Callers own AX05 throughout and verify each released move.

    probe() returns (seated station or None for a fresh, electrically healthy
    transit, independent witness). A sensor, custody or motion fault raises.
    """
    direction = 1 if center > position else -1
    entrance, end = center - direction * radius, center + direction * radius
    if not lower <= min(entrance, end) < max(entrance, end) <= upper or max_move < 1:
        raise ValueError(
            "The full search band must fit inside the commissioned motor travel."
        )
    if (entrance - position) * direction <= 0:
        raise ValueError("Start the search at the verified adjacent barrel.")
    candidate = (
        learned if type(learned) is int and abs(learned - center) <= radius else center
    )
    stops = []
    final_observation = None
    last_direction = direction
    departed = False

    async def visit(destination, reason):
        nonlocal position, final_observation, last_direction, departed
        while position != destination:
            delta = destination - position
            last_direction = 1 if delta > 0 else -1
            delta = last_direction * min(abs(delta), max_move)
            receipt = await move(delta, len(stops))
            position += delta
            got = receipt["result"]
            if (
                got["absolute_pulses"] != position
                or got.get("hub_port") != "AX05"
                or got["motor_permit"] is not False
                or not 0 <= got["vm_off_mv"] < 1000
            ):
                raise RuntimeError(
                    "AX05 motor position or released power disagrees with its search receipt."
                )
            observed, witness = await probe()
            still_starting = (
                not departed
                and observed == origin
                and abs(position - origin_center) <= radius
            )
            if (
                observed is not None
                and not still_starting
                and (observed != station or abs(position - center) > radius)
            ):
                raise RuntimeError(
                    f"Expected travel toward {station}×, but the reader sees {observed}× at {position} pulses."
                )
            if observed != origin:
                departed = True
            stops.append(
                dict(
                    position=position,
                    pulses=delta,
                    observation_id=witness["id"],
                    observed=observed,
                    operation_id=receipt["id"],
                    encoder_edges=got["encoder_edges"],
                    rail_mv=got["vm_off_mv"],
                    reason=reason,
                )
            )
            event(stops[-1])
            if observed == station:
                final_observation = witness
                return True
        return False

    # Begin with a fresh witness at the near edge so a stationary, slipping
    # coupling cannot be mistaken for a position error at the far edge.
    found = await visit(entrance, "approach")
    if not found:
        found = await visit(
            candidate,
            "recalled landing" if candidate == learned else "registered landing",
        )
    if not found:
        for p in range(candidate + direction, end + direction, direction):
            if await visit(p, "seek seat"):
                found = True
                break
    if not found and candidate != entrance:
        # Earlier arrival is possible after the initial hop. Re-approach from
        # the same flank and test every pulse that hop skipped.
        found = await visit(entrance, "return to approach")
        if not found:
            for p in range(entrance + direction, end + direction, direction):
                if await visit(p, "rescan seat"):
                    found = True
                    break
    if not found:
        raise RuntimeError(
            f"No verified {station}× seat in its {center - radius} to {center + radius} pulse band."
        )
    return dict(
        origin=origin,
        target=station,
        landing=position,
        direction=last_direction,
        stops=stops,
        witness=final_observation,
    )
