"""High-fidelity optical microscope defocus imaging and Hagen-Poiseuille fluidics ODE."""

from __future__ import annotations

import io
import math
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from examples.bhms.hifi_lab.chips import BMP280Chip, CANopenStageNode, INA219Chip

_REPO = Path(__file__).resolve().parents[3]
_SIMLAB_SRC = _REPO / "simlab" / "src"
if _SIMLAB_SRC.is_dir() and str(_SIMLAB_SRC) not in sys.path:
    sys.path.insert(0, str(_SIMLAB_SRC))

from simlab import imaging as _sim_imaging  # noqa: E402


class OpticalMicroscopePhysics:
    """Thin-lens optical microscope emulator wired to a :class:`CANopenStageNode` stage.

    Models Z-dependent Gaussian defocus blur across real magnification objectives (4x..40x),
    Poisson photon shot noise, read noise, lateral stage pan over a 2048x2048 high-res sample
    with fiducial crosshairs and thick-film resistor geometry, and lossless PNG output.
    """

    def __init__(
        self,
        stage: CANopenStageNode,
        *,
        z_true_um: float = 42.0,
        x_true_um: float = 0.0,
        y_true_um: float = 0.0,
        seed: int = 7104,
    ) -> None:
        self.stage = stage
        self.z_true_um = z_true_um
        self.x_true_um = x_true_um
        self.y_true_um = y_true_um
        self.objective_x = 20
        self.exposure_ms = 25.0
        self.led_pct = 75.0
        self._rng = np.random.default_rng(seed)

        # Generate high-res textured biological/microstructure specimen + clear fiducial resistor pattern
        base = _sim_imaging.make_specimen(self._rng)  # (2048, 2048) float32 in [0, 1]
        img_u8 = np.clip(base * 200.0 + 25.0, 0, 255).astype(np.uint8)
        pil = Image.fromarray(img_u8, mode="L")
        draw = ImageDraw.Draw(pil)
        cx, cy = 1024, 1024
        # Gold/dark micro-resistor serpentine & alignment crosshairs so visual focus is unmistakably clear
        draw.rectangle([cx - 260, cy - 120, cx + 260, cy + 120], outline=15, width=10)
        for offset in range(-200, 210, 50):
            y0, y1 = (cy - 95, cy + 95)
            draw.line([(cx + offset, y0), (cx + offset, y1)], fill=20, width=12)
        for dx, dy in [(-320, -200), (320, 200), (-320, 200), (320, -200)]:
            draw.line([(cx + dx - 30, cy + dy), (cx + dx + 30, cy + dy)], fill=245, width=6)
            draw.line([(cx + dx, cy + dy - 30), (cx + dx, cy + dy + 30)], fill=245, width=6)
        self.specimen = np.asarray(pil, dtype=np.float32) / np.float32(255.0)
        self.frames_captured = 0
        self.last_focus_metric = 0.0
        self.last_sigma_px = 0.0

    def set_optics(
        self,
        *,
        objective_x: int | None = None,
        exposure_ms: float | None = None,
        led_pct: float | None = None,
    ) -> None:
        if objective_x is not None:
            if objective_x not in _sim_imaging.OBJECTIVES:
                raise ValueError(f"Unsupported objective {objective_x}x; valid={_sim_imaging.OBJECTIVES}")
            self.objective_x = objective_x
        if exposure_ms is not None:
            if not (1.0 <= exposure_ms <= 2000.0):
                raise ValueError("exposure_ms must be within [1, 2000]")
            self.exposure_ms = exposure_ms
        if led_pct is not None:
            if not (0.0 <= led_pct <= 100.0):
                raise ValueError("led_pct must be within [0, 100]")
            self.led_pct = led_pct

    def capture_frame(self) -> tuple[bytes, dict[str, Any]]:
        """Render current stage view as an 8-bit RGB PNG + sharpness & radiometric telemetry."""
        x_um, y_um, z_um = self.stage.position_um()
        # Scale displacement to specimen coordinates (3.0 px per um offset relative to specimen center)
        dx_um = x_um - self.x_true_um
        dy_um = y_um - self.y_true_um
        dz_um = z_um - self.z_true_um

        eff_exposure_ms = max(2.0, self.exposure_ms * (self.led_pct / 75.0))
        expected = _sim_imaging.expected_counts(
            self.specimen,
            x_um=dx_um * 3.0,
            y_um=dy_um * 3.0,
            dz_um=dz_um,
            magnification=float(self.objective_x),
            exposure_ms=eff_exposure_ms,
        )
        counts = _sim_imaging.sample_counts(expected, self._rng)
        sharp = float(_sim_imaging.sharpness(counts))
        sigma = float(_sim_imaging.defocus_sigma_px(dz_um, float(self.objective_x)))

        # Auto-contrast safely based on expected sensor saturation ceiling so defocus vs focus pops cleanly
        p_max = max(50.0, float(np.percentile(counts, 99.7)))
        norm_u8 = np.clip((counts / p_max) * 245.0, 0, 255).astype(np.uint8)
        # Mild pseudo-brightfield cyan-green tint + bright crosshair overlay for clarity
        rgb = np.stack([
            np.clip(norm_u8 * 0.90, 0, 255).astype(np.uint8),
            norm_u8,
            np.clip(norm_u8 * 0.96, 0, 255).astype(np.uint8),
        ], axis=-1)
        pil = Image.fromarray(rgb, mode="RGB")
        buf = io.BytesIO()
        pil.save(buf, format="PNG", compress_level=3)
        png_bytes = buf.getvalue()

        self.frames_captured += 1
        self.last_focus_metric = sharp
        self.last_sigma_px = sigma

        meta = {
            "width_px": _sim_imaging.FRAME_PX,
            "height_px": _sim_imaging.FRAME_PX,
            "sharpness": round(sharp, 2),
            "defocus_sigma_px": round(sigma, 3),
            "mean_counts": round(float(np.mean(counts)), 2),
            "objective_x": self.objective_x,
            "exposure_ms": round(self.exposure_ms, 2),
            "stage_z_um": round(z_um, 3),
        }
        return png_bytes, meta


@dataclass
class FluidicsPumpPhysics:
    """Hagen-Poiseuille microfluidic syringe pump ODE coupled to BMP280 & INA219."""

    bmp280: BMP280Chip | None = None
    ina219: INA219Chip | None = None
    reservoir_ul: float = 2000.0
    p_atm_pa: float = 101_325.0
    hyd_res_pa_per_ul_s: float = 450.0  # 450 Pa per (uL/s) -> 50 uL/s adds +22.5 kPa
    clog_factor: float = 1.0
    max_pressure_kpa: float = 180.0
    seed: int = 9923

    primed: bool = False
    dispensed_total_ul: float = 0.0
    line_pressure_pa: float = field(init=False)
    flow_rate_ul_s: float = 0.0
    purges_executed: int = 0
    overpressure_fault: bool = False
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self.line_pressure_pa = self.p_atm_pa
        self._rng = random.Random(self.seed)
        self._sync_chips()

    def _sync_chips(self) -> None:
        if self.bmp280 is not None:
            self.bmp280.set_state(pressure_pa=self.line_pressure_pa)
        if self.ina219 is not None:
            # Motor idle 0.12 A + pressure-flow shaft load
            dp_kpa = max(0.0, (self.line_pressure_pa - self.p_atm_pa) / 1000.0)
            i_motor = 0.14 + 0.018 * dp_kpa + 0.008 * abs(self.flow_rate_ul_s)
            self.ina219.set_load(bus_v=24.0, current_a=i_motor)

    def prime(self) -> dict[str, Any]:
        if self.reservoir_ul < 20.0:
            raise ValueError("Reservoir empty (<20 uL); cannot prime")
        self.flow_rate_ul_s = 20.0
        self.line_pressure_pa = self.p_atm_pa + 20.0 * self.hyd_res_pa_per_ul_s * self.clog_factor
        self._sync_chips()
        self.reservoir_ul -= 10.0
        self.primed = True
        self.flow_rate_ul_s = 0.0
        self.line_pressure_pa = self.p_atm_pa + 350.0  # residual meniscus capillary pressure
        self._sync_chips()
        return {
            "primed": True,
            "reservoir_ul": round(self.reservoir_ul, 2),
            "line_pressure_kpa": round(self.line_pressure_pa / 1000.0, 3),
        }

    def dispense(self, volume_ul: float, rate_ul_s: float = 25.0) -> dict[str, Any]:
        if volume_ul <= 0.0:
            raise ValueError("volume_ul must be positive")
        if rate_ul_s <= 0.0 or rate_ul_s > 150.0:
            raise ValueError("rate_ul_s must be within (0, 150]")
        if volume_ul > self.reservoir_ul:
            raise ValueError(f"Insufficient reagent ({self.reservoir_ul:.1f} uL remaining)")
        dp_pa = rate_ul_s * self.hyd_res_pa_per_ul_s * self.clog_factor
        peak_pa = self.p_atm_pa + dp_pa
        if peak_pa / 1000.0 > self.max_pressure_kpa:
            self.overpressure_fault = True
            self.line_pressure_pa = peak_pa
            self._sync_chips()
            raise RuntimeError(f"Overpressure trip at {peak_pa / 1000.0:.1f} kPa (clog_factor={self.clog_factor})")

        self.flow_rate_ul_s = rate_ul_s
        self.line_pressure_pa = peak_pa
        self._sync_chips()

        # Subtle physical stochastic meniscus precision (±0.2% ± 0.05 uL)
        actual_ul = max(0.0, volume_ul * (1.0 + self._rng.gauss(0.0, 0.0015)))
        self.reservoir_ul -= actual_ul
        self.dispensed_total_ul += actual_ul
        self.primed = True

        # Line relaxes back to near atmospheric after stroke
        self.flow_rate_ul_s = 0.0
        self.line_pressure_pa = self.p_atm_pa + 250.0
        self._sync_chips()

        return {
            "dispensed_ul": round(actual_ul, 3),
            "peak_pressure_kpa": round(peak_pa / 1000.0, 3),
            "reservoir_ul": round(self.reservoir_ul, 2),
        }

    def purge(self, volume_ul: float = 100.0) -> dict[str, Any]:
        self.purges_executed += 1
        actual = min(volume_ul, self.reservoir_ul)
        self.reservoir_ul -= actual
        self.primed = False
        self.line_pressure_pa = self.p_atm_pa
        self._sync_chips()
        return {"purged_ul": round(actual, 2), "reservoir_ul": round(self.reservoir_ul, 2)}
