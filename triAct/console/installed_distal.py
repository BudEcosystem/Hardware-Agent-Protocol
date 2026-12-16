"""Commissioned, same-host AX07/AX08 distal metrology for installed instruments."""

import asyncio
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from zipfile import BadZipFile

from bhms.client import Client
from .micrometer_bench import write_json
from .distal_landings import check_phase, compile_survey, original

CONTROLS = {"iris_pct": ("AX07", "deg"), "beam_path": ("AX08", "mm")}
HEX = re.compile(r"[a-f0-9]{64}")


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def interval(values, integer=False):
    if (
        not isinstance(values, list)
        or len(values) != 2
        or not all(type(x) is int if integer else finite(x) for x in values)
        or values[0] >= values[1]
    ):
        raise ValueError("Supply two ordered, finite calibration limits.")
    return values


def load_config(conf, base):
    info = conf["distal_reader"]
    for field in ("endpoint", "registration", "sha256", "sample_directory"):
        if not isinstance(info.get(field), str) or not info[field]:
            raise ValueError(f"Missing distal reader {field}.")
    registration_path = base / info["registration"]
    raw = registration_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != info["sha256"]:
        raise ValueError("Distal registration SHA-256 mismatch.")
    r = json.loads(raw)
    if (
        r["format"] != 1
        or r["source"] != ("fixture" if conf.get("test_fixture") else "hardware")
        or not conf.get("fit_revision")
        or r["fit_revision"] != conf["fit_revision"]
        or not all(
            isinstance(r.get(k), str) and r[k].strip()
            for k in ("reader_uid", "qualification_id", "calibration_id")
        )
        or set(r["controls"]) != set(CONTROLS)
        or not finite(r["expires_utc"])
        or r["expires_utc"] <= time.time()
        or type(r["max_sample_age_ms"]) is not int
        or not 0 < r["max_sample_age_ms"] <= 5000
    ):
        raise ValueError(
            "Distal registration source, fit, identities, expiry or observation age is invalid."
        )
    routes = {}
    samples = (base / info["sample_directory"]).resolve()
    for control, (axis, unit) in CONTROLS.items():
        c = r["controls"][control]
        ax = conf["axes"][axis]
        if (
            (c["axis"], c["unit"], c["pod_uid"], c["pod_boot"])
            != (axis, unit, ax["uid"], ax["boot"])
            or not isinstance(c.get("mount_id"), str)
            or not c["mount_id"].strip()
            or type(c["motor_sign"]) is not int
            or c["motor_sign"] not in (-1, 1)
            or type(c["progress_window_pulses"]) is not int
            or c["progress_window_pulses"] < 1
            or type(c["minimum_journey_edges"]) is not int
            or c["minimum_journey_edges"] < 0
        ):
            raise ValueError(
                "Distal reader mount, pod, axes or motion calibration mismatch."
            )
        mode = c.get("landing_mode", "universal")
        if mode not in ("universal", "measured_landings"):
            raise ValueError("Unknown fitted distal landing mode.")
        datum = c.get("gateway_datum", {})
        if (
            set(datum)
            != {
                "datum_pulses",
                "datum_encoder_edges",
                "encoder_sign",
                "upstream_backlash_pulses",
                "initial_flank_pulses",
                "period_ms",
                "datum_phase_index",
            }
            or not all(type(v) is int for v in datum.values())
            or not 2 <= datum["period_ms"] <= 100
            or not 0 <= datum["datum_phase_index"] < 32
            or datum["encoder_sign"] not in (-1, 1)
            or not 0
            <= datum["initial_flank_pulses"]
            <= datum["upstream_backlash_pulses"]
            <= 64
        ):
            raise ValueError(
                "Invalid registered gateway datum, spindle polarity or lash."
            )
        low, high = interval(c["hard_range"])
        ml, mh = interval(c["motor_window"], True)
        step, over, u, e = (
            c[k]
            for k in ("max_step", "overshoot", "max_uncertainty", "edge_uncertainty")
        )
        if (
            not all(map(finite, (step, over, u, e)))
            or min(step, u) <= 0
            or min(over, e) < 0
        ):
            raise ValueError("Invalid measured distal error budget.")
        marks = c["marks"]
        if (
            set(marks) != set(ax["settings"])
            or len(marks) < 2
            or (axis == "AX08" and set(marks) != {"camera", "ocular"})
        ):
            raise ValueError(
                "Register each fitted AX07/08 named setting with independent metrology."
            )
        last = -math.inf
        last_motor = None
        for label, m in sorted(marks.items(), key=lambda item: item[1]["band"][0]):
            a, b = interval(m["band"])
            i, j = m["landing_pulses"]
            if (
                not (
                    all(type(v) is int for v in (i, j))
                    and ml <= i <= ax["settings"][label] <= j <= mh
                )
                or not low < a < b < high
                or a <= last
                or (mode == "universal" and b - a <= step + over + 2 * e + 4 * u)
                or b - a <= 2 * e + 4 * u
                or min(a - low, high - b) <= over
            ):
                raise ValueError(
                    "A fitted distal band, landing, or single-step clearance is unqualified."
                )
            current = (i, j) if c["motor_sign"] > 0 else (-j, -i)
            if last_motor is not None and current[0] <= last_motor:
                raise ValueError(
                    "Distal marks and motor windows disagree on travel direction."
                )
            last_motor = current[1]
            last = b
        if axis == "AX07":
            curve = c["percent_curve"]
            if (
                not isinstance(curve, list)
                or len(curve) < 2
                or any(
                    not isinstance(pt, list)
                    or len(pt) != 2
                    or not all(map(finite, pt))
                    or not 0 <= pt[1] <= 100
                    for pt in curve
                )
                or any(q[0] <= p[0] for p, q in zip(curve, curve[1:]))
                or not any(
                    all(s * (q[1] - p[1]) > 0 for p, q in zip(curve, curve[1:]))
                    for s in (-1, 1)
                )
            ):
                raise ValueError(
                    "Register monotonic measured iris degree/percentage pairs."
                )
            for label, m in marks.items():
                a, b = m["band"]
                if not curve[0][0] <= a < b <= curve[-1][0] or not min(
                    percent(curve, a), percent(curve, b)
                ) <= float(label) <= max(percent(curve, a), percent(curve, b)):
                    raise ValueError(
                        "Iris band disagrees with its measured percent scale."
                    )
        if mode == "measured_landings":
            routes[control] = compile_survey(
                registration_path.parent, samples, control, c, r
            )
    return dict(
        endpoint=info["endpoint"],
        device_id=info.get("device_id", "distal-reader"),
        samples=(base / info["sample_directory"]).resolve(),
        state=conf["camera_output"] / "distal-state" / digest,
        digest=digest,
        record=r,
        routes=routes,
    )


def percent(curve, value):
    for (a, p), (b, q) in zip(curve, curve[1:]):
        if a <= value <= b:
            return p + (value - a) * (q - p) / (b - a)
    return None


def label_at(c, x, u):
    edge = c["edge_uncertainty"]
    return next(
        (
            k
            for k, m in c["marks"].items()
            if m["band"][0] + edge <= x - u <= x + u <= m["band"][1] - edge
        ),
        None,
    )


def possible_marks(c, x, u):
    edge = c["edge_uncertainty"]
    return [
        k
        for k, m in c["marks"].items()
        if x + u >= m["band"][0] - edge and x - u <= m["band"][1] + edge
    ]


class DistalReader:
    def __init__(self, cfg, client, epoch):
        self.cfg, self.client, self.epoch = cfg, client, epoch
        self.ident = cfg["device_id"]
        self.seq = 0
        self.last_observation = {}
        self.lock = asyncio.Lock()
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    @classmethod
    async def connect(cls, stack, cfg):
        from .installed import reading

        client = await stack.enter_async_context(
            await Client.connect(cfg["endpoint"], strict=True)
        )
        ident = cfg["device_id"]
        desc = (await client.devices_describe(ident)).description
        if (
            not desc.identity
            or desc.identity.serial_number != cfg["record"]["reader_uid"]
            or await reading(client, ident, "transport_source")
            != cfg["record"]["source"]
        ):
            raise ValueError(
                "The connected distal reader differs from its registered identity or provenance."
            )
        epoch = await reading(client, ident, "service_epoch")
        if not isinstance(epoch, str) or not epoch:
            raise ValueError("Missing distal service epoch.")
        return cls(cfg, client, epoch)

    def marker(self, control):
        return self.cfg["state"] / (CONTROLS[control][0] + ".json")

    def released(self, control, state):
        c = self.cfg["record"]["controls"][control]
        if (
            any(state.get(k) != v for k, v in c["gateway_datum"].items())
            or not state["reference_valid"]
            or state["uid"] != c["pod_uid"]
            or state["boot"] != c["pod_boot"]
            or state["motor_permit"] is not False
            or not 0 <= state["vm_mv"] < 1000
            or not state["lower"]
            <= c["motor_window"][0]
            <= state["absolute_pulses"]
            <= c["motor_window"][1]
            <= state["upper"]
        ):
            raise ValueError(
                "Current distal spindle, released VM or surveyed motor range is invalid."
            )

    async def sample(self, control, *, check_hard_range=True):
        record = self.cfg["record"]
        c = record["controls"][control]
        async with self.lock:
            self.last_observation.pop(control, None)
            if time.time() >= record["expires_utc"]:
                raise ValueError("Distal calibration expired.")
            challenge = secrets.token_hex(16)
            start = time.monotonic_ns()
            async with asyncio.timeout(5.5):
                op = (
                    await self.client.actions_invoke(
                        self.ident,
                        "measure",
                        {"control": control, "challenge": challenge},
                        operation_key=challenge,
                        wait_ms=0,
                    )
                ).operation
                while not op.settled:
                    op = (
                        await self.client.operations_wait(op.operation_id, 120)
                    ).operation
            end = time.monotonic_ns()
            if op.state != "completed" or op.effect != "none":
                raise ValueError(
                    f"Distal sensor failed to measure {control}: {op.error}"
                )
            v = op.result
            names = (
                "challenge",
                "control",
                "unit",
                "reader_uid",
                "mount_id",
                "calibration_id",
                "source",
                "service_epoch",
                "host_boot_id",
            )
            expected = (
                challenge,
                control,
                c["unit"],
                record["reader_uid"],
                c["mount_id"],
                record["calibration_id"],
                record["source"],
                self.epoch,
                self.boot,
            )
            if (
                tuple(v[k] for k in names) != expected
                or type(v["sequence"]) is not int
                or v["sequence"] <= self.seq
                or not start
                <= v["started_monotonic_ns"]
                <= v["finished_monotonic_ns"]
                <= end
                or end - v["finished_monotonic_ns"]
                > 1_000_000 * record["max_sample_age_ms"]
                or not HEX.fullmatch(v["sample_sha256"])
                or not all(finite(v[k]) for k in ("position", "uncertainty"))
                or not 0 < v["uncertainty"] <= c["max_uncertainty"]
            ):
                raise ValueError(
                    "Distal observation identity, challenge, age, sequence or uncertainty failed."
                )
            meta = original(self.cfg["samples"], v)
            if any(meta.get(k) != val for k, val in v.items() if k != "sample_sha256"):
                raise ValueError(
                    "Distal sample archive disagrees with its measurement."
                )
            self.seq = v["sequence"]
            if (
                time.monotonic_ns() - v["finished_monotonic_ns"]
                > 1_000_000 * record["max_sample_age_ms"]
            ):
                raise ValueError("Distal sample expired during evidence verification.")
            x, u = v["position"], v["uncertainty"]
            if (
                check_hard_range
                and not c["hard_range"][0] < x - u <= x + u < c["hard_range"][1]
            ):
                raise ValueError("Distal reading reaches the surveyed hard boundary.")
            observation = {
                **v,
                "operation_id": op.operation_id,
                "registered_setting": label_at(c, x, u),
                "possible_settings": possible_marks(c, x, u),
                "registration_sha256": self.cfg["digest"],
                **(
                    {"observed_pct": percent(c["percent_curve"], x)}
                    if control == "iris_pct"
                    else {}
                ),
            }
            self.last_observation[control] = observation.copy()
            return observation

    def bracket(self, control, s, v, after):
        self.released(control, s)
        self.released(control, after)
        if (
            s["gateway_epoch"] != after["gateway_epoch"]
            or after["gateway_sequence"] <= s["gateway_sequence"]
            or (s["absolute_pulses"], s["encoder_edges"])
            != (after["absolute_pulses"], after["encoder_edges"])
        ):
            raise ValueError("Spindle changed during distal acquisition.")
        return {
            **v,
            "motor_pulses": s["absolute_pulses"],
            "gateway_epoch": after["gateway_epoch"],
            "gateway_datum": {
                k: after[k]
                for k in self.cfg["record"]["controls"][control]["gateway_datum"]
            },
            "pod_uid": after["uid"],
            "pod_boot": after["boot"],
            "gateway_sequence": after["gateway_sequence"],
            "encoder_edges": s["encoder_edges"],
        }

    async def witness(self, device, control):
        axis, _ = CONTROLS[control]
        first = await device.axis_state(axis)
        self.released(control, first)
        v = await self.sample(control)
        return self.bracket(control, first, v, await device.axis_state(axis))

    async def diagnostic(self, device, control):
        """Try both independent instruments even after either source refuses."""
        axis = CONTROLS[control][0]
        before = after = v = None
        errors = {}
        try:
            before = await device.axis_state(axis)
        except Exception as exc:
            errors["gateway_before"] = str(exc)
        try:
            v = await self.sample(control, check_hard_range=False)
        except Exception as exc:
            errors["optical"] = str(exc)
        try:
            after = await device.axis_state(axis)
        except Exception as exc:
            errors["gateway_after"] = str(exc)
        w = dict(v or {}, gateway_state=after, errors=errors)
        if after is not None:
            w.update(
                motor_pulses=after.get("absolute_pulses"),
                encoder_edges=after.get("encoder_edges"),
                gateway_epoch=after.get("gateway_epoch"),
                gateway_sequence=after.get("gateway_sequence"),
            )
        if before is None or after is None:
            return blocked(
                w,
                "gateway_unavailable",
                "A fresh bracketing gateway state is unavailable.",
            )
        try:
            w = self.bracket(control, before, w, after)
        except (ValueError, KeyError, TypeError) as exc:
            return blocked(
                {**w, "gateway_before": before}, "reference_invalid", str(exc)
            )
        if v is None:
            return blocked(w, "observation_unavailable", errors["optical"])
        try:
            self.require_current({control: w})
        except ValueError as exc:
            return blocked(w, "observation_unavailable", str(exc))
        c = self.cfg["record"]["controls"][control]
        x, u = w["position"], w["uncertainty"]
        if not c["hard_range"][0] < x - u <= x + u < c["hard_range"][1]:
            return blocked(
                w,
                "outside_hard_range",
                "The distal reading reaches the surveyed hard boundary.",
            )
        if not self.accepted_landing(control, w):
            return blocked(
                w,
                "unregistered_landing",
                "Start this fitted control at an independently observed, registered motor landing.",
            )
        return {**w, "status": "ready", "eligible": True}

    def rest_path(self, control):
        return self.marker(control).with_suffix(".rest.json")

    def save_rest(self, control, anchor, condition, evidence=None):
        path = self.rest_path(control)
        write_json(
            path,
            {
                "registration": self.cfg["digest"],
                "control": control,
                "anchor": anchor,
                "condition": condition,
                "evidence": evidence,
            },
        )
        with path.open("rb") as file:
            os.fsync(file.fileno())
        sync_directory(path.parent)

    def read_rest(self, control):
        p = self.rest_path(control)
        if not p.exists():
            return None
        record = json.loads(p.read_bytes())
        if (
            record["registration"] != self.cfg["digest"]
            or record["control"] != control
            or record["condition"]
            not in ("clear", "recheck_required", "physical_shift", "reference_invalid")
            or (record["anchor"] is None and record["condition"] != "reference_invalid")
            or (
                record["anchor"] is not None
                and not self.accepted_landing(control, record["anchor"])
            )
        ):
            raise ValueError(
                "Invalid stored distal rest evidence. Recommission the fitted control."
            )
        anchor = record["anchor"]
        if anchor is not None:
            c, r = self.cfg["record"]["controls"][control], self.cfg["record"]
            # The historical rest is allowed to support a displacement claim or
            # a recovery only while its original challenged acquisition still verifies.
            if (
                anchor["registration_sha256"] != self.cfg["digest"]
                or (anchor["pod_uid"], anchor["pod_boot"], anchor["gateway_datum"])
                != (c["pod_uid"], c["pod_boot"], c["gateway_datum"])
                or (
                    anchor["control"],
                    anchor["unit"],
                    anchor["source"],
                    anchor["reader_uid"],
                    anchor["mount_id"],
                    anchor["calibration_id"],
                )
                != (
                    control,
                    c["unit"],
                    r["source"],
                    r["reader_uid"],
                    c["mount_id"],
                    r["calibration_id"],
                )
                or not all(
                    type(anchor[k]) is int
                    for k in ("motor_pulses", "encoder_edges", "gateway_sequence")
                )
                or not isinstance(anchor["gateway_epoch"], str)
                or not anchor["gateway_epoch"]
                or not finite(anchor["position"])
                or not finite(anchor["uncertainty"])
                or not 0 < anchor["uncertainty"] <= c["max_uncertainty"]
                or label_at(c, anchor["position"], anchor["uncertainty"])
                != anchor["registered_setting"]
            ):
                raise ValueError(
                    "Stored rest differs from the fitted drive and sensor registration."
                )
            archived = original(self.cfg["samples"], anchor)
            if any(
                anchor[k] != archived.get(k)
                for k in (
                    "challenge",
                    "reader_uid",
                    "mount_id",
                    "calibration_id",
                    "control",
                    "source",
                    "service_epoch",
                    "sequence",
                    "host_boot_id",
                    "position",
                    "uncertainty",
                    "unit",
                    "started_monotonic_ns",
                    "finished_monotonic_ns",
                )
            ):
                raise ValueError(
                    "Stored stationary evidence differs from its original acquisition."
                )
        return record

    async def inspect(self, device, control):
        """Read optics and spindle without acquiring motion leases or issuing motor commands."""
        marker = self.marker(control)
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                w = await self.diagnostic(device, control)
                return blocked(
                    w,
                    "operation_in_progress",
                    "Another fitted-control transaction owns this axis.",
                )
            return await self.inspect_locked(device, control)

    async def inspect_locked(self, device, control):
        w = await self.diagnostic(device, control)
        if self.marker(control).exists():
            return blocked(
                w,
                "motion_quarantine",
                "Distal drive is quarantined after a motion attempt. Recommission the actual stand.",
            )
        try:
            rest = self.read_rest(control)
        except (OSError, ValueError, TypeError, KeyError, BadZipFile) as exc:
            return blocked(w, "state_unavailable", str(exc))
        if rest is None:
            if w["eligible"]:
                self.save_rest(control, w, "clear")
            elif w["status"] == "reference_invalid" and self.lost_reference(control, w):
                self.save_rest(control, None, "reference_invalid", evidence_id(w))
            return w
        w = self.assess_rest(control, rest, w)
        if not w["eligible"] or rest["condition"] == "clear":
            return w
        again = self.assess_rest(control, rest, await self.diagnostic(device, control))
        if not again["eligible"]:
            return again
        anchor = rest["anchor"]
        if (
            not same_rest(w, again)
            or not same_rest(anchor, again)
            or not distinct_readings(w, again)
            or anchor["service_epoch"] != again["service_epoch"]
        ):
            return blocked(
                again,
                "recheck_required",
                "Two distinct released observations have not re-established the original registered rest.",
            )
        try:
            self.require_current({"first": w, "second": again})
        except (ValueError, OSError, KeyError, TypeError, BadZipFile) as exc:
            return blocked(again, "recheck_required", str(exc))
        pair = [evidence_id(w), evidence_id(again)]
        self.save_rest(control, anchor, "clear", pair)
        return {**again, "status": "reconciled", "recovery_samples": pair}

    def assess_rest(self, control, rest, w):
        anchor, condition = rest["anchor"], rest["condition"]
        if condition in ("physical_shift", "reference_invalid"):
            return blocked(
                w,
                condition,
                "An uncommanded change or lost spindle datum was recorded. Recommission the actual stand at a registered motor landing.",
            )
        if w["status"] == "reference_invalid":
            if self.lost_reference(control, w, anchor):
                self.save_rest(control, anchor, "reference_invalid", evidence_id(w))
            elif condition == "clear":
                self.save_rest(control, anchor, "recheck_required", evidence_id(w))
            return w
        if w["status"] in ("gateway_unavailable", "observation_unavailable"):
            if condition == "clear":
                self.save_rest(control, anchor, "recheck_required", evidence_id(w))
            return w
        if not same_coordinate(anchor, w):
            self.save_rest(control, anchor, "reference_invalid", evidence_id(w))
            return blocked(
                w,
                "reference_invalid",
                "The released drive coordinates or gateway epoch changed outside a witnessed journey.",
            )
        # Only an authenticated in-time optical result bracketed by that same released
        # spindle can establish displacement. Retain the original rest for commissioning.
        if (
            abs(anchor["position"] - w["position"])
            > anchor["uncertainty"] + w["uncertainty"]
        ):
            self.save_rest(control, anchor, "physical_shift", evidence_id(w))
            return blocked(
                w,
                "physical_shift",
                "The distal part displaced at a stationary drive. Check clutch seating, clamp and linkage at a registered motor landing.",
            )
        if not w["eligible"] or w["registered_setting"] != anchor["registered_setting"]:
            if condition == "clear":
                self.save_rest(control, anchor, "recheck_required", evidence_id(w))
            return blocked(
                w,
                "recheck_required",
                "No resolved displacement, but a fresh registered motor landing has not been confirmed.",
            )
        return w

    def lost_reference(self, control, w, anchor=None):
        c = self.cfg["record"]["controls"][control]
        for state in (w.get("gateway_before"), w.get("gateway_state")):
            if not state or (state.get("uid"), state.get("boot")) != (
                c["pod_uid"],
                c["pod_boot"],
            ):
                continue
            if (
                state.get("reference_valid") is False
                or state.get("motor_permit") is True
            ):
                return True
            if finite(state.get("vm_mv")) and state["vm_mv"] >= 1000:
                return True
            if anchor is not None and (
                state.get("gateway_epoch"),
                state.get("absolute_pulses"),
                state.get("encoder_edges"),
            ) != (
                anchor["gateway_epoch"],
                anchor["motor_pulses"],
                anchor["encoder_edges"],
            ):
                return True
        return False

    def accepted_landing(self, control, w):
        mark = w["registered_setting"]
        motor = w["motor_pulses"]
        c = self.cfg["record"]["controls"][control]
        if mark is None or not in_landing(c["marks"][mark], motor):
            return False
        routes = self.cfg["routes"].get(control)
        if routes is None:
            return True
        for (source, _, start), table in routes.items():
            if (source, start) == (mark, motor):
                try:
                    check_phase(table, w)
                except ValueError:
                    continue
                return True
        return False

    async def set(self, device, control, target, key, home_check=None):
        if not device.held_leases:
            async with device.held_motion_leases():
                return await self.set(device, control, target, key, home_check)
        c = self.cfg["record"]["controls"][control]
        axis = c["axis"]
        ident, client = device.ports[axis]
        lease = device.held_leases[ident]
        marker = self.marker(control)
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.with_suffix(".lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            start = await self.inspect_locked(device, control)
            if not start["eligible"]:
                raise ValueError(start["reason"])
            source = start["registered_setting"]
            pos = start["motor_pulses"]
            if target == source:
                self.require_current({control: start})
                return dict(
                    device=ident,
                    pod_axis=axis,
                    action="read_distal",
                    effect="none",
                    result={
                        "absolute_pulses": pos,
                        "encoder_edges": start["encoder_edges"],
                    },
                    distal_setting=summary(control, target, start),
                    distal_witness=start,
                )
            mark = c["marks"][target]
            a, b = mark["band"]
            sign = 1 if a > start["position"] else -1
            direction = sign * c["motor_sign"]
            bound = mark["landing_pulses"][1 if direction > 0 else 0]
            table = None
            if control in self.cfg["routes"]:
                table = self.cfg["routes"][control].get((source, target, pos))
                if table is None:
                    raise ValueError(
                        "This directional route has no measured phase registration."
                    )
                check_phase(table, start)
                bound = next(reversed(table))
            prior = start
            anchor = start
            seen_transit = False
            steps = []
            group = secrets.token_hex(16)
            while (bound - pos) * direction > 0:
                if device.cancel():
                    raise ValueError("Stopped before the next fitted-control pulse.")
                device.check_homing_leases()
                await client.leases_renew(lease, 6000)
                await device.require_clear_carriage()
                if not steps:
                    before = await self.inspect_locked(device, control)
                    if not before["eligible"]:
                        raise ValueError(before["reason"])
                else:
                    before = await self.witness(device, control)
                if table is not None:
                    check_phase(table, before)
                if not same_rest(prior, before):
                    raise ValueError("Distal mechanism changed between released stops.")
                x, u = before["position"], before["uncertainty"]
                over = c["overshoot"]
                d = c["max_step"] + over
                lower = x - u - (d if sign < 0 else over)
                upper = x + u + (d if sign > 0 else over)
                if (
                    not c["hard_range"][0] < lower <= upper < c["hard_range"][1]
                    or (sign > 0 and upper >= b - c["edge_uncertainty"])
                    or (sign < 0 and lower <= a + c["edge_uncertainty"])
                ):
                    raise ValueError(
                        "Next pulse could pass the distal target or reach a surveyed physical stop."
                    )
                self.require_current({control: before})
                if not steps:
                    if home_check:
                        home_check(await device.axis_state(axis), None)
                    self.require_current({control: before})
                    write_json(
                        marker,
                        dict(
                            group=group,
                            request_key=key,
                            control=control,
                            target=target,
                            start=start,
                            phase="motion-started",
                        ),
                    )
                    with marker.open("rb") as pending:
                        os.fsync(pending.fileno())
                    sync_directory(marker.parent)
                self.require_current({control: before})
                device.check_homing_leases()
                action, _ = await device.motor_leg(
                    axis, pos, direction, lease, group + "-" + str(len(steps))
                )
                pos += direction
                after = await self.witness(device, control)
                if (
                    after["motor_pulses"] != pos
                    or after["encoder_edges"] != action["result"]["encoder_edges"]
                ):
                    raise ValueError("Distal pulse changed after release.")
                if table is not None:
                    check_phase(table, after)
                delta = sign * (after["position"] - x)
                noise = u + after["uncertainty"]
                if delta > d + noise or delta < -(over + noise):
                    raise ValueError(
                        "Measured distal step exceeds its commissioned movement envelope."
                    )
                steps.append(dict(motion=action, before=before, after=after))
                if (
                    after["gateway_epoch"] != before["gateway_epoch"]
                    or after["gateway_sequence"] <= before["gateway_sequence"]
                ):
                    raise ValueError(
                        "Distal gateway restarted or reported stale state while moving."
                    )
                progress = getattr(device, "distal_progress", None)
                if progress:
                    progress(control, target, group, len(steps), action, before, after)
                if not after["possible_settings"]:
                    seen_transit = True
                if (
                    target in after["possible_settings"]
                    and after["registered_setting"] != target
                ):
                    raise ValueError(
                        "Distal target is ambiguous; an additional pulse is unqualified."
                    )
                if after["registered_setting"] == target:
                    landing = await self.witness(device, control)
                    if table is not None:
                        check_phase(table, landing)
                        if pos != bound or not self.accepted_landing(control, landing):
                            raise ValueError(
                                "Distal landing cannot re-establish its reverse route."
                            )
                    base = await device.axis_state(axis)
                    self.released(control, base)
                    if (
                        not same_rest(after, landing)
                        or (control == "beam_path" and not seen_transit)
                        or not in_landing(mark, pos)
                        or (landing["encoder_edges"] - start["encoder_edges"])
                        * base["encoder_sign"]
                        * direction
                        < c["minimum_journey_edges"]
                    ):
                        raise ValueError(
                            "Distal target lacks a registered, stationary, independently observed landing."
                        )
                    device.check_homing_leases()
                    if device.cancel():
                        raise ValueError("Stopped before distal confirmation.")
                    self.save_rest(control, landing, "clear")
                    marker.unlink()
                    sync_directory(marker.parent)
                    return dict(
                        id="distal-" + group,
                        device=ident,
                        pod_axis=axis,
                        action="seek_distal",
                        effect=(
                            "unknown"
                            if any(s["motion"]["effect"] == "unknown" for s in steps)
                            else "verified"
                            if self.cfg["record"]["source"] == "hardware"
                            and all(s["motion"]["effect"] == "verified" for s in steps)
                            else "unverified"
                        ),
                        arguments={"pulses": pos - start["motor_pulses"]},
                        result={
                            **action["result"],
                            "delta_edges": (
                                landing["encoder_edges"] - start["encoder_edges"]
                            )
                            * base["encoder_sign"],
                            "move_count": len(steps),
                        },
                        distal_setting=summary(control, target, landing),
                        distal_witness=landing,
                        released_steps=steps,
                    )
                if len(steps) % c["progress_window_pulses"] == 0:
                    if (
                        sign * (after["position"] - anchor["position"])
                        <= after["uncertainty"] + anchor["uncertainty"]
                    ):
                        raise ValueError(
                            "No independently resolved distal progress inside the measured take-up allowance."
                        )
                    anchor = after
                prior = after
            raise ValueError(
                "Distal selector reached its measured motor window without a qualified target."
            )

    async def capture_witnesses(self, device, requested_port=None):
        readings = {}
        for control in CONTROLS:
            w = await self.inspect(device, control)
            if not w["eligible"]:
                raise ValueError("Camera inhibited by distal control: " + w["reason"])
            mark = w["registered_setting"]
            if (
                control == "beam_path"
                and requested_port is not None
                and mark != requested_port
            ):
                raise ValueError(
                    "The observed beam port disagrees with the exposure request."
                )
            readings[control] = w
        self.require_current(readings)
        return readings

    def require_current(self, readings):
        now = time.monotonic_ns()
        if any(
            now - w["finished_monotonic_ns"]
            > 1_000_000 * self.cfg["record"]["max_sample_age_ms"]
            for w in readings.values()
        ):
            raise ValueError("The distal observation pair has expired.")


def blocked(w, status, reason):
    return {**w, "status": status, "eligible": False, "reason": reason}


def evidence_id(w):
    return {
        k: w[k]
        for k in (
            "status",
            "operation_id",
            "sample_sha256",
            "sequence",
            "service_epoch",
            "gateway_epoch",
            "gateway_sequence",
            "motor_pulses",
            "encoder_edges",
            "position",
            "uncertainty",
            "registered_setting",
        )
        if k in w
    }


def same_coordinate(a, b):
    return all(
        a[key] == b[key]
        for key in (
            "pod_uid",
            "pod_boot",
            "gateway_epoch",
            "gateway_datum",
            "motor_pulses",
            "encoder_edges",
        )
    )


def distinct_readings(a, b):
    return (
        a["service_epoch"] == b["service_epoch"]
        and b["sequence"] > a["sequence"]
        and b["started_monotonic_ns"] >= a["finished_monotonic_ns"]
        and all(
            a[key] != b[key] for key in ("operation_id", "challenge", "sample_sha256")
        )
    )


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def in_landing(mark, p):
    low, high = mark["landing_pulses"]
    return low <= p <= high


def same_rest(a, b):
    return (
        a["gateway_epoch"] == b["gateway_epoch"]
        and b["gateway_sequence"] > a["gateway_sequence"]
        and a["motor_pulses"] == b["motor_pulses"]
        and a["encoder_edges"] == b["encoder_edges"]
        and a["registered_setting"] == b["registered_setting"]
        and abs(a["position"] - b["position"]) <= a["uncertainty"] + b["uncertainty"]
    )


def summary(control, requested, w):
    return {
        "requested": requested,
        "observed": w["registered_setting"],
        "position": w["position"],
        "uncertainty": w["uncertainty"],
        "unit": w["unit"],
        "source": w["source"],
        "operation_id": w["operation_id"],
        "sample_sha256": w["sample_sha256"],
        **({"observed_pct": w["observed_pct"]} if control == "iris_pct" else {}),
    }
