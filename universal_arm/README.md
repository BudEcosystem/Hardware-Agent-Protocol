# TendoBrick v1.4.0 — Universal Composable Robotic Arm Primitives Under ₹10,000 INR

**Build-from-scratch bio-inspired robotic arm primitives (`P1`–`P6`), passive Maxwell auto-tool-changer (`K-DOCK`), 5 universal adapters (`T1`–`T5`), formal Lean 4 proofs, 112-device MuJoCo 4.1.0 verification, Blender 3D CAD & STLs, KiCad schematics & 2-layer PCB, C99 BHMS-Compact v3 firmware, and turnkey Path B physical bench qualification.**

<p align="center">
  <img src="cad/renders/arm_assembled_iso.png" alt="TendoBrick Universal Arm Assembled" width="85%" />
</p>

## Headline Specifications (`TENDOBRICK-V1.4.0`)

| Metric | Verified Value | Proof / Source |
|---|---|---|
| **Delivered Indian Retail BOM** | **₹9,943 INR** (42 live-verified lines, `₹57` below ₹10,000 ceiling) | [bom/bom_inr.csv](bom/bom_inr.csv) · [bom/verify_bom.py](bom/verify_bom.py) |
| **Passive DIY Custom Adapter Plate** | **₹55 INR** (3 balls + 3 keeper discs + 1 E24 resistor, 24 auto-ID bins) | [docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md) |
| **Reach / Moving Mass / Payload** | `500 mm` (`L1=205, L2=205, L3=90 mm`) · `520 g` moving arm · `500 g` rated (`897 g` static), scales to **`3.0 kg`** via `2×` parallel muscle pods | [spec/architecture.json](spec/architecture.json) |
| **Optical Fine-Focus Precision** | **`76.4 nm`** (`< 0.50 µm` on `200 µm/rev` microscope knob; `22.1 nm` C99 J6 loop) | [sim/results_112_devices.json](sim/results_112_devices.json) |
| **Cascaded Tool Recoil (Nail Gun)** | Exact Newton's 3rd Law **`314.16 N / 3 ms`**, **`0.853 mm`** arm deflection, **`138.5 ms`** settle | [sim/run_112_devices_mujoco.py](sim/run_112_devices_mujoco.py) |
| **Emergency Stop Passive Hold** | **0.0 W** self-locking worm gearmotors (IEC 60204-1 Cat-0, `< 0.50 mm` sag) | [sim/verify_primitives_mujoco.py](sim/verify_primitives_mujoco.py) |
| **3D Printing Budget** | **22 / 22 watertight STLs** (`788.2 g` net / `906.4 g` gross — fits inside **1× 1 kg PETG spool** on any `220×220 mm` printer) | [cad/out/stl_verification_report.json](cad/out/stl_verification_report.json) |
| **Formal Proofs & Multi-Physics** | **13 / 13 Lean 4 theorems (`0 sorry`)** · CalculiX thermal (`61.19 °C`) & Z-delam (`SF = 3.13×`) · Ngspice crosstalk (`0.41 mV`) · 2-layer PCB (`0` DRC errors) | [proofs/UniversalArmTheorems.lean](proofs/UniversalArmTheorems.lean) |
| **Real-World Devices & Safety** | **112 / 112 devices** (7 domains + 12 cascaded tools) · **20 / 20** pixel-only visual servoing (`0.406 mm` mean) · ISO/TS 15066 Collaborative (`≤ 15 N, ≤ 0.25 m/s`) & Workshop modes | [bhms_arm_server.py](bhms_arm_server.py) |

---

## Visual Overview

<p align="center">
  <img src="cad/renders/primitives_exploded.png" alt="Six Primitives P1-P6" width="49%" />
  <img src="cad/renders/kdock_maxwell_detail.png" alt="P5 K-DOCK Maxwell Coupling Detail" width="49%" />
</p>
<p align="center">
  <img src="cad/renders/adapters_lineup.png" alt="Adapters T1-T5 and Blank Plate" width="49%" />
  <img src="electronics/schematic_diagram.png" alt="Electronics Schematic" width="49%" />
</p>

---

## Directory Structure

| Folder / File | Contents |
|---|---|
| [`spec/`](spec/) | Canonical machine-readable [`architecture.json`](spec/architecture.json) (`1.4.0`) and [`ARCHITECTURE.md`](spec/ARCHITECTURE.md) |
| [`proofs/`](proofs/) | [`UniversalArmTheorems.lean`](proofs/UniversalArmTheorems.lean) — 13 machine-checked Lean 4 `v4.37.0` theorems (`0 sorry`, `0` custom axioms) |
| [`sim/`](sim/) | MuJoCo 4.1.0 [`verify_primitives_mujoco.py`](sim/verify_primitives_mujoco.py), [`device_zoo_112.py`](sim/device_zoo_112.py), [`run_112_devices_mujoco.py`](sim/run_112_devices_mujoco.py), and verified JSON outputs |
| [`cad/`](cad/) | Parametric Blender 4.0.2 [`generate_blender_cad.py`](cad/generate_blender_cad.py), [`tendobrick_universal_arm.blend`](cad/out/tendobrick_universal_arm.blend), `.glb`, 22 watertight `.stl` files, B-Rep `.step` parts, and studio renders |
| [`electronics/`](electronics/) | KiCad 7+8 [`tendobrick_v131.kicad_sch`](electronics/tendobrick_v131.kicad_sch), netlist, vector/PNG schematic, Ngspice decks, [`ELECTRONICS_SPEC.md`](electronics/ELECTRONICS_SPEC.md), and DRC-clean 2-layer PCB + Gerbers in [`electronics/pcb/`](electronics/pcb/) |
| [`bom/`](bom/) | Exact 42-line Indian BOM [`bom_inr.csv`](bom/bom_inr.csv) (`₹9,943`) and automated CSV↔JSON↔Lean cross-checker [`verify_bom.py`](bom/verify_bom.py) |
| [`firmware/`](firmware/) | Portable C99 BHMS-Compact v3 firmware ([`tendobrick_ctrl.c`](firmware/tendobrick_ctrl.c)) with 4×4 Barrett-WAM decoupling, AS5600 eccentricity LUT, TSA Hall watchdog, ISO/TS 15066 dual modes, `60 Hz` LPF, and 11 ASan/UBSan unit tests |
| [`docs/`](docs/) | Complete hobbyist build-from-scratch manual: [`BUILD_GUIDE.md`](docs/BUILD_GUIDE.md) |
| [`studio/`](studio/) | Hot-reloading **MuJoCo Studio** 3D workstation (`messages.py`, `sim_plugin.py`, `viewer_plugin.py`) + SimReady `mujoco-audit` asset (`0` Tier-1 FAILs) |
| [`bhms_arm_server.py`](bhms_arm_server.py) & [`tests/`](tests/) | Full **Bud BHMS v0.4** `DeviceServer` (`tendobrick-arm`), 112-device E2E pytest suite, and live `bhms hil` commissioning report |
| [`stress_tests/`](stress_tests/) | **Path A** stress tests: CalculiX thermal/modal/Z-delam FEA, Ngspice PWM crosstalk, compiled C99 FIL 10-fault injection, 240-episode `T0`–`T4` gauntlet, 20-trial pixel-only visual servoing, ISO/TS 15066 audit, BHMS chaos soak, and full 3,325-test SDK regression |
| [`bench_qual/`](bench_qual/) | **Path B** turnkey physical bench qualification suite (`B1`–`B5`, `--mode hardware` / `--mode hil-dry-run`), SHA-256 tamper-evident dossier, and printable [`PHYSICAL_QUALIFICATION_PROTOCOL.md`](bench_qual/PHYSICAL_QUALIFICATION_PROTOCOL.md) |

---

## Quick Reproduction Commands

```bash
# 1. Verify formal proofs & BOM parity
lean universal_arm/proofs/UniversalArmTheorems.lean
universal_arm/.venv/bin/python universal_arm/bom/verify_bom.py

# 2. Build & test C99 firmware (ASan + UBSan) and run live MuJoCo C99 FIL fault suite
make -C universal_arm/firmware clean test
gcc -std=c99 -O2 -Wall -Wextra -Werror -fPIC -shared \
  -o universal_arm/stress_tests/fil/libtendobrick.so universal_arm/firmware/tendobrick_ctrl.c -lm
universal_arm/.venv/bin/python universal_arm/stress_tests/fil/run_c99_fil_fault_suite.py

# 3. Run all 112 real-world devices in MuJoCo 4.1.0 & end-to-end through Bud BHMS v0.4
universal_arm/.venv/bin/python universal_arm/sim/run_112_devices_mujoco.py
universal_arm/.venv/bin/pytest -v universal_arm/tests/test_bhms_112_devices.py

# 4. Run Path B bench qualification dry-run (or pass --mode hardware --port /dev/ttyUSB0 on Unit #1)
universal_arm/.venv/bin/python universal_arm/bench_qual/bench_physical_hil.py --mode hil-dry-run
```
