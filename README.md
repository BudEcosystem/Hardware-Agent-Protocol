# Bud Hardware Model Standard (`BHMS v0.4`) & `TendoBrick v1.4.0`

**The open protocol, SDK suite, and composable sub-₹10,000 INR robotic arm stack for AI agents operating the physical world.**

> **Digital AI agents** have a universal interface (`bash` + `MCP`) to operate almost any software on Earth. **Physical AI agents** have lacked both a safe universal control protocol and an affordable, infinitely extensible mechanical actuator. This repository delivers **both**:
> 1. **BHMS v0.4 (`2027-01-15`)** — a universal, safety-first hardware control protocol (JSON-RPC 2.0 + 200–250 Hz binary real-time control + standardized `device.md` Agent Manuals & `SKILL.md` Agent Skills) spanning microcontrollers, cameras, drones, optical microscopes, laboratory instruments, and industrial cells.
> 2. **TendoBrick v1.4.0 (`universal_arm/`)** — a first-principles, Lego-like set of **6 composable robotic arm primitives** + passive Maxwell automatic tool changer (`K-DOCK`) + **5 universal adapters** buildable from scratch in India for **₹9,943 INR (≤ ₹10,000)** with zero CNC machining, formally proved in **Lean 4 (13 theorems, `0 sorry`)** and physics-verified across **112 real-world devices and 12 cascaded tools** in **MuJoCo 4.1.0**.

<p align="center">
  <img src="universal_arm/cad/renders/arm_assembled_iso.png" alt="TendoBrick v1.4.0 Universal Robotic Arm with 5-Bay Auto-Tool-Change Rack" width="88%" />
</p>

> *Independent open-source research and engineering project (intended agent host: `Bud-Meta-Harness`). This project is **not** an implementation of Anthropic's unpublished MHS specification.*

---

## Key Verified Numbers at a Glance

| Pillar | Verified Result | Source / Proof |
|---|---|---|
| **Protocol & Multi-SDK Regression** | **`3,325` tests passing, `0` failures** (`2,657` Python + `657` TypeScript + `11` C/C++ ASan/UBSan) | [full_sdk_regression_results.json](universal_arm/stress_tests/safety_chaos/full_sdk_regression_results.json) |
| **Standardized Device Manuals & Skills** | **`33` devices** with validated `device.md/1.0` manuals & `bhms-skill/1.0` agent skills | [devices/README.md](devices/README.md) |
| **TendoBrick Verified Indian BOM** | **`₹9,943 INR`** delivered (42 live-verified lines, `₹55` per DIY blank tool plate, fits inside one 1 kg PETG spool) | [bom_inr.csv](universal_arm/bom/bom_inr.csv) |
| **Formal Math & Physics Proofs** | **`13 / 13` Lean 4 `v4.37.0` theorems** (`0` errors, `0 sorry`, `0` custom axioms) | [UniversalArmTheorems.lean](universal_arm/proofs/UniversalArmTheorems.lean) |
| **Real-World Manipulation Verification** | **`112 / 112` devices passing (100%)** across 7 domains + **12 cascaded tools** (`756,587` MuJoCo 4.1.0 steps) | [results_112_devices.json](universal_arm/sim/results_112_devices.json) |
| **Optical Precision & Cascaded Recoil** | **`76.4 nm`** (`< 0.50 µm`) microscope fine focus · **`314.16 N`** nail-gun recoil absorbed (`0.85 mm` arm deflection) | [verify_primitives_mujoco.py](universal_arm/sim/verify_primitives_mujoco.py) |
| **Pixel-Only Eye-in-Hand Visual Servoing** | **`20 / 20` (100%)** success strictly from rendered `320×240` RGB frames (`0.406 mm` mean XY error, `0` oracle reads) | [pixel_vs_results.json](universal_arm/stress_tests/gauntlet_vision/pixel_vs_results.json) |
| **Multi-Physics FEA, SPICE & PCB DRC** | CalculiX thermal (`61.19 °C < 75 °C` PETG `T_g`) + Z-delam (`SF = 3.13×`) · Ngspice crosstalk (`17,473×` cut to `0.41 mV`) · 2-layer KiCad PCB **`0` DRC errors** | [fea_stress_summary.json](universal_arm/stress_tests/fea/fea_stress_summary.json), [drc_report.json](universal_arm/electronics/pcb/drc_report.json) |
| **C99 Firmware & HIL Commissioning** | **`11 / 11`** ASan/UBSan unit tests · **`10 / 10`** live MuJoCo C99 FIL fault tests · **`bhms hil` `10 / 10` PASS** (`0.73 ms` E-stop p50, `0.29 ms` 250 Hz RT RTT) | [tendobrick_ctrl.c](universal_arm/firmware/tendobrick_ctrl.c), [hil_tendobrick_report.json](universal_arm/tests/hil_tendobrick_report.json) |
| **Distributed BHMS Chaos Soak** | **`2,505` ops** across 4 competing agents, **`36 / 36` WAL idempotent replay (`0` duplicate actuations)**, **`0` FD leak** | [bhms_chaos_results.json](universal_arm/stress_tests/safety_chaos/bhms_chaos_results.json) |

---

## Table of Contents

1. [Why BHMS + TendoBrick?](#why-bhms--tendobrick)
2. [System Architecture](#system-architecture)
3. [TendoBrick v1.4.0 — The ₹9,943 Universal Robotic Arm](#tendobrick-v140--the-9943-universal-robotic-arm)
4. [Tech Stack & Repository Map](#tech-stack--repository-map)
5. [Installation](#installation)
6. [Hands-On Tutorials](#hands-on-tutorials)
   - [Tutorial 1 — 2-Minute Quickstart (CLI & Python)](#tutorial-1--2-minute-quickstart-cli--python)
   - [Tutorial 2 — Connect Any AI Agent (MCP, Anthropic, OpenAI, LangGraph, Claude Code/Codex)](#tutorial-2--connect-any-ai-agent-mcp-anthropic-openai-langgraph-claude-codecodex)
   - [Tutorial 3 — Build Your Own BHMS v0.4 Device Server](#tutorial-3--build-your-own-bhms-v04-device-server)
   - [Tutorial 4 — Run TendoBrick in MuJoCo 4.1.0 & Interactive MuJoCo Studio](#tutorial-4--run-tendobrick-in-mujoco-410--interactive-mujoco-studio)
   - [Tutorial 5 — Build & Commission Your Own ₹9,943 Physical Arm From Scratch](#tutorial-5--build--commission-your-own-9943-physical-arm-from-scratch)
   - [Tutorial 6 — Multi-Device Gateways, Bounded Programs & Embedded MCUs](#tutorial-6--multi-device-gateways-bounded-programs--embedded-mcus)
7. [Validation, Stress Testing & Honest Production-Readiness Boundary](#validation-stress-testing--honest-production-readiness-boundary)
8. [Historical HMS Runtime & Reference Documentation](#historical-hms-runtime--reference-documentation)

---

## Why BHMS + TendoBrick?

### 1. Why Chat Tool Protocols (`MCP`) Break on Physical Hardware
Chat tools assume actions are fast, stateless, reversible, and isolated. Physical hardware is none of those. **BHMS v0.4 (`2027-01-15`)** keeps MCP's familiar JSON-RPC 2.0 shape while adding the exact seven semantics physical work requires:

- **Durable Operations (`actions/invoke`, `operations/*`):** Every physical action returns a server-minted `operationId` with an explicit state machine (`queued → running → completed | failed | canceled | unknown`), SQLite WAL crash recovery, and verified post-condition evidence.
- **Idempotent Replay (`operationKey`):** Network retries with the same `operationKey` and arguments return the exact original operation (`replayed: true`) and **never actuate hardware twice**; conflicting arguments are rejected with `KEY_CONFLICT`.
- **Fenced Exclusive Leases (`leases/*`):** Exclusive physical resources use TTL leases with strictly monotonic fences (`FENCED` on stale holders), preventing two agents from fighting over an arm, drone, or laser.
- **Evidence-Backed Observations (`properties/read`):** Every reading declares its provenance (`measured`, `reported`, `commanded`, `estimated`, `simulated`), UCUM unit, age, quality, and optional freshness preconditions (`requiresFresh`).
- **Always-Available Out-of-Band `stop`:** A dedicated stop path that never queues behind leases or slow operations, revokes active authority, and latches post-stop safety lockout (`stopLockout: true`) requiring explicit `rearm`.
- **Bounded Programs (`programs/*`) & Budgets:** Validated multi-step sequences with declared worst-case durations and cumulative grant budgets reserved at admission.
- **Dual-Plane Control (`io.bhms/realtime.v1` + `io.bhms/frames.v1`):** Durable System-2 mission actions paired with a zero-fsync **200–250 Hz System-1 continuous control channel** (PX4-style pre-arm warmup, deterministic Control Barrier Function `SafetyBarrier`, VLA action chunks, and `150 ms` monotonic deadman failsafe) plus live 6-DOF spatial frame transforms.
- **Agent-Readable Manuals (`device.md/1.0`) & Skills (`bhms-skill/1.0`):** Standardized operator manuals served live with machine-synthesized `enforced_constraints`, paired with copy-pasteable `SKILL.md` playbooks so any LLM operates equipment safely on Turn 1.

### 2. Why Traditional Robotic Arms Fail the Sub-₹10,000 Universal Goal
Mounting motors inside every joint creates a compounding weight-and-cost spiral (`₹22,000–₹2,00,000+`), causes catastrophic payload drops on E-stop power-cut, prevents linear scaling, and leaves agents unable to swap tools automatically. **TendoBrick v1.4.0** solves all four by copying human forearm biomechanics (base-clustered self-locking worm muscles + braided Dyneema tendons + rolling condyles + forearm twisted-string booster + passive 3-ball Maxwell magnetic tool changer).

---

## System Architecture

```mermaid
flowchart TB
    subgraph AGENTS["AI Agents & Developer Harnesses"]
        A1["Claude / Anthropic SDK"]
        A2["OpenAI Agents SDK"]
        A3["LangChain / LangGraph"]
        A4["Claude Code / Codex / OpenCode / Pi"]
    end

    subgraph SURFACE["Agent Surface & Knowledge Layer"]
        B1["AgentBridge / MCP 2.0 (<= 8 Model Tools)"]
        B2["Live Manuals (device.md/1.0 + enforced_constraints)"]
        B3["Agent Skills (devices/*/SKILL.md — 33 Devices)"]
    end

    subgraph CORE["Bud BHMS v0.4 Gateway & Control Plane"]
        C1["System-2 Durable Plane<br/>JSON-RPC 2.0 · SQLite WAL · Leases & Fencing · Budgets · Programs"]
        C2["System-1 Real-Time Plane (io.bhms/realtime.v1)<br/>200–250 Hz Binary WS/UDP/SHM · CBF SafetyBarrier · 150 ms Deadman"]
        C3["Spatial & Media Plane<br/>io.bhms/frames.v1 (6-DOF) · ws-binary Streams · Blobs · ClockMonitor"]
        C4["Out-of-Band Emergency Stop<br/>IEC Cat-0 Cutoff (< 1 ms) · stopLockout · Explicit rearm"]
    end

    subgraph DEVICES["Physical Hardware, Embedded MCUs & Digital Twins"]
        D1["TendoBrick v1.4.0 Arm<br/>ESP32-WROOM-32 · BHMS-Compact v3<br/>MuJoCo 4.1.0 + 112 Devices"]
        D2["200 Hz Quadcopter<br/>drone-1"]
        D3["Live Vision & Cameras<br/>Qubo Cam360 · Wrist Cam"]
        D4["Lab & Embedded Fleet<br/>SimLab · SCPI · Modbus · BLE · AVR/Arduino"]
    end

    A1 & A2 & A3 & A4 --> B1
    B2 & B3 -.-> B1
    B1 --> C1 & C2 & C3 & C4
    C1 & C2 & C3 & C4 --> D1 & D2 & D3 & D4
```

### Dual-Plane Safety & Control Contract
| Plane | Path / Transport | Latency | Guarantees |
|---|---|---:|---|
| **System 2 (Mission & Discrete Ops)** | JSON-RPC 2.0 over stdio, WebSocket, Streamable HTTP, Unix/TCP | `2–50 ms` | SQLite WAL durability, `operationKey` idempotency, exclusive fenced leases, `dryRun` preflight, verified post-conditions |
| **System 1 (Continuous Servoing / VLA)** | `io.bhms/realtime.v1` over `ws-binary`, `udp-bhrt`, `unix-shm` | **`0.29 ms` RTT** (`67 µs` dispatch) | Zero-fsync hot path, pre-arm warmup, deterministic CBF barrier clamp, `1–64` VLA chunk playback, `150 ms` monotonic deadman failsafe |
| **Emergency Stop (`stop`)** | Dedicated non-blocking out-of-band handler + hardware relay | **`0.73 ms` p50** (`< 1.05 ms` p95) | Never waits behind leases/queues, cuts motor rail to `0.0 V`, engages `0.0 W` passive worm hold, latches `stopLockout` until explicit `rearm` |
| **Microcontroller Wire (`BHMS-Compact v3`)** | HDLC framed (`0x7E`, 20-byte BE header, CRC-16/FCS-16) over UART/USB/BLE | `< 4 ms` tick (`250 Hz`) | Fits on ESP32 & AVR MCUs with atomic target validation, lease fence checks, and hardware watchdog |

---

## TendoBrick v1.4.0 — The ₹9,943 Universal Robotic Arm

Full standalone documentation lives in **[universal_arm/README.md](universal_arm/README.md)** and the step-by-step hobbyist assembly guide is in **[universal_arm/docs/BUILD_GUIDE.md](universal_arm/docs/BUILD_GUIDE.md)**.

### The 6 Composable Lego-Like Primitives (`P1`–`P6`) + 5 Universal Adapters (`T1`–`T5`)

| Primitive | Role | Key Engineering Spec (v1.4.0) |
|---|---|---|
| **`P1_MUSCLE_POD`** | Base-clustered self-locking drive cartridge | `JGY-370` all-metal worm gearmotor (`₹599`), open-top ventilated PETG cradle (`61.19 °C` @ `40 °C` ambient), two-zone `Ø16/Ø32 mm` `2.5 mm`-filleted capstan drum (`SF_delam = 3.13×`) on live-verified `₹93` brass hex hub; **0.0 W passive E-stop hold** (`< 0.50 mm` sag). Stack `2×` in parallel for **3.0 kg** industrial loads! |
| **`P2_TSA_BOOSTER`** | High-force forearm grip/trigger actuator | `10 g` `N20` 600 RPM motor (`₹229`) twisting dual UHMWPE strands for **`5–50 N`** axial pushrod force through hollow wrist (`≤ 15 N` in default ISO/TS 15066 Collaborative Mode) with 4-magnet `A3144E` Hall-stall watchdog |
| **`P3_JOINT_CONDYLE`** | Low-friction rolling tendon joint | `608ZZ` main bearings + coaxial `688ZZ` rolling tendon idlers interleaved with `0.5 mm` stainless flange shims; non-crossing biarticular routing inverted via exact `4×4` Barrett-WAM decoupling matrix |
| **`P4_LINK_BONE`** | Ultra-light rigid truss bone (`520 g` moving arm) | `L1 = 205 mm` (`47×24 mm`) & `L2 = 205 mm` (`36×24 mm`) twin `Ø4 mm` pultruded CFRP Warren-truss frames (`SF = 8.24×` bare PETG) + `L3 = 90 mm` `Ø15×11 mm` `6061-T6` aluminum hollow barrel with local zero-collision `4:1` `J6` capstan (`76.4 nm` microscope fine focus!) |
| **`P5_KDOCK_COUPLER`** | Zero-motor passive automatic tool changer | True Maxwell 6-contact kinematic coupling (3× `Ø8 mm` chrome steel balls in 3× paired `Ø4×10 mm` dowel-pin V-grooves, `13.8 µm` repeatability), `135 N` N52 magnetic preload, 4-pin gold pogo bus with `74HC4053`-isolated 24-bin `R_id` (`R_ref = 22 kΩ`, `[0.168..2.386 V] ≤ 2.40 V`), **₹55 DIY blank plate** |
| **`P6_CONTROLLER_CORE`** | Embedded safety & servo controller | `ESP32-WROOM-32` (`17/18` safe outputs + `4/4` ADC1), `3× 3.3 V SN74HC595N` (`/OE` boot-safe OFF), `4× TB6612FNG-MOD`, `3×` high-side `INA219` (`0x40/0x41/0x44`), distal `J3` `PCA9548A + 74HC4053`, `100 nF` `GPIO36` EMI filter (`0.41 mV` ripple), IEC Cat-0 mushroom E-stop relay + `150 ms` watchdog; perfboard or optional `₹250` 2-layer PCB (`0` DRC errors) |

<p align="center">
  <img src="universal_arm/cad/renders/primitives_exploded.png" alt="Six Composable TendoBrick Primitives P1-P6" width="49%" />
  <img src="universal_arm/cad/renders/kdock_maxwell_detail.png" alt="P5 K-DOCK Maxwell Kinematic Coupling Macro Detail" width="49%" />
</p>
<p align="center">
  <img src="universal_arm/cad/renders/adapters_lineup.png" alt="Five Universal Adapters T1-T5 plus INR 55 DIY Blank Plate" width="49%" />
  <img src="universal_arm/electronics/schematic_diagram.png" alt="TendoBrick Complete Electronics and Safety Schematic" width="49%" />
</p>

### How 5 Universal Passive Adapters Operate 112+ Real-World Devices (Plus Cascaded Tools)
- **`T1` Soft Fin-Ray Gripper & Trigger Puller (44 devices):** Handles delicate seedlings (`1.88 N`), glass doors (`2.22 N`), drawers, faucets, USB-C plugs, micropipettes, and spray bottles.
- **`T2` Compliant 3-Jaw Rotary Driver (28 devices):** Operates all 6 optical microscope axes (`76.4 nm` fine focus), oscilloscopes, bench PSUs, stove dials, trimpots, and precision screwdrivers.
- **`T3` Dual-Stage Tactile Force Stylus (18 devices):** Capacitive smartphones (`0.60 N`), keyboards (`0.6 N`), `60 mm` audio faders, multimeter PCB probing, and `22 N` circuit breakers.
- **`T4` High-Torque Wrench & Recoil-Damped Power-Tool Clamp (18 devices):** Quarter-turn ball valves (`1.6 N·m`), gate valves, jar lids, **1.5 kg nail gun firing into a target machine frame (`314.16 N` recoil)**, cordless drill driving M4 screws, soldering iron, and staple gun.
- **`T5` Zero-Pump 20 mL Syringe & Vacuum Picker (4 devices):** Syringe vial injection, vacuum specimen/slide handling, and coaxial fruit-harvest suction twist.
- **Custom DIY Adapter Plate (`₹55`):** Print [15_p5_kdock_blank_tool_plate.stl](universal_arm/cad/out/stl/15_p5_kdock_blank_tool_plate.stl), press in 3 steel balls + 1 E24 resistor (`Bins 06–24`), and auto-dock any custom mechanism in 15 minutes.

---

## Tech Stack & Repository Map

| Layer | Technologies Used | Location |
|---|---|---|
| **Protocol Spec & Schema** | JSON-RPC 2.0, JSON Schema 2020-12, UCUM units, `device.md/1.0`, `bhms-skill/1.0` | [`spec/bhms/`](spec/bhms/README.md) (Ch. 01–17) |
| **Python SDK, CLI, Gateway & Bridges** | Python 3.11+, `asyncio`, SQLite WAL, `websockets`, MCP 2.0, Anthropic/OpenAI/LangChain/Ollama bridges, `bhms hil` | [`sdk/python/`](sdk/python/pyproject.toml) |
| **TypeScript / Node SDK** | TypeScript 5, Node 20+, Vitest, WebSocket/HTTP/stdio transports | [`sdk/typescript/`](sdk/typescript/README.md) |
| **C / C++ & Arduino MCU SDK** | Portable C99 (`BHMS-Compact v3` HDLC + CRC-16/FCS-16), lock-free C11 RT ring (`bhms_rt_daemon`), AVR/ESP32 HAL | [`sdk/c/`](sdk/c/README.md) |
| **Agent Manuals & Skills Catalog** | Standardized `device.md` + `SKILL.md` for all **33** devices (validated by CI) | [`devices/`](devices/README.md) |
| **TendoBrick v1.4.0 Universal Arm** | Lean 4 `v4.37.0`, MuJoCo `4.1.0` (RK4 + EGL), Blender `4.0.2`, Build123d/OCP, CalculiX `2.21` + Gmsh `4.12.1`, Ngspice `42`, KiCad `7/8`, C99 firmware, MuJoCo Studio | [`universal_arm/`](universal_arm/README.md) |
| **Reference Devices & Workcells** | 200 Hz `drone-1`, `qubo_guardian` (Grounding DINO + SAM 2.1 + live HIL), `SimLab` (96-device lab), `autonomous_fab`, `hifi_lab`, `v04_universal_e2e` | [`examples/bhms/`](examples/bhms/) · [`simlab/`](simlab/README.md) |
| **Documentation & Validation Evidence** | Developer guides, API references, commissioning guides, simulation audit dossiers | [`docs/bhms/`](docs/bhms/index.md) · [`docs/validation/`](docs/validation/2026-12-12-bhms/README.md) |
| **Earlier Hardware Research** | Open STS3215 BHMS Arm, TriAct microscope retrofit, earlier HMS research runtime | [`hardware/actuator/`](hardware/actuator/README.md) · [`triAct/`](triAct/README.md) |

---

## Installation

### 1. Clone the Repository
```bash
git clone https://github.com/BudEcosystem/Hardware-Agent-Protocol.git
cd Hardware-Agent-Protocol
```

### 2. Install the Bud BHMS Python SDK, CLI & Agent Bridges (Recommended)
Requires **Python 3.11+**:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e "sdk/python[mcp,openai,dev]"
bhms --help
```
*(Optional extras: add `anthropic`, `langchain`, or `ble` depending on which agent SDK or transport you use.)*

### 3. Install the TypeScript SDK (Optional)
Requires **Node.js 20+**:
```bash
cd sdk/typescript
npm ci
npm test
cd ../..
```

### 4. Build & Test the C / C++ SDK (Optional)
Requires **GCC/Clang** and **CMake 3.16+**:
```bash
cmake -S sdk/c -B sdk/c/build -DBHMS_SANITIZERS=ON
cmake --build sdk/c/build
ctest --test-dir sdk/c/build --output-on-failure
```

### 5. Set Up the TendoBrick v1.4.0 Simulation, Firmware & Formal Verification Stack (Optional)
```bash
# Isolated Python environment with MuJoCo 4.1.0, trimesh, scipy, pillow, pytest + editable BHMS
python3 -m venv universal_arm/.venv
universal_arm/.venv/bin/pip install --upgrade pip
universal_arm/.venv/bin/pip install mujoco==4.1.0 trimesh numpy scipy sympy matplotlib pillow pytest pytest-asyncio
universal_arm/.venv/bin/pip install -e sdk/python

# Compile & test the TendoBrick v1.4.0 C99 firmware under ASan + UBSan (11/11 suites)
make -C universal_arm/firmware clean test
```
Optional external tools for reproducing formal proofs, 3D CAD, FEA, SPICE, and KiCad checks:
- **Lean 4 (`v4.37.0`):** `curl https://elan.lean-lang.org/elan-init.sh -sSf | sh` → `lean universal_arm/proofs/UniversalArmTheorems.lean`
- **Linux CAD/CAE/ECAD solvers (Ubuntu/Debian):** `sudo apt-get install blender calculix-ccx gmsh ngspice kicad`

---

## Hands-On Tutorials

### Tutorial 1 — 2-Minute Quickstart (CLI & Python)

Start the live **TendoBrick v1.4.0** BHMS v0.4 server (backed by real MuJoCo 4.1.0 physics) in Terminal 1:
```bash
universal_arm/.venv/bin/python universal_arm/bhms_arm_server.py --ws ws://127.0.0.1:8765 --token dev-token
```

Inspect, validate, and operate it from Terminal 2 using the `bhms` CLI:
```bash
export BHMS_TOKEN=dev-token

# 1. List devices and inspect the full machine-readable description (actions, units, bounds, stop behavior)
bhms ls --url ws://127.0.0.1:8765
bhms describe --url ws://127.0.0.1:8765 tendobrick-arm

# 2. Read fresh measured telemetry (with provenance, UCUM unit, quality & age)
bhms read --url ws://127.0.0.1:8765 tendobrick-arm active_adapter
bhms read --url ws://127.0.0.1:8765 tendobrick-arm vm_motor_v --fresh

# 3. Run full automated IQ/OQ/PQ hardware-in-the-loop commissioning
bhms hil ws://127.0.0.1:8765 --device tendobrick-arm
```

Or drive it programmatically in Python with exclusive leases, live manuals, idempotency, and verified completion:
```python
import asyncio
from bhms.client import Client

async def main():
    async with await Client.connect("ws://127.0.0.1:8765", token="dev-token") as client:
        # Read the live Agent Operator Manual (with machine-synthesized enforced_constraints)
        manual = await client.manuals_read(device_id="tendobrick-arm", sections=["enforced_constraints"])

        # Acquire exclusive authority over the arm and K-DOCK tool changer
        lease = (await client.leases_acquire(
            ["tendobrick-arm", "tendobrick-arm/arm", "tendobrick-arm/kdock"],
            ttl_ms=30_000,
        )).lease

        # Swap automatically to T2 Compliant Rotary Driver via the 5-bay cam rack
        await client.actions_invoke(
            "tendobrick-arm", "swap_tool", {"adapter_id": "T2"},
            lease_id=lease.lease_id, operation_key="demo-swap-t2-001", wait_ms=10_000,
        )

        # Operate the optical microscope fine-focus knob (< 0.50 um optical Z error!)
        inv = await client.actions_invoke(
            "tendobrick-arm", "operate_device", {"device_id": "sci_microscope_fine_focus"},
            lease_id=lease.lease_id, operation_key="demo-focus-001",
            require={"effect": "verified"}, wait_ms=15_000,
        )
        print("Microscope focus result:", inv.operation.state, inv.operation.effect, inv.operation.result)
        await client.leases_release(lease.lease_id)

asyncio.run(main())
```

---

### Tutorial 2 — Connect Any AI Agent (MCP, Anthropic, OpenAI, LangGraph, Claude Code/Codex)

Every BHMS server projects cleanly into **≤ 8 model-facing tools** (`bhms_find`, `bhms_describe`, `bhms_manual`, `bhms_skill`, `bhms_read`, `bhms_lease`, `bhms_invoke`, `bhms_stop`).

#### A. Claude Code, Codex, OpenCode, or Pi (via MCP 2.0 + Skills)
```bash
# Generate ready-to-paste MCP config for your agent harness
bhms agent-config claude-code ws://127.0.0.1:8765
bhms agent-config codex ws://127.0.0.1:8765

# Or launch the stdio MCP 2.0 server directly (with live manual, skill & auto-lease tools)
bhms mcp ws://127.0.0.1:8765 --manual-tool --skill-tool --auto-lease-tool

# Validate any device manual or skill in the 33-device catalog
bhms manual validate devices/tendobrick-arm/device.md
bhms skill validate devices/tendobrick-arm/SKILL.md
```
Copy or symlink `devices/*/SKILL.md` into your harness's skills directory so the model automatically knows pre-flight checklists, optimal action recipes, and recovery procedures.

#### B. Anthropic SDK, OpenAI Agents SDK, and LangChain / LangGraph
```python
from bhms.bridges.core import AgentBridge
from bhms.bridges.anthropic_tools import tools_for_anthropic
from bhms.bridges.openai_agents_sdk import bhms_openai_agents_tools
from bhms.bridges.langchain_tools import bhms_langchain_tools

# Wrap any live BHMS client in an AgentBridge (handles leases, compact rendering, manuals & stop)
bridge = AgentBridge(client, manual_tool=True, skill_tool=True, auto_lease_tool=True)

anthropic_tools    = tools_for_anthropic(bridge)       # -> pass to client.messages.create(tools=...)
openai_tools, _    = bhms_openai_agents_tools(bridge)  # -> pass to OpenAI Agents SDK Agent(tools=...)
langchain_tools, _ = bhms_langchain_tools(bridge)      # -> pass to LangGraph create_react_agent(...)
```
See [docs/bhms/guides/connecting-agents.md](docs/bhms/guides/connecting-agents.md) and [docs/bhms/guides/client-server-and-sdks.md](docs/bhms/guides/client-server-and-sdks.md) for full end-to-end recipes.

---

### Tutorial 3 — Build Your Own BHMS v0.4 Device Server

Wrap any physical or simulated instrument in ~25 lines of Python with leases, UCUM units, `device.md`, 250 Hz real-time control, and hardware emergency stop:

```python
from bhms import DeviceServer, Range
from bhms.extensions.realtime import RealtimeExtension

server = DeviceServer("my-bench", state_dir="./state")
dev = server.device("stage-1", name="Precision Z-Stage", resources=["stage-1"], stop_lockout=True)

pos_um = 0.0

@dev.property(unit="um", evidence="measured")
def z_um() -> float:
    return pos_um

@dev.action(
    effect="reversible",
    idempotency="absolute",
    requires_lease=True,
    resources=["stage-1"],
    max_duration_ms=5_000,
    completion_evidence="measured",
    verified_by=["z_um"],
    output={"z_um": "um"},
)
async def move_z(ctx, target_um: Range(-500.0, 500.0, unit="um")) -> dict:
    global pos_um
    pos_um = float(target_um)
    await ctx.verify("z_um", lambda v: abs(v - pos_um) < 0.1)
    return {"z_um": pos_um}

@dev.on_stop(evidence="measured", max_duration_ms=500)
async def emergency_stop(ctx) -> None:
    pass  # Cut actuator drive power; stop_lockout=True latches until dev.rearm()

# Optional: attach standardized Agent Operator Manual & System-1 250 Hz channel
# dev.load_device_md("devices/stage-1/device.md")
# RealtimeExtension(server).register_channel(...)
```
See [examples/bhms/drone/drone_server.py](examples/bhms/drone/drone_server.py) and [universal_arm/bhms_arm_server.py](universal_arm/bhms_arm_server.py) for complete System-2 + System-1 + `io.bhms/frames.v1` + streaming camera servers.

---

### Tutorial 4 — Run TendoBrick in MuJoCo 4.1.0 & Interactive MuJoCo Studio

```bash
PY="universal_arm/.venv/bin/python"

# 1. Formal mathematical proofs (13 Lean 4 theorems, 0 sorry)
lean universal_arm/proofs/UniversalArmTheorems.lean

# 2. Core 6-DOF primitive physics suite (workspace, payload, 3 kg parallel scaling,
#    microscope fine focus, additive nail-gun recoil, 0 W E-stop hold, zero-oracle AST audit)
$PY universal_arm/sim/verify_primitives_mujoco.py

# 3. Full 112 Real-World Devices + 12 Cascaded Tools + 5-Bay K-DOCK Swap (~68 s)
$PY universal_arm/sim/run_112_devices_mujoco.py

# 4. End-to-End Bud BHMS v0.4 test across ALL 112 real MuJoCo devices + 250 Hz RT + ISO 15066
$PY -m pytest -v universal_arm/tests/test_bhms_112_devices.py

# 5. Deep Path A Stress Tests (Compiled C99 FIL, T0-T4 Gauntlet, Pixel-Only Visual Servoing, ISO 15066, Chaos)
$PY universal_arm/stress_tests/fil/run_c99_fil_fault_suite.py
$PY universal_arm/stress_tests/gauntlet_vision/run_sim2real_gauntlet.py
MUJOCO_GL=egl $PY universal_arm/stress_tests/gauntlet_vision/pixel_visual_servoing.py
$PY universal_arm/stress_tests/safety_chaos/iso15066_safety_audit.py
$PY universal_arm/stress_tests/safety_chaos/bhms_chaos_soak.py
```

<p align="center">
  <img src="universal_arm/stress_tests/gauntlet_vision/pixel_vs_montage.png" alt="True Pixel-Only Eye-in-Hand Visual Servoing across 20 Randomized Trials" width="90%" />
</p>

**Interactive 3D Workstation in MuJoCo Studio:** Launch the live hot-reloading workstation in [universal_arm/studio/](universal_arm/studio/) (`messages.py`, `sim_plugin.py`, `viewer_plugin.py`) to drag J1–J6 sliders, switch `T1`–`T5` K-DOCK adapters, step microscope focus, fire the `314.16 N` nail-gun recoil impulse, and trigger the **0.0 W IEC Cat-0 E-Stop** interactively in 3D!

---

### Tutorial 5 — Build & Commission Your Own ₹9,943 Physical Arm From Scratch

Everything needed to fabricate, wire, flash, and qualify a physical **TendoBrick v1.4.0** unit with **zero CNC machining** is included:

1. **Order Parts (`₹9,943` Total):** Follow the vendor-grouped Indian shopping carts in [universal_arm/bom/bom_inr.csv](universal_arm/bom/bom_inr.csv) (Robu.in, QuartzComponents.com, Amazon.in, local hardware/bearing shop; cross-verified by `python universal_arm/bom/verify_bom.py`).
2. **3D Print All 22 Watertight Parts (Single 1 kg PETG Spool):** Slice the `22` `trimesh`-verified STLs in [universal_arm/cad/out/stl/](universal_arm/cad/out/stl/) (`788.2 g` net / `906.4 g` gross with 15% brims/scrap; every part fits on a standard `220×220×250 mm` FDM bed).
3. **Assemble Mechanics & Pre-Stretch Tendons:** Follow [universal_arm/docs/BUILD_GUIDE.md](universal_arm/docs/BUILD_GUIDE.md) step-by-step (weighted MDF base, `6061-T6` hollow J1/J6 tubes, open-top vented `P1` pods, `2.5 mm`-filleted brass-hex capstan drums, flanged `688ZZ` coaxial idlers, twin-CFRP trusses, 24-hour Dyneema pre-stretch + guitar-tuner pluck-frequency tensioning, and Maxwell K-DOCK assembly).
4. **Wire Electronics (Perfboard or Optional `₹250` 2-Layer PCB):** Follow [universal_arm/electronics/ELECTRONICS_SPEC.md](universal_arm/electronics/ELECTRONICS_SPEC.md) and [tendobrick_v131.kicad_sch](universal_arm/electronics/tendobrick_v131.kicad_sch) — or fabricate the DRC-clean 2-layer board from [universal_arm/electronics/pcb/gerbers/](universal_arm/electronics/pcb/gerbers/). Don't skip the `100 nF` `GPIO36` filter cap (`17,473×` PWM crosstalk reduction!).
5. **Flash C99 Firmware & Run Path B Bench Qualification:** Flash [universal_arm/firmware/tendobrick_ctrl.c](universal_arm/firmware/tendobrick_ctrl.c) onto the `ESP32-WROOM-32`, then execute the turnkey **Path B Bench Qualification Protocol** ([PHYSICAL_QUALIFICATION_PROTOCOL.md](universal_arm/bench_qual/PHYSICAL_QUALIFICATION_PROTOCOL.md)):
   ```bash
   # HIL dry-run (verify tooling + negative-control QC rejection without hardware)
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_physical_hil.py --mode hil-dry-run

   # Physical Unit #1 commissioning (once hardware is plugged into /dev/ttyUSB0)
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_creep_fatigue.py --mode hardware --port /dev/ttyUSB0
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_gearbox_thermal.py --mode hardware --port /dev/ttyUSB0
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_kdock_endurance.py --mode hardware --port /dev/ttyUSB0
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_emc_analyzer.py --mode hardware --scope-ip 192.168.1.50
   universal_arm/.venv/bin/python universal_arm/bench_qual/bench_physical_hil.py --mode hardware --port /dev/ttyUSB0
   ```

---

### Tutorial 6 — Multi-Device Gateways, Bounded Programs & Embedded MCUs

- **Multi-Instrument Gateway:** Mount multiple physical, serial/MCU (`BHMS-Compact v3`), SCPI, Modbus, BLE, and WebSocket devices behind one unified authority & policy boundary:
  ```bash
  bhms gateway examples/bhms/gateway.toml
  ```
  See [docs/bhms/guides/gateway.md](docs/bhms/guides/gateway.md) and [docs/bhms/guides/arduino.md](docs/bhms/guides/arduino.md).
- **Atomic Multi-Step Bounded Programs (`programs/run`):** Chain K-DOCK tool swaps, optical microscope focusing, and cascaded workshop tools inside a single validated, time-bounded program with automatic stop propagation — see [docs/bhms/guides/programs.md](docs/bhms/guides/programs.md) and `test_04_bhms_bounded_program_microscope_and_nail_gun` in [test_bhms_112_devices.py](universal_arm/tests/test_bhms_112_devices.py).

---

## Validation, Stress Testing & Honest Production-Readiness Boundary

Every claim in this repository is backed by reproducible, automated checks:
- **Software & Protocol (`BHMS v0.4`):** `3,325` SDK tests passing (`0` failed), `2,505`-op multi-agent chaos soak with mid-flight SQLite WAL restarts (`36/36` exact idempotent replay, `0` duplicate actuations, `0` FD leaks), `bhms hil` IQ/OQ/PQ commissioning (`10/10` pass), live Qubo Cam360 HIL commissioning ([hil_live_qubo.py](examples/bhms/qubo_guardian/hil_live_qubo.py)), and 33 validated `device.md` + `SKILL.md` bundles.
- **TendoBrick `v1.4.0` Digital & Multi-Physics Verification:** `13/13` Lean 4 theorems (`0 sorry`), `112/112` real MuJoCo devices + `12` cascaded tools, `22/22` watertight STLs, CalculiX thermal/modal/Z-delam FEA, Ngspice-42 PWM crosstalk audit, KiCad 2-layer PCB (`0` DRC errors), `11/11` ASan/UBSan C99 unit tests, `10/10` live MuJoCo C99 FIL fault tests, `240`-episode `T0`–`T4` Monte Carlo gauntlet (`T0 100%`, `T1 91.7%`, `T4 95.8%`, `12/12` fault detection), `20/20` pixel-only visual servoing, ISO/TS 15066 dual collaborative/workshop safety profiles, and `5/5` Path B HIL dry-runs (`5/5` defective negative controls properly rejected).
- **Honest Physical Readiness Boundary:** Simulation, formal verification, FEA, SPICE, and HIL dry-runs are **100% verified (`v1.4.0` Production Candidate)**, while **unattended physical hardware sign-off remains `PENDING_PHYSICAL_UNIT_1`** until one physical ₹9,943 prototype completes the Path B `--mode hardware` bench traveler ([PHYSICAL_QUALIFICATION_PROTOCOL.md](universal_arm/bench_qual/PHYSICAL_QUALIFICATION_PROTOCOL.md)).

---

## Historical HMS Runtime & Reference Documentation

- **BHMS Developer Docs & Guides:** [Index](docs/bhms/index.md) · [Quickstart](docs/bhms/quickstart.md) · [Concepts](docs/bhms/concepts.md) · [Client/Server & SDKs](docs/bhms/guides/client-server-and-sdks.md) · [Connecting Agents](docs/bhms/guides/connecting-agents.md) · [Leases & Safety](docs/bhms/guides/leases-and-safety.md) · [Conformance](docs/bhms/guides/conformance.md) · [Performance](docs/bhms/performance.md)
- **Protocol Specification:** [`spec/bhms/README.md`](spec/bhms/README.md) (Chapters 01–17, `bhms.schema.json`, examples)
- **Simulation Audit & Commissioning:** [December 2026 Audit](docs/validation/2026-12-12-bhms/README.md) · [Commissioning Guide](docs/validation/2026-12-12-bhms/commissioning.md) · [Final Validation Report](docs/bhms/validation-report.md)
- **Earlier HMS Research Runtime & Hardware Studies:** [PROGRESS.md](PROGRESS.md) · [Qualification Libraries](docs/qualification-libraries.md) · [Open STS3215 BHMS Arm](hardware/actuator/README.md) · [TriAct Microscope Retrofit](triAct/README.md)
