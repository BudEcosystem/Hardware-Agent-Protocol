"""Standalone synthetic commissioning trial on an etched certified-glass reference, with no hardware output."""

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
import numpy as np
from PIL import Image
from fiducial import BITS, TOKEN

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
GOAL_UL = 4.0
BORE = 1.46
STROKE = GOAL_UL / (math.pi * BORE**2 / 4)
PX_PER_MM = 26


class Inhibit(RuntimeError):
    pass


def need(ok, why):
    if not ok:
        raise Inhibit(why)


@dataclass
class State:
    objective: str = "dry"
    stage: str = "service"
    rail: str = "off"
    inserted: str = ""
    wet: bool = False
    quarantine: bool = False
    clean_lens: bool = True
    clean_glass: bool = True
    coupling: bool = False
    taken: int = 0
    remaining_ul: float = 80.0
    waste_ul: float = 0.0
    segment: dict = field(default_factory=lambda: dict(glass=0, lens=0))
    trace: list = field(default_factory=list)


class Trial:
    """Commands and independent, synthetic observation channels are kept separate."""

    def __init__(self, fault=None, seed=7, frames=False, ledger=None):
        self.s = State()
        self.fault = fault
        self.rng = np.random.default_rng(seed)
        self.frames = frames
        self.seq = 0
        self.consumed = set()
        self.case = None
        self.last_requested_tool = ""
        self.dispense_commands = 0
        self.quarantine_reason = ""
        self.face_baseline = {}
        self.ledger = ledger
        if ledger and ledger.exists():
            old = json.loads(ledger.read_text())
            self.s.segment = old["segments"]
            self.s.remaining_ul = old["remaining_ul"]
            self.s.waste_ul = old["waste_ul"]
            if old["wet"]:
                self.s.wet = True
                self.s.clean_lens = self.s.clean_glass = False
                self.s.quarantine = True

    def persist(self):
        if self.ledger:
            path = self.ledger.with_suffix(".partial")
            with path.open("w") as f:
                json.dump(
                    dict(
                        wet=self.s.wet,
                        segments=self.s.segment,
                        remaining_ul=self.s.remaining_ul,
                        waste_ul=self.s.waste_ul,
                    ),
                    f,
                )
                f.flush()
                os.fsync(f.fileno())
            os.replace(path, self.ledger)
            fd = os.open(self.ledger.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def log(self, action, **v):
        self.s.trace.append(
            dict(
                index=len(self.s.trace) + 1,
                action=action,
                objective=self.s.objective,
                stage=self.s.stage,
                inserted=self.s.inserted,
                wet=self.s.wet,
                **v,
            )
        )

    def snapshot(self, channel, a):
        # All geometry/contrast decision functions below receive arrays, not latent fixture labels.
        self.seq += 1
        fid = self.seq - 1 if self.fault == "stale_pupil" and channel == "pupil" else self.seq
        need(fid not in self.consumed, "Repeated camera acquisition")
        self.consumed.add(fid)
        raw = np.uint8(np.clip(a + self.rng.normal(0, 1, a.shape), 0, 255))
        if self.frames:
            (OUT / "observations").mkdir(exist_ok=True)
            Image.fromarray(raw).save(OUT / "observations" / f"{fid:02}-{channel}.png")
        self.log(
            "capture",
            channel=channel,
            sequence=fid,
            pixel_sha256=hashlib.sha256(raw.tobytes()).hexdigest(),
        )
        return raw

    def tag(self):
        bits = np.array([[c == "1" for c in row] for row in BITS])
        observed = bits.copy()
        if self.fault == "misindexed":
            observed[3, 1] = not observed[3, 1]
        img = np.repeat(np.repeat(np.where(observed, 30.0, 218.0), 8, axis=0), 8, axis=1)
        pixels = self.snapshot("indexed-objective", img)
        decoded = pixels.reshape(7, 8, 7, 8).mean(axis=(1, 3)) < 100.0
        need(
            np.array_equal(decoded, bits),
            "Live objective token differs from the commissioned oil barrel",
        )
        self.log("registered_oil_token", token=TOKEN)

    def dispense_image(self, volume):
        # Orthographic silhouette of a spherical cap above a horizontal etched-glass baseline.
        h = 0.66
        a = math.sqrt(max(0.0001, (6 * volume / (math.pi * h) - h * h) / 3))
        R = (a * a + h * h) / (2 * h)
        Y, X = np.indices((104, 180))
        zz = (78 - Y) / PX_PER_MM
        xx = (X - 90 - (16 if self.fault == "offcenter" else 0)) / PX_PER_MM
        ink = (zz >= 0) & (xx**2 + (zz + R - h) ** 2 <= R**2)
        pixels = self.snapshot("drop-side", np.where(ink, 47.0, 202.0))
        yy, xx = np.where((pixels < 100) & (Y <= 78))
        need(len(xx) > 100, "Missing meniscus at the etched datum")
        rows = np.bincount(yy, minlength=104)
        measure_h = (78 - yy.min() + 0.5) / PX_PER_MM
        radius = rows[78] / (2 * PX_PER_MM)
        vol = math.pi * measure_h * (3 * radius**2 + measure_h**2) / 6
        center = abs(np.mean(xx[yy == 78]) - 90) / PX_PER_MM
        return float(vol), float(center)

    def inspect_pupil(self):
        y, x = np.indices((128, 128))
        rr = np.hypot(x - 64, y - 64)
        m = rr < 49
        a = np.where(rr < 54, 176.0, 19.0)
        if self.fault == "bubble":
            a[(x - 77) ** 2 + (y - 67) ** 2 < 25] = 30
        if self.fault == "no_bridge":
            a[m] = 54
        p = self.snapshot("pupil", a)
        mask = np.asarray(p[m])
        self.log(
            "pupil_check", median=int(np.median(mask)), dark_fraction=float(np.mean(mask < 110))
        )
        need(
            np.median(mask) > 125 and np.mean(mask < 110) < 0.004,
            "Oil pupil lost transmission or retained a bubble",
        )

    def check_etch(self):
        y, x = np.indices((96, 128))
        stripes = (x // 8) % 2 == 0
        a = (
            np.where(stripes, 62.0, 198.0)
            if self.fault != "flat_reference"
            else np.full_like(x, 150, dtype=float)
        )
        p = self.snapshot("etched-reference", a)
        rows = p[20:70].mean(0)
        prominence = (rows[stripes[0] == 0].mean() - rows[stripes[0]].mean()) / 255
        spectrum = np.abs(np.fft.rfft(rows - rows.mean()))
        frequency = int(np.argmax(spectrum[1:]) + 1)
        need(
            prominence > 0.38 and frequency == 8,
            "Etched reference contrast or ruling frequency disagrees",
        )
        self.log("coupled_reference", contrast=float(prominence), cycles=frequency)

    def face(self, which, clean):
        y, x = np.indices((112, 112))
        mask = np.hypot(x - 56, y - 56) < 43
        template = 73.0 + 0.11 * x + 0.06 * y + ((x // 14) % 2) * 5
        a = template.copy()
        if not clean:
            a[((x - 55) / 16) ** 2 + ((y - 53) / 7) ** 2 < 1] += 49
        if self.fault == "inspection_blinded" and which == "lens" and self.s.wet:
            a.fill(231)
        if which not in self.face_baseline:
            self.face_baseline[which] = self.snapshot(which + "-commissioned-dry", template)
        p = self.snapshot(which + "-surface", a)
        resid = np.abs(p.astype(float) - self.face_baseline[which])
        return float(np.mean(resid[mask] > 13)), float(np.percentile(resid[mask], 99))

    def turret(self, objective):
        s = self.s
        need(
            s.stage == "service"
            and not s.inserted
            and not s.wet
            and not s.quarantine
            and s.clean_lens
            and s.clean_glass,
            "Turret veto while wet, unverified, inserted, or near glass",
        )
        s.objective = objective
        self.log("verified_turret_detent")

    def loader(self):
        s = self.s
        need(
            not s.inserted
            and not s.wet
            and not s.quarantine
            and s.clean_glass
            and s.clean_lens
            and s.stage == "service",
            "Loader and dry cassette held until both surfaces pass",
        )
        self.log("dry_custody_release")

    def insert(self, name):
        s = self.s
        need(
            s.stage == "service"
            and not s.inserted
            and s.objective == "qualified-oil"
            and not s.quarantine,
            "Service window or tool ownership invalid",
        )
        need(self.fault != "not_parked", "Loader clear or axis-park contact missing")
        s.inserted = name
        self.log("insert_z_released")

    def retract(self):
        need(self.fault != "stuck_tool", "Tool has no retracted witness")
        self.s.inserted = ""
        self.log("retract_and_verify")

    def wipe(self, name):
        s = self.s
        for mode in ("blot", "approved-cleaner", "dry"):
            need(not s.inserted and s.stage == "service", "Advance only at the registered dock")
            # A separate web per face. New segment each pass; its clean-side marker
            # and recovered used-web encoder both witness one 10 mm pitch.
            s.segment[name] += 1
            need(
                s.segment[name] <= 12 and not (self.fault == "spent_web" and name == "glass"),
                "Clean web unavailable",
            )
            observed = 0 if self.fault == "web_slip" and name == "lens" else 10.02
            need(9.7 <= observed <= 10.3, "Web feed or takeup disagrees")
            if mode == "approved-cleaner":
                need(self.fault != "empty_cleaner", "Approved cleaner unit unavailable")
                self.log(
                    "wet_fresh_tip_at_dock", face=name, index_mm=-15.5 if name == "glass" else 15.5
                )
            self.insert(name)
            force = 0.18 if self.fault == "excess_force" and name == "lens" else 0.026
            need(0.010 <= force <= 0.05, "Wipe flexure force outside fixture envelope")
            self.log(
                "center_out_wipe",
                face=name,
                mode=mode,
                web_index=s.segment[name],
                feed_mm=observed,
                synthetic_force_N=force,
            )
            self.retract()
        clean = self.fault != "residue_" + name
        error, p99 = self.face(name, clean)
        self.log("residue_check", face=name, excess_pixel_fraction=error, p99_counts=p99)
        need(error < 0.003 and p99 < 11, "Residue or unreadable face remains on " + name)
        setattr(s, "clean_" + name, True)

    def run(self):
        s = self.s
        try:
            need(not s.quarantine, "Interrupted wet state requires witnessed recovery")
            checks = dict(
                identified_oil_objective=self.fault != "unidentified",
                matched_approved_fluid=self.fault != "wrong_oil",
                approved_cleaner=self.fault != "unapproved_cleaner",
                tested_wetted_parts=self.fault != "untested_materials",
                measured_working_distance=self.fault != "source_R4",
                stage_bounds=self.fault != "bad_travel",
                waste_space=self.fault != "waste_full" and s.waste_ul < 70,
                loader_parked=self.fault != "not_parked",
                web_capacity=all(v + 3 <= 12 for v in s.segment.values()),
                reservoir=s.remaining_ul >= GOAL_UL,
            )
            need(
                all(checks.values()),
                "Commissioning or consumable gate: "
                + ",".join(k for k, v in checks.items() if not v),
            )
            self.log("qualification", **checks)
            self.turret("qualified-oil")
            self.tag()
            for face in ("lens", "glass"):
                area, p99 = self.face(face, self.fault != "dirty_start")
                need(area < 0.003 and p99 < 11, "Initial registered dry face is contaminated")
            self.insert("oil")
            # The wet latch is set before dispensing, so a lost acknowledgment cannot clear custody.
            s.wet = True
            s.clean_glass = False
            s.clean_lens = False
            s.coupling = False
            s.remaining_ul -= GOAL_UL
            self.persist()
            self.dispense_commands += 1
            self.log("single_meter_command", stroke_mm=STROKE, nominal_uL=GOAL_UL)
            need(self.fault != "power_loss", "Power loss after dose command; wet custody unknown")
            actual_stroke = STROKE + (0.22 if self.fault == "stroke_slip" else 0.003)
            need(abs(actual_stroke - STROKE) < 0.05, "Plunger encoder stroke disagrees")
            self.retract()
            observed, center = self.dispense_image(1.45 if self.fault == "short_drop" else 4.0)
            self.log("independent_drop", estimated_uL=observed, center_error_mm=center)
            need(
                3.4 <= observed <= 4.6 and center < 0.15,
                "Measured oil drop disagrees with the metering command",
            )
            need(
                not s.inserted and (self.fault != "z_disagreement"),
                "Tool home or stage approach readback lost",
            )
            s.stage = "qualified-coupling"
            self.log("bounded_vertical_approach", gap_mm=0.14)
            self.tag()
            self.inspect_pupil()
            self.check_etch()
            s.coupling = True
            s.taken += 1
            s.stage = "service"
            self.log("vertical_separation")
            self.wipe("lens")
            self.wipe("glass")
            s.waste_ul += GOAL_UL + 4.0
            need(s.clean_lens and s.clean_glass and not s.inserted, "Dirty release veto")
            s.wet = False
            self.persist()
            self.turret("dry")
            self.loader()
            return True
        except Inhibit as e:
            s.quarantine = True
            s.rail = "off"
            self.quarantine_reason = str(e)
            self.log("quarantine", reason=str(e))
            return False


def main():
    for stale in (OUT / "observations").glob("*.png"):
        stale.unlink()
    good = Trial(frames=True)
    need(good.run(), "Nominal trial failed: " + good.quarantine_reason)
    single = list(good.s.trace)
    good.frames = False
    for _ in range(3):
        need(good.run(), "Preloaded capacity failed")
    need(not good.run(), "Exhausted lidded cartridge was reused")
    faults = (
        "unidentified",
        "dirty_start",
        "wrong_oil",
        "unapproved_cleaner",
        "untested_materials",
        "source_R4",
        "bad_travel",
        "waste_full",
        "not_parked",
        "misindexed",
        "offcenter",
        "power_loss",
        "stroke_slip",
        "stuck_tool",
        "short_drop",
        "z_disagreement",
        "bubble",
        "stale_pupil",
        "no_bridge",
        "flat_reference",
        "spent_web",
        "web_slip",
        "empty_cleaner",
        "excess_force",
        "residue_glass",
        "residue_lens",
        "inspection_blinded",
    )
    cases = []
    for f in faults:
        t = Trial(f)
        need(not t.run(), f + " failed open")
        need(t.dispense_commands <= 1 and t.s.quarantine, "Dose or quarantine error")
        for action in (lambda: t.turret("dry"), t.loader):
            try:
                action()
            except Inhibit:
                pass
            else:
                raise AssertionError("Unexpected release")
        cases.append(
            dict(
                fault=f,
                reason=t.quarantine_reason,
                dose_commands=t.dispense_commands,
                wet=t.s.wet,
                dry_turret_and_loader_inhibited=True,
            )
        )
    with tempfile.TemporaryDirectory() as tmp:
        ledger = Path(tmp) / "wet.json"
        cut = Trial("power_loss", ledger=ledger)
        need(not cut.run(), "Lost acknowledgment should quarantine")
        restored = Trial(ledger=ledger)
        need(
            not restored.run()
            and restored.s.quarantine
            and restored.s.wet
            and restored.dispense_commands == 0,
            "Fresh process lost wet custody",
        )
    data = dict(
        restart_interlock="write-ahead wet flag survived injected loss; fresh process refused motion and repeat dose",
        schema="triact.immersion-trial/1",
        synthetic=True,
        pass_all=True,
        consecutive_cycles=4,
        unused_segments_remaining=0,
        single_cycle=single,
        faults=cases,
        limits="Synthetic images and independent simulated sensor channels; no plumbing, objective, residue detection or pressure thresholds physically qualified. The stand-alone ledger is not a physical fail-safe interlock or an installed endpoint.",
    )
    (OUT / "wet-trial.json").write_text(json.dumps(data, indent=2) + "\n")
    print(len(cases), "failures held; four consecutive preloaded cycles")


if __name__ == "__main__":
    main()
