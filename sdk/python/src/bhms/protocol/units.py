"""UCUM registry and compound dimensional algebra for BHMS, with exact rational conversion.

Conversion only happens when a caller explicitly calls :func:`convert`; nothing in
the protocol converts silently. Arithmetic uses ``Fraction`` so results are the
correctly rounded float (``25 Cel`` -> ``298.15 K`` exactly).

v0.3 expands the built-in registry to 95+ laboratory, industrial, optical, electrical,
fluidics, and mechanical UCUM codes and adds compound product/quotient parsing
(``<num>/<den>`` and ``<a>.<b>`` with positive integer exponents like ``m/s2``).
Angles (``rad``, ``deg``) and rotational counts (``{rev}``) remain distinct from
dimensionless ``1`` so angular or rotational speeds never convert silently to ``Hz``.
"""

from __future__ import annotations

import math
import re
import sys
from fractions import Fraction
from typing import NamedTuple

from bhms.protocol.errors import BhmsError


class Unit(NamedTuple):
    dimension: str
    factor: Fraction  # base = value * factor + offset
    offset: Fraction = Fraction(0)


def _f(s: str) -> Fraction:
    return Fraction(s)


_PSI = _f("0.45359237") * _f("9.80665") / (_f("0.0254") ** 2)
_TORR = Fraction(101325, 760)
_DEG = Fraction(math.pi) / 180
_GRAVITY = _f("9.80665")

# Note: base flow stays L/min (1) for backward compatibility with v0.1/v0.2 budget tables.
UNITS: dict[str, Unit] = {
    # Length
    "m": Unit("length", _f(1)),
    "km": Unit("length", _f(1000)),
    "dm": Unit("length", _f("0.1")),
    "cm": Unit("length", _f("0.01")),
    "mm": Unit("length", _f("0.001")),
    "um": Unit("length", _f("0.000001")),
    "nm": Unit("length", _f("0.000000001")),
    "pm": Unit("length", _f("0.000000000001")),
    "[in_i]": Unit("length", _f("0.0254")),
    "[ft_i]": Unit("length", _f("0.3048")),
    # Area
    "m2": Unit("area", _f(1)),
    "cm2": Unit("area", _f("0.0001")),
    "mm2": Unit("area", _f("0.000001")),
    # Angle
    "rad": Unit("angle", _f(1)),
    "deg": Unit("angle", _DEG),
    "mrad": Unit("angle", _f("0.001")),
    "urad": Unit("angle", _f("0.000001")),
    # Time
    "s": Unit("time", _f(1)),
    "ms": Unit("time", _f("0.001")),
    "us": Unit("time", _f("0.000001")),
    "ns": Unit("time", _f("0.000000001")),
    "min": Unit("time", _f(60)),
    "h": Unit("time", _f(3600)),
    "d": Unit("time", _f(86400)),
    # Velocity & acceleration
    "m/s": Unit("velocity", _f(1)),
    "cm/s": Unit("velocity", _f("0.01")),
    "mm/s": Unit("velocity", _f("0.001")),
    "um/s": Unit("velocity", _f("0.000001")),
    "km/h": Unit("velocity", _f(1000) / 3600),
    "m/s2": Unit("acceleration", _f(1)),
    "mm/s2": Unit("acceleration", _f("0.001")),
    "[g]": Unit("acceleration", _GRAVITY),
    # Angular velocity
    "rad/s": Unit("angular velocity", _f(1)),
    "deg/s": Unit("angular velocity", _DEG),
    # Temperature
    "K": Unit("temperature", _f(1)),
    "Cel": Unit("temperature", _f(1), _f("273.15")),
    "[degF]": Unit("temperature", _f(5) / 9, _f("459.67") * 5 / 9),
    # Volume
    "L": Unit("volume", _f(1)),
    "dL": Unit("volume", _f("0.1")),
    "cL": Unit("volume", _f("0.01")),
    "mL": Unit("volume", _f("0.001")),
    "uL": Unit("volume", _f("0.000001")),
    "nL": Unit("volume", _f("0.000000001")),
    "pL": Unit("volume", _f("0.000000000001")),
    "m3": Unit("volume", _f(1000)),
    "cm3": Unit("volume", _f("0.001")),
    "mm3": Unit("volume", _f("0.000001")),
    # Mass
    "kg": Unit("mass", _f(1)),
    "g": Unit("mass", _f("0.001")),
    "mg": Unit("mass", _f("0.000001")),
    "ug": Unit("mass", _f("0.000000001")),
    "ng": Unit("mass", _f("0.000000000001")),
    "t": Unit("mass", _f(1000)),
    # Force & torque
    "N": Unit("force", _f(1)),
    "kN": Unit("force", _f(1000)),
    "mN": Unit("force", _f("0.001")),
    "uN": Unit("force", _f("0.000001")),
    "N.m": Unit("torque", _f(1)),
    "mN.m": Unit("torque", _f("0.001")),
    # Pressure
    "Pa": Unit("pressure", _f(1)),
    "hPa": Unit("pressure", _f(100)),
    "kPa": Unit("pressure", _f(1000)),
    "MPa": Unit("pressure", _f(1000000)),
    "bar": Unit("pressure", _f(100000)),
    "mbar": Unit("pressure", _f(100)),
    "[psi]": Unit("pressure", _PSI),
    "Torr": Unit("pressure", _TORR),
    "mm[Hg]": Unit("pressure", _TORR),
    # Flow (base = L/min = 1e-3/60 m3/s for v0.1/v0.2 compatibility)
    "L/min": Unit("flow", _f(1)),
    "mL/min": Unit("flow", _f("0.001")),
    "uL/min": Unit("flow", _f("0.000001")),
    "nL/min": Unit("flow", _f("0.000000001")),
    "L/h": Unit("flow", _f(1) / 60),
    "mL/h": Unit("flow", _f("0.001") / 60),
    "L/s": Unit("flow", _f(60)),
    "mL/s": Unit("flow", _f("0.06")),
    "uL/s": Unit("flow", _f("0.00006")),
    # Current, voltage, ramp, resistance, capacitance, inductance, charge, conductance
    "A": Unit("current", _f(1)),
    "mA": Unit("current", _f("0.001")),
    "uA": Unit("current", _f("0.000001")),
    "nA": Unit("current", _f("0.000000001")),
    "V": Unit("voltage", _f(1)),
    "kV": Unit("voltage", _f(1000)),
    "mV": Unit("voltage", _f("0.001")),
    "uV": Unit("voltage", _f("0.000001")),
    "V/s": Unit("voltage slew", _f(1)),
    "mV/s": Unit("voltage slew", _f("0.001")),
    "Ohm": Unit("resistance", _f(1)),
    "kOhm": Unit("resistance", _f(1000)),
    "MOhm": Unit("resistance", _f(1000000)),
    "mOhm": Unit("resistance", _f("0.001")),
    "F": Unit("capacitance", _f(1)),
    "mF": Unit("capacitance", _f("0.001")),
    "uF": Unit("capacitance", _f("0.000001")),
    "nF": Unit("capacitance", _f("0.000000001")),
    "pF": Unit("capacitance", _f("0.000000000001")),
    "H": Unit("inductance", _f(1)),
    "mH": Unit("inductance", _f("0.001")),
    "uH": Unit("inductance", _f("0.000001")),
    "C": Unit("charge", _f(1)),
    "mC": Unit("charge", _f("0.001")),
    "uC": Unit("charge", _f("0.000001")),
    "S": Unit("conductance", _f(1)),
    "mS": Unit("conductance", _f("0.001")),
    "uS": Unit("conductance", _f("0.000001")),
    # Frequency
    "Hz": Unit("frequency", _f(1)),
    "kHz": Unit("frequency", _f(1000)),
    "MHz": Unit("frequency", _f(1000000)),
    "GHz": Unit("frequency", _f(1000000000)),
    # Rotational speed (kept separate from frequency & angular rate)
    "{rev}/s": Unit("rotational speed", _f(1)),
    "{rev}/min": Unit("rotational speed", _f(1) / 60),
    # Power, energy, irradiance
    "W": Unit("power", _f(1)),
    "kW": Unit("power", _f(1000)),
    "mW": Unit("power", _f("0.001")),
    "uW": Unit("power", _f("0.000001")),
    "nW": Unit("power", _f("0.000000001")),
    "J": Unit("energy", _f(1)),
    "kJ": Unit("energy", _f(1000)),
    "mJ": Unit("energy", _f("0.001")),
    "uJ": Unit("energy", _f("0.000001")),
    "W/m2": Unit("irradiance", _f(1)),
    "mW/cm2": Unit("irradiance", _f(10)),
    "uW/cm2": Unit("irradiance", _f("0.01")),
    # Substance & concentration
    "mol": Unit("amount", _f(1)),
    "mmol": Unit("amount", _f("0.001")),
    "umol": Unit("amount", _f("0.000001")),
    "nmol": Unit("amount", _f("0.000000001")),
    "mol/L": Unit("substance concentration", _f(1)),
    "mmol/L": Unit("substance concentration", _f("0.001")),
    "umol/L": Unit("substance concentration", _f("0.000001")),
    "nmol/L": Unit("substance concentration", _f("0.000000001")),
    # Photometry & acoustics & pH
    "lx": Unit("illuminance", _f(1)),
    "lm": Unit("luminous flux", _f(1)),
    "cd": Unit("luminous intensity", _f(1)),
    "dB": Unit("attenuation", _f(1)),
    "[pH]": Unit("acidity", _f(1)),
    # Dimensionless
    "%": Unit("dimensionless", _f("0.01")),
    "1": Unit("dimensionless", _f(1)),
    "[ppm]": Unit("dimensionless", _f("0.000001")),
    "[ppb]": Unit("dimensionless", _f("0.000000001")),
}

ALIASES: dict[str, str] = {
    "rpm": "{rev}/min", "r/min": "{rev}/min", "RPM": "{rev}/min", "rps": "{rev}/s",
    "ppm": "[ppm]", "ppb": "[ppb]", "mM": "mmol/L", "uM": "umol/L", "M": "mol/L",
    "m^3": "m3", "m³": "m3", "l/h": "L/h", "degC": "Cel", "°C": "Cel",
    "psi": "[psi]", "ohm": "Ohm", "pH": "[pH]", "uL/h": "uL/min",
}
"""Common non-UCUM spellings and the registry code to use instead. Never accepted: only named in the refusal's hint."""

# SI dimensional algebra bases for arbitrary compound UCUM expressions (<a>.<b> / <c>).
# Exponents tuple: (L, M, T, I, Theta, N, J_phot, Angle, Rev)
_DimVec = tuple[int, int, int, int, int, int, int, int, int]
_ZERO_DIM: _DimVec = (0, 0, 0, 0, 0, 0, 0, 0, 0)


def _add_dim(a: _DimVec, b: _DimVec, scale: int = 1) -> _DimVec:
    return tuple(a[i] + scale * b[i] for i in range(len(a)))  # type: ignore[return-value]


_SI_PREFIXES: dict[str, Fraction] = {
    "G": _f(1000000000), "M": _f(1000000), "k": _f(1000), "h": _f(100),
    "d": _f("0.1"), "c": _f("0.01"), "m": _f("0.001"), "u": _f("0.000001"),
    "n": _f("0.000000001"), "p": _f("0.000000000001"),
}

# (dim_vec, si_factor, prefixable)
_ATOMS: dict[str, tuple[_DimVec, Fraction, bool]] = {
    "1": (_ZERO_DIM, _f(1), False),
    "%": (_ZERO_DIM, _f("0.01"), False),
    "[ppm]": (_ZERO_DIM, _f("0.000001"), False),
    "[ppb]": (_ZERO_DIM, _f("0.000000001"), False),
    "m": ((1, 0, 0, 0, 0, 0, 0, 0, 0), _f(1), True),
    "[in_i]": ((1, 0, 0, 0, 0, 0, 0, 0, 0), _f("0.0254"), False),
    "[ft_i]": ((1, 0, 0, 0, 0, 0, 0, 0, 0), _f("0.3048"), False),
    "L": ((3, 0, 0, 0, 0, 0, 0, 0, 0), _f("0.001"), True),
    "g": ((0, 1, 0, 0, 0, 0, 0, 0, 0), _f("0.001"), True),
    "t": ((0, 1, 0, 0, 0, 0, 0, 0, 0), _f(1000), False),
    "s": ((0, 0, 1, 0, 0, 0, 0, 0, 0), _f(1), True),
    "min": ((0, 0, 1, 0, 0, 0, 0, 0, 0), _f(60), False),
    "h": ((0, 0, 1, 0, 0, 0, 0, 0, 0), _f(3600), False),
    "d": ((0, 0, 1, 0, 0, 0, 0, 0, 0), _f(86400), False),
    "A": ((0, 0, 0, 1, 0, 0, 0, 0, 0), _f(1), True),
    "K": ((0, 0, 0, 0, 1, 0, 0, 0, 0), _f(1), True),
    "mol": ((0, 0, 0, 0, 0, 1, 0, 0, 0), _f(1), True),
    "cd": ((0, 0, 0, 0, 0, 0, 1, 0, 0), _f(1), True),
    "rad": ((0, 0, 0, 0, 0, 0, 0, 1, 0), _f(1), True),
    "deg": ((0, 0, 0, 0, 0, 0, 0, 1, 0), _DEG, False),
    "{rev}": ((0, 0, 0, 0, 0, 0, 0, 0, 1), _f(1), False),
    "N": ((1, 1, -2, 0, 0, 0, 0, 0, 0), _f(1), True),
    "J": ((2, 1, -2, 0, 0, 0, 0, 0, 0), _f(1), True),
    "W": ((2, 1, -3, 0, 0, 0, 0, 0, 0), _f(1), True),
    "Pa": ((-1, 1, -2, 0, 0, 0, 0, 0, 0), _f(1), True),
    "bar": ((-1, 1, -2, 0, 0, 0, 0, 0, 0), _f(100000), True),
    "Torr": ((-1, 1, -2, 0, 0, 0, 0, 0, 0), _TORR, True),
    "mm[Hg]": ((-1, 1, -2, 0, 0, 0, 0, 0, 0), _TORR, False),
    "[psi]": ((-1, 1, -2, 0, 0, 0, 0, 0, 0), _PSI, False),
    "Hz": ((0, 0, -1, 0, 0, 0, 0, 0, 0), _f(1), True),
    "V": ((2, 1, -3, -1, 0, 0, 0, 0, 0), _f(1), True),
    "C": ((0, 0, 1, 1, 0, 0, 0, 0, 0), _f(1), True),
    "Ohm": ((2, 1, -3, -2, 0, 0, 0, 0, 0), _f(1), True),
    "S": ((-2, -1, 3, 2, 0, 0, 0, 0, 0), _f(1), True),
    "F": ((-2, -1, 4, 2, 0, 0, 0, 0, 0), _f(1), True),
    "H": ((2, 1, -2, -2, 0, 0, 0, 0, 0), _f(1), True),
    "lm": ((0, 0, 0, 0, 0, 0, 1, 0, 0), _f(1), True),
    "lx": ((-2, 0, 0, 0, 0, 0, 1, 0, 0), _f(1), True),
    "[g]": ((1, 0, -2, 0, 0, 0, 0, 0, 0), _GRAVITY, False),
}

_DIM_NAMES: dict[_DimVec, str] = {
    _ZERO_DIM: "dimensionless",
    (1, 0, 0, 0, 0, 0, 0, 0, 0): "length",
    (2, 0, 0, 0, 0, 0, 0, 0, 0): "area",
    (3, 0, 0, 0, 0, 0, 0, 0, 0): "volume",
    (0, 1, 0, 0, 0, 0, 0, 0, 0): "mass",
    (0, 0, 1, 0, 0, 0, 0, 0, 0): "time",
    (0, 0, 0, 1, 0, 0, 0, 0, 0): "current",
    (0, 0, 0, 0, 1, 0, 0, 0, 0): "temperature",
    (0, 0, 0, 0, 0, 1, 0, 0, 0): "amount",
    (0, 0, 0, 0, 0, 0, 1, 0, 0): "luminous",
    (0, 0, 0, 0, 0, 0, 0, 1, 0): "angle",
    (1, 0, -1, 0, 0, 0, 0, 0, 0): "velocity",
    (1, 0, -2, 0, 0, 0, 0, 0, 0): "acceleration",
    (0, 0, -1, 0, 0, 0, 0, 1, 0): "angular velocity",
    (0, 0, -1, 0, 0, 0, 0, 0, 1): "rotational speed",
    (3, 0, -1, 0, 0, 0, 0, 0, 0): "flow",
    (1, 1, -2, 0, 0, 0, 0, 0, 0): "force",
    (2, 1, -2, 0, 0, 0, 0, 0, 0): "energy/torque",
    (-1, 1, -2, 0, 0, 0, 0, 0, 0): "pressure",
    (0, 0, -1, 0, 0, 0, 0, 0, 0): "frequency",
    (2, 1, -3, 0, 0, 0, 0, 0, 0): "power",
    (0, 1, -3, 0, 0, 0, 0, 0, 0): "irradiance",
    (2, 1, -3, -1, 0, 0, 0, 0, 0): "voltage",
    (2, 1, -4, -1, 0, 0, 0, 0, 0): "voltage slew",
    (-3, 0, 0, 0, 0, 1, 0, 0, 0): "substance concentration",
    (0, 0, 1, 1, 0, 0, 0, 0, 0): "charge",
}

_TERM_RE = re.compile(r"^(.+?)(-?[1-9][0-9]*)?$")


def _parse_atom(token: str) -> tuple[_DimVec, Fraction] | None:
    if token in _ATOMS:
        vec, factor, _ = _ATOMS[token]
        return vec, factor
    # Try single-char prefix before a prefixable base atom
    if len(token) >= 2 and token[0] in _SI_PREFIXES:
        base = token[1:]
        entry = _ATOMS.get(base)
        if entry is not None and entry[2]:
            return entry[0], entry[1] * _SI_PREFIXES[token[0]]
    return None


def _parse_compound(expr: str) -> Unit | None:
    """Parse `<num>[/<den>]` UCUM compound units into a normalized `Unit`."""
    if not isinstance(expr, str) or not expr or expr in ALIASES:
        return None
    if expr.count("/") > 1 or " " in expr or "^" in expr:
        return None
    num_str, _, den_str = expr.partition("/")
    if not num_str:
        return None
    if "/" in expr and not den_str:
        return None
    dim: _DimVec = _ZERO_DIM
    factor = _f(1)
    for sign, part in ((1, num_str), (-1, den_str)):
        if not part:
            continue
        for raw in part.split("."):
            if not raw:
                return None
            # Exact atom match first (handles bracketed/single tokens cleanly)
            parsed = _parse_atom(raw)
            exp = 1
            if parsed is None:
                m = re.match(r"^([A-Za-z\{\}\[\]_]+?)([2-9]|1[0-9]?)$", raw)
                if not m:
                    return None
                parsed = _parse_atom(m.group(1))
                if parsed is None:
                    return None
                exp = int(m.group(2))
            atom_dim, atom_fac = parsed
            dim = _add_dim(dim, atom_dim, sign * exp)
            factor = factor * (atom_fac ** (sign * exp))
    name = _DIM_NAMES.get(dim, f"compound{dim}")
    # Align compound dimensions whose registry base is non-SI:
    # - flow: registry base is L/min (1 m3/s = 60_000 L/min)
    # - volume: registry base is L (1 m3 = 1_000 L)
    # - substance concentration: registry base is mol/L (1 mol/m3 = 0.001 mol/L)
    if name == "flow":
        factor = factor * _f(60000)
    elif name == "volume":
        factor = factor * _f(1000)
    elif name == "substance concentration":
        factor = factor / _f(1000)
    elif name == "energy/torque":
        # Distinguish force*length torque compounds (e.g. kN.m, mN.m) from energy (J)
        tokens = [t.rstrip("0123456789") for t in num_str.split(".")]
        name = "torque" if any(t.endswith("N") for t in tokens) and not den_str else "energy"
    return Unit(name, factor)


def _lookup(unit: str) -> Unit:
    found = UNITS.get(unit) if isinstance(unit, str) else None
    if found is None:
        found = _parse_compound(unit)
    if found is None:
        alias = ALIASES.get(unit) if isinstance(unit, str) else None
        meant = f"write {alias} for {unit}; " if alias else ""
        raise BhmsError("INVALID_ARGUMENT", f"unknown unit {unit!r}", field="unit",
                        hint=f"{meant}use one of the supported UCUM codes: {', '.join(UNITS)}")
    return found


def compatible(a: str, b: str) -> bool:
    """True only when both units share a dimension. Unknown units raise INVALID_ARGUMENT."""
    return _lookup(a).dimension == _lookup(b).dimension


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` between units of the same dimension.

    Raises INVALID_ARGUMENT for unknown units or non-finite/non-numeric values,
    UNIT_MISMATCH for incompatible dimensions and OUT_OF_RANGE when the result is
    not a finite double. Pure; thread-safe.
    """
    src, dst = _lookup(from_unit), _lookup(to_unit)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BhmsError("INVALID_ARGUMENT", f"value {value!r} must be a finite number", field="value",
                        hint="pass an int or finite float")
    if src.dimension != dst.dimension:
        raise BhmsError("UNIT_MISMATCH", f"cannot convert {from_unit} to {to_unit}", field="unit",
                        bound=to_unit,
                        hint=f"{from_unit} is {src.dimension}, {to_unit} is {dst.dimension}; supply a {dst.dimension} unit")
    if from_unit == to_unit:
        return value
    # Decimal shortest repr, so 298.15 means 298.15 rather than its binary neighbour.
    base = Fraction(repr(value)) * src.factor + src.offset
    exact = (base - dst.offset) / dst.factor
    try:
        result = float(exact)
        if result == 0 and exact:
            raise BhmsError("OUT_OF_RANGE", f"{value!r} {from_unit} rounds to zero in {to_unit}",
                            field="value", hint="use a smaller unit")
        return result
    except OverflowError:
        raise BhmsError("OUT_OF_RANGE", f"{value!r} {from_unit} is too large to express in {to_unit} as a number",
                        field="value", bound={"maximum": sys.float_info.max},
                        hint=f"the converted value exceeds the largest finite double; keep the value in {from_unit}") from None
