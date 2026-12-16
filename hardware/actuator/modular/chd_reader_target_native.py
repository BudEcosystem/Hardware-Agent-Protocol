"""Bench-only registration and native transducer model for the paired CHD dial fixtures."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
import numpy as np

from chd_reader_target_field import sweep
from triAct.rotor_reader.fixture import fixture_dial_profile
from triAct.rotor_reader.reader import LSB


class TargetFixture:
    def __init__(self, geometry):
        self.geometry = geometry
        self.state = -1
        self.reads = []
        self.profiles = {}
        ang = np.deg2rad(geometry["journal_direction_deg"])
        clearance = geometry.get("max_diametral_clearance_mm", 0.030)
        radius = clearance / 2 + (10 - 2.24) * clearance / 12
        self.shift = (
            radius * np.array([np.cos(ang), np.sin(ang)])
            + geometry["board_half_shift_xy_mm"]
        )
        self.play = np.rad2deg(
            np.pi / 4 - np.arccos((1 + 0.005 / geometry["cube_size_mm"]) / np.sqrt(2))
        )
        # Bench register offsets and polarities are fixture transducer properties.
        self.zeros = [11.25, 22.50]
        self.signs = [1, -1]
        self.registration = self.fit()

    def transducers(self, angles, side):
        angles = np.atleast_1d(angles) + side * self.play
        xy = np.array(self.geometry["fixed_xy_mm"]) + side * self.shift
        dz = {-1: -0.045, 0: 0, 1: 0.025}[side]
        output = []
        for plane, zero, sign in zip(
            (0.233, 0.581), self.zeros, self.signs, strict=True
        ):
            _, err = sweep(
                2.24 - plane + dz, self.geometry["cube_size_mm"], xy, angle_deg=angles
            )
            output.append(zero + sign * (angles + err))
        return np.asarray(output)

    def fit(self):
        # A full revolution on the benchtop supplies raw-count / external-angle
        # pairs. The mission itself uses the enrolled reader's limited travel.
        reference = np.arange(0, 360, 5.0)
        register = np.rint(self.transducers(reference, 0) / LSB).astype(int) % 4096
        knots = np.arange(0, 360, 5.0)
        correction = []
        for counts, zero, sign in zip(register, self.zeros, self.signs, strict=True):
            measured = counts * LSB
            residual = (zero + sign * reference - measured + 180) % 360 - 180
            correction.append(np.interp(knots, measured, residual, period=360).tolist())
        # Fit tolerances from both end stops on a different external-angle grid.
        # Actual acceptance and mission traces are checked on further held-out angles.
        calibration_check = np.arange(-65, 65.01, 1.0) + 0.125
        maxima = np.zeros(2)
        for state in (-1, 1):
            values = np.rint(self.transducers(calibration_check, state) / LSB) * LSB
            for i in range(2):
                pred = self.signs[i] * (
                    values[i]
                    + np.interp(values[i], knots, correction[i], period=360)
                    - self.zeros[i]
                )
                maxima[i] = max(
                    maxima[i], np.max(abs((pred - calibration_check + 180) % 360 - 180))
                )
        tolerances = (np.ceil(maxima * 10) / 10).tolist()
        return dict(
            external_deg=reference.tolist(),
            training_raw=register.tolist(),
            knots=correction,
            fit_grid_max_residual_deg=maxima.tolist(),
            die_error_deg=tolerances,
            fixture_geometry=self.geometry,
        )

    def options(self, knob, axis):
        ref = self.registration
        profile = replace(
            fixture_dial_profile(axis),
            calibration_id="cube-fixture-" + axis + "-v1",
            gauge_record_sha256=sha256(
                json.dumps(ref, sort_keys=True).encode()
            ).hexdigest(),
            bottom_correction_deg=ref["knots"][0],
            top_correction_deg=ref["knots"][1],
            bottom_error_deg=ref["die_error_deg"][0],
            top_error_deg=ref["die_error_deg"][1],
        )
        profile.check()
        self.profiles[knob] = asdict(profile)

        def transfer(theta):
            values = self.transducers(theta, self.state)[:, 0].tolist()
            self.reads.append(
                dict(knob=knob, target_deg=theta, state=self.state, raw_degrees=values)
            )
            return values

        return dict(profile=profile, die_angles=transfer)

    def report(self):
        return dict(
            registration=self.registration, profiles=self.profiles, readings=self.reads
        )


def witness_geometry(path):
    data = json.loads(path.read_bytes())
    witness = data["witness"]
    return witness["analog_mean_deg"] if "analog_mean_deg" in witness else witness


def review_target(d):
    """Replay the field, raw words, registration and reported intervals for each read."""
    from triAct.rotor_reader.dial import AXES, DialCalibration, DialReader

    logged = d["magnetic_fixture"]
    fixture = TargetFixture(logged["registration"]["fixture_geometry"])
    assert fixture.registration == logged["registration"]
    parked = {}
    max_error = 0.0
    for knob, axis in AXES.items():
        fixture.options(knob, axis)
        cal = DialCalibration(**logged["profiles"][knob])
        assert cal.digest == DialCalibration(**fixture.profiles[knob]).digest
        reads = [r for r in logged["readings"] if r["knob"] == knob]
        native = [w for w in d["native_reader_witnesses"] if w["axis"] == axis]
        assert len(reads) == len(native) == len(d["observations"])
        for i, (r, w) in enumerate(zip(reads, native, strict=True)):
            assert r["state"] == (1 if i == len(reads) - 1 else -1)
            theta = r["target_deg"]
            raw_deg = fixture.transducers(theta, r["state"])[:, 0]
            np.testing.assert_allclose(raw_deg, r["raw_degrees"], atol=1e-10, rtol=0)
            counts = (np.rint(raw_deg / LSB).astype(int) % 4096).tolist()
            assert [row["raw"] for row in w["samples"]] == counts * 3
            assert w["calibration_digest"] == cal.digest
            result = DialReader.estimate(w["samples"], cal)
            assert all(result[k] == w[k] for k in result)
            error = abs(theta - result["dial_deg"])
            assert error <= result["error_deg"]
            max_error = max(max_error, error)
        slip = d.get("park_reader_slip", {})
        parked[knob] = reads[-1]["target_deg"] - (
            slip["offset_deg"] if slip.get("station") == knob else 0
        )
        assert abs(parked[knob] - reads[-2]["target_deg"]) < 0.05
    return dict(
        parked_simulated_shaft_deg=parked,
        max_registered_error_to_simulated_target_deg=max_error,
        raw_words_verified=6 * len(logged["readings"]),
    )
