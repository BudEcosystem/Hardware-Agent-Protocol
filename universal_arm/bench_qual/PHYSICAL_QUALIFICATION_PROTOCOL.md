# TendoBrick v1.3.1 — Unit #1 Physical Bench Qualification Traveler & Sign-Off Protocol (Path B)

> **Document ID:** `TB-V131-QUAL-TRAVELER-B`  
> **Canonical Engineering Spec:** `TENDOBRICK-V1.3.1` (`universal_arm/spec/architecture.json`)  
> **Qualification Software Suite:** `/home/bud/Desktop/bud/hms/universal_arm/bench_qual/`  
> **Current Program Status:** All 5 automated QC harnesses (`B1`–`B5`) and defective-unit negative controls are verified in `HIL_EMULATED_DRY_RUN`. **Physical Unit #1 bench sign-off remains `PENDING_PHYSICAL_UNIT_1` until executed on assembled hardware with `--mode hardware`.**

---

## 1. Unit #1 Identification & Traceability Header (Fill Out Before Testing)

| Field | Unit #1 Entry |
| :--- | :--- |
| **Unit Serial Number** | `TB-V131-UNIT-001` (or write physical label: `____________________`) |
| **Build / Commissioning Date** | `YYYY-MM-DD` (`____________________`) |
| **Lead Bench Operator** | `________________________________________` |
| **Independent Safety Reviewer** | `________________________________________` |
| **PETG-HS Spool Lot & Gross Mass** | Numakers PETG-HS Lot: `__________` \| Gross Printed: `______ g` (Spec `≤ 965 g`) |
| **Assembled Distal Moving Mass** | `______ g` (Spec `520 g ± 15 g`, J2 moving half through P5 Master Flange, no tool) |
| **Dyneema 0.50 mm Braid Lot** | `____________________` \| 24-Hr Pre-Stretch Completed: `[ ] YES  [ ] NO` |
| **Firmware Binary / Git Commit** | `libtendobrick.so` SHA-256 / ESP-IDF Build Hash: `__________________________` |
| **Serial Port / Camera / Scope** | UART: `/dev/ttyUSB0` \| Cam: `/dev/video0` \| Scope IP/TMC: `________________` |

---

## 2. Pre-Flight Bench Instrumentation & Safety Equipment Checklist

Verify EVERY item is calibrated and wired before energizing `VM_MOTOR`:

- [ ] **Power Supply & Trim Verified (`Stage 1` Smoke Test — ESP32 & Motors Unplugged):**
  - [ ] `12V 5A` SMPS trimmed to **`11.80 V ± 0.05 V`** (`+1.7 V` margin below `TB6612FNG` `13.5 V` max)
  - [ ] `LM2596` Always-On Logic Buck trimmed to **`5.00 V ± 0.05 V`**
  - [ ] Distal `J3` `AMS1117-3.3` LDO verified at **`3.30 V ± 0.05 V`**
  - [ ] Carousel `3.3 V` logic bus (`I2C0_SDA/SCL`, `3× INA219`, `3× 74HC595`, `4× TB6612` `VCC`) verified **`≤ 3.35 V`** (**KILL POWER IMMEDIATELY if `> 3.6 V`!**)
- [ ] **IEC 60204-1 Category-0 Hardware Safety Interlock:**
  - [ ] Red latching mushroom E-stop (`XB2-ES542`, NC contact) mounted front-left within instant hand reach
  - [ ] `12V 10A` safety relay (`SRD-12VDC-SL-C`) verified open (`VM_MOTOR = 0.00 V`) on power-up and after E-stop slam; twisting mushroom open does **NOT** re-energize `VM_MOTOR` until Green Reset is pressed
- [ ] **Mechanical Fixtures & Calibrated Weights:**
  - [ ] `20 L` water jar / calibrated deadweights: **`170 N` (`17.3 kg`)**, **`120 N` (`12.2 kg`)**, **`80 N` (`8.2 kg`)**
  - [ ] Calibrated **`500 g ± 2 g`** test payload strapped cleanly to K-DOCK flange (`500 mm` reach test)
  - [ ] Digital vernier calipers (`0.01 mm`), dial indicator (`0.001 mm` / `1 µm`) for Maxwell seating check, and `0.20 mm` feeler gauge (or 2× 80 GSM A4 paper sheets) for N52 magnet gap check
- [ ] **Test & Measurement Instruments:**
  - [ ] Rigol (`DS1054Z` / `MSO5074` / `DHO800`) or Siglent (`SDS1104X-E` / `SDS2000X`) oscilloscope reachable over LAN SCPI TCP port `5555` or USB-TMC `/dev/usbtmc0`, with `10×` low-inductance ground-spring probes
  - [ ] Digital multimeter (4-wire Kelvin or millivolt drop check for `12V_SW` pogo drop at `1.0 A` resistive load)
  - [ ] Non-contact IR thermometer or K-type thermocouple taped to `J2` vented PETG-HS motor pod cheek
  - [ ] Smartphone with **Phyphox** / **Spectroid** (or USB mic WAV recording) for guitar-tuner tendon pluck frequency check
  - [ ] Linux workstation running Python venv `/home/bud/Desktop/bud/hms/universal_arm/.venv/bin/python` and `/home/bud/.local/bin/bhms`

---

## 3. Master Acceptance Gate Matrix (All 5 Path B Stages)

| Stage | Qualification Test | Mandatory Acceptance Gate | Nominal Target | Dry-Run HIL Ref | Defective Neg-Ctrl Verified? | Physical Unit #1 Result | Pass / Fail |
| :-: | :--- | :--- | :--- | :--- | :-: | :--- | :-: |
| **B1** | 24-Hr Dyneema Creep (170/120/80 N) | `stabilized_creep_pct <= 1.20 %` | `~0.70 %` | `0.7388 %` | **YES** (`2.51%` REJECT) | `________ %` | `[ ] P  [ ] F` |
| **B1** | 10,000-Cycle Pick-and-Place Drift | `final_10k_tcp_drift_mm <= 0.15 mm` | `<= 0.10 mm` | `0.0929 mm` | **YES** (`0.45 mm` REJECT) | `________ mm` | `[ ] P  [ ] F` |
| **B1** | Post-10k J2 Acoustic Pluck Freq | `post_10k_j2_pluck_hz >= 1,550 Hz` | `1,635–1,694 Hz` | `1,636.1 Hz` | **YES** (`1,312 Hz` REJECT) | `________ Hz` | `[ ] P  [ ] F` |
| **B2** | 20 Cold + 20 Hot AC Power-Cut Drops | `max_sag_mm <= 0.50 mm` (40/40) | `0.15–0.35 mm` | `0.2670 mm` | **YES** (`174.8 mm` REJECT) | `________ mm` | `[ ] P  [ ] F` |
| **B2** | Worm Back-Driving Count (40 Drops) | `backdrive_events == 0` | `0 / 40` | `0 / 40` | **YES** (`40 / 40` REJECT) | `____ / 40` | `[ ] P  [ ] F` |
| **B2** | 30-Min Duty Soak PETG Pod Temp | `petg_pod_temp_c <= 65.0 °C` (`Tg=75°C`) | `~61.2 °C` (vented) | `62.14 °C` | **YES** (`72.7 °C` REJECT) | `________ °C` | `[ ] P  [ ] F` |
| **B2** | Bi-Directional Worm Backlash (J2–J5) | `backlash_deg <= 2.50°` (cold & hot) | `1.8°–2.1°` | `2.136°` | **YES** (`3.92°` REJECT) | `________ °` | `[ ] P  [ ] F` |
| **B3** | 500-Cycle K-DOCK `R_id` ADC Drift | `max_rid_drift_mv <= 8.0 mV` (`24.94 mV` gap) | `<= 4.5 mV` | `4.057 mV` | **YES** (`86.1 mV` REJECT) | `________ mV` | `[ ] P  [ ] F` |
| **B3** | `12V_SW` Gold Pogo Drop @ `1.0 A` | `max_pogo_vdrop_1a_v <= 0.15 V` | `0.04–0.06 V` | `0.0569 V` | **YES** (`0.608 V` REJECT) | `________ V` | `[ ] P  [ ] F` |
| **B3** | Maxwell 6-Contact Repeatability | `max_maxwell_um <= 25.0 µm` | `6.5–15.2 µm` | `16.545 µm` | **YES** (`41.4 µm` REJECT) | `________ µm` | `[ ] P  [ ] F` |
| **B3** | Cold-Switch Hot-Plug & Bin Errors | `hot_plug_faults == 0`, `misclass == 0` | `0 / 500` | `0 / 500` | **YES** (`243` err REJECT) | `____ / ____` | `[ ] P  [ ] F` |
| **B4** | `KDOCK_RID_ADC` PWM Glitch (20 kHz) | `kdock_rid_pp_glitch_mv <= 10.0 mV p-p` | `<= 1.0 mV` (`100 nF`) | `0.407 mV` | **YES** (`7,164 mV` REJECT) | `________ mV` | `[ ] P  [ ] F` |
| **B4** | `I2C1 SDA V_OL` Peak Under PWM | `i2c1_vol_peak_v < 0.99 V` (`0.3×3.3V`) | `~0.72 V` | `0.71695 V` | **YES** (`1.598 V` REJECT) | `________ V` | `[ ] P  [ ] F` |
| **B4** | `ESTOP_SENSE` (`GPIO34`) SNR & Floor | `estop_snr_db >= 30.0 dB`, `min > 1.443 V` | `> 60 dB` | `80.19 dB` | **YES** (`8.0 dB` REJECT) | `________ dB` | `[ ] P  [ ] F` |
| **B5** | BHMS-Compact v3 Serial Wire Test | All 7 opcodes + lockout/fence/CRC pass | `7 / 7 PASS` | `PASS` (PTY) | **YES** (broken E-stop REJECT) | `[ ] PASS` | `[ ] P  [ ] F` |
| **B5** | Live `bhms hil --physical` IQ/OQ/PQ | `overall == passed`, `failed == 0` | `10 PASS / 0 FAIL` | `10P / 0F` | **YES** | `____P / ____F` | `[ ] P  [ ] F` |

---

## 4. Step-by-Step Physical Bench Execution Procedure (`--mode hardware`)

Set shell convenience variables before starting:

```bash
export PY=/home/bud/Desktop/bud/hms/universal_arm/.venv/bin/python
export BQ=/home/bud/Desktop/bud/hms/universal_arm/bench_qual
export UNIT_SERIAL="TB-V131-UNIT-001"
export OPERATOR="$(whoami)"
```

> **Pre-Bench Software Self-Check (Optional — Zero Hardware Needed):**  
> Before plugging in Unit #1, you may verify the entire qualification toolchain and all 5 negative-control fault detectors in emulated dry-run mode by replacing `--mode hardware` with `--mode hil-dry-run`. Dry-run outputs are permanently stamped `"execution_mode": "HIL_EMULATED_DRY_RUN"` and `"physical_bench_signoff": "PENDING_PHYSICAL_UNIT_1"`.

---

### Stage B1 — 24-Hr Dyneema Creep & 10,000-Cycle Fatigue Qualification

1. **24-Hour Loaded Hang:** Cut all tendons per `BUILD_GUIDE.md §5.1`, mark two ink ticks `1,000.0 mm` apart, and hang **`170 N` (`J2` twin)**, **`120 N` (`J3`)**, and **`80 N` (`J4/J5` wrist)** deadweights for 24 hours. Log axial strain (`(L(t) - L0) / L0 * 100`) every 15–60 min into `unit1_hang_24h.csv` with header:
   ```csv
   time_hr,j2_strain_pct,j3_strain_pct,wrist_strain_pct
   ```
2. **Rig Non-Crossing Barrett-WAM Tendons & Pluck-Tune:** Route strictly non-crossing over coaxial `688ZZ` idlers, lock 6 wraps on Zone A drums, and tension via M3 wedge-turnbuckles to nominal pluck frequencies (`J2 ≈ 1,694 Hz`, `J3 ≈ 2,070 Hz`, `Wrist ≈ 1,336 Hz`).
3. **Run 10,000-Cycle Pick-and-Place & Record Post-10k Pluck WAV:** Strap `500 g` payload onto `T1`, record post-10k `J2` pluck audio (`j2_post10k.wav`, or enter measured Hz), and execute:
   ```bash
   $PY $BQ/bench_creep_fatigue.py \
     --mode hardware \
     --unit-serial "$UNIT_SERIAL" \
     --operator "$OPERATOR" \
     --port /dev/ttyUSB0 \
     --baud 921600 \
     --hang-csv /path/to/unit1_hang_24h.csv \
     --cycles 10000 \
     --pluck-wav-j2 /path/to/j2_post10k.wav \
     --pluck-hz-j3 2015.0 \
     --pluck-hz-wrist 1300.0
   ```
4. **Verify:** Exit code `0`, `out/b1_creep_fatigue_report.json` shows `"physical_bench_signoff": "SIGNED_OFF_PHYSICAL_UNIT"`, and inspect `out/b1_creep_fatigue.png`.

---

### Stage B2 — Hot (`65 °C`) / Cold (`25 °C`) Gearbox Backlash & 40-Trial AC Power-Cut Drop Test

1. **Setup:** Attach `500 g` calibrated payload at `500 mm` full horizontal reach (`q = [0, 0, 0, 0, 0, 0]`). Tape thermocouple / aim IR thermometer at the **vented `J2` PETG-HS motor pod cheek**.
2. **Verify Always-On Logic Rail:** Confirm `AS5600` telemetry remains live over USB-UART when AC mains / Cat-0 relay opens.
3. **Execute 20 Cold (`25 °C`) + 30-Min Duty Soak + 20 Hot (`≤ 65 °C`) Drops + Backlash Sweeps:**
   ```bash
   $PY $BQ/bench_gearbox_thermal.py \
     --mode hardware \
     --unit-serial "$UNIT_SERIAL" \
     --operator "$OPERATOR" \
     --port /dev/ttyUSB0 \
     --baud 921600 \
     --cold-trials 20 \
     --hot-trials 20 \
     --cold-temp-c 25.0 \
     --hot-temp-c <MEASURED_SOAK_TEMP_C> \
     --soak-minutes 30.0
   ```
   *(Optional: pass `--ac-relay-off-cmd "..."` and `--ac-relay-on-cmd "..."` if using a controllable AC smart plug/relay to cut AC mains directly rather than software E-stop!)*
4. **Verify:** Exit code `0`, `0 / 40` back-drive events, `max_sag_mm <= 0.50 mm`, `petg_pod_temp_c <= 65.0 °C`, `backlash_deg <= 2.5°`.

---

### Stage B3 — 500-Cycle K-DOCK Auto-Swap Endurance, `R_id` Drift & Pogo Resistance

1. **Setup:** Populate all 5 bays (`T1` Bin 01 `1.2 kΩ` through `T5` Bin 05 `4.3 kΩ`) in the `R_rack = 260 mm` dual-rail `6°` cam rack. Mount dial indicator (`1 µm`) on reference datum for repeatability spot-check and connect Kelvin DMM (`1.0 A` load across `12V_SW` + `GND` during active check).
2. **Execute 500 Automated Cycles (`100` Cycles/Adapter):**
   ```bash
   $PY $BQ/bench_kdock_endurance.py \
     --mode hardware \
     --unit-serial "$UNIT_SERIAL" \
     --operator "$OPERATOR" \
     --port /dev/ttyUSB0 \
     --baud 921600 \
     --cycles-per-adapter 100 \
     --dmm-host <OPTIONAL_DMM_SCPI_IP> \
     --measured-pogo-vdrop-v <MEASURED_1A_VDROP_V> \
     --measured-rid-drift-mv <MEASURED_RID_DRIFT_MV> \
     --measured-maxwell-um <MEASURED_DIAL_REPEATABILITY_UM>
   ```
3. **Verify:** Exit code `0`, `0` bin misclassifications, `0` cold-switch hot-plug faults, `R_id` drift `<= 8.0 mV`, pogo drop `<= 0.15 V @ 1 A`, Maxwell repeatability `<= 25 µm`.

---

### Stage B4 — Rigol/Siglent SCPI Oscilloscope EMC/EMI Glitch Audit

1. **Probe Hookup (Use Short Ground-Spring Leads — NO Long Alligator Clips!):**
   - **`CHAN1`:** `KDOCK_RID_ADC` (`ESP32 GPIO36 VP`, right across the `100 nF` filter cap, `T1` docked, `20 kHz` PWM active on `P2_TSA` + `J6` at `1.0 A`!).
   - **`CHAN2`:** Distal `I2C1_SDA` (`ESP32 GPIO4` / `J3 PCA9548A`, triggered on `I2C` logic-LOW slave hold during `20 kHz` PWM edges).
   - **`CHAN3`:** `ESTOP_SENSE` (`ESP32 GPIO34`, nominal `2.128 V` @ `11.8 V`, verify `100 nF` bypass cap installed).
2. **Capture Live Over LAN SCPI (or USB-TMC `/dev/usbtmc0` / Exported CSV):**
   ```bash
   # Option A — LAN SCPI (Rigol / Siglent port 5555):
   $PY $BQ/bench_emc_analyzer.py \
     --mode hardware \
     --unit-serial "$UNIT_SERIAL" \
     --operator "$OPERATOR" \
     --scope-host <SCOPE_LAN_IP> \
     --scope-port 5555 \
     --chan-rid CHAN1 --chan-i2c CHAN2 --chan-estop CHAN3

   # Option B — Linux USB-TMC:
   $PY $BQ/bench_emc_analyzer.py --mode hardware --scope-usbtmc /dev/usbtmc0

   # Option C — Scope CSV Export (`time_s,rid_v,i2c_sda_v,estop_sense_v`):
   $PY $BQ/bench_emc_analyzer.py --mode hardware --csv-file /path/to/scope_capture.csv
   ```
3. **Verify:** Exit code `0`, `KDOCK_RID_ADC <= 10.0 mV p-p`, `I2C1 V_OL < 0.99 V`, `ESTOP_SENSE SNR >= 30.0 dB` with zero dips below `1.443 V`.

---

### Stage B5 — Turnkey Serial BHMS-Compact v3 + Live `bhms hil --physical` & Master SHA-256 Dossier

1. **Start the Production BHMS Arm Gateway** (with your bench bearer token in `BHMS_TOKEN`) and confirm USB wrist camera `/dev/video0` + ESP32 `/dev/ttyUSB0` are enumerated.
2. **Execute End-to-End Physical Commissioning & Dossier Generation:**
   ```bash
   export BHMS_TOKEN="<YOUR_BENCH_ADMIN_TOKEN>"
   $PY $BQ/bench_physical_hil.py \
     --mode hardware \
     --unit-serial "$UNIT_SERIAL" \
     --operator "$OPERATOR" \
     --port /dev/ttyUSB0 \
     --baud 921600 \
     --bhms-url ws://127.0.0.1:8765 \
     --stream-soak 5.0 \
     --stop-trials 5
   ```
3. **Verify Tamper-Evident Dossier (`out/unit1_qualification_dossier.json`):**
   - Confirm `"execution_mode": "PHYSICAL_HARDWARE_UNIT"`
   - Confirm `"physical_bench_signoff": "SIGNED_OFF_PHYSICAL_UNIT"`
   - Confirm `"all_dry_run_and_negative_controls_passed": true`
   - Record the top-level `"dossier_sha256"` in Section 6 below!

---

## 5. Unit #1 Calibration & Trim Record Sheet

### 5.1 Power Rails & Safety Divider

| Node | Probe Point | Spec Window | Measured Unit #1 | Pass |
| :--- | :--- | :---: | :---: | :-: |
| `VM_SMPS` | SMPS `+V` Terminal | `11.80 ± 0.05 V` | `________ V` | `[ ]` |
| `V_LOGIC` | `LM2596` Out | `5.00 ± 0.05 V` | `________ V` | `[ ]` |
| `3V3_BASE` | `ESP32 3V3` Pin | `3.30 ± 0.05 V` | `________ V` | `[ ]` |
| `3V3_J3` | Distal `AMS1117-3.3` Out | `3.30 ± 0.05 V` | `________ V` | `[ ]` |
| `ESTOP_SENSE` | `GPIO34` (Relay Closed / Open) | `2.13 V` / `0.00 V` | `____ V / ____ V` | `[ ]` |

### 5.2 `6× AS5600` Absolute Magnetic Encoders (`MD=1, ML=0, MH=0, AGC ∈ [60, 180]`)

| Axis | Bus & Mux Channel | Raw Zero Count (`0..4095`) | Status (`0x0B`) | `AGC` (`0x1A`) | `+30°` Direction OK |
| :-: | :--- | :---: | :---: | :---: | :-: |
| `J1` | `I2C0 (0x36)` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |
| `J2` | `I2C1 PCA9548A ch0` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |
| `J3` | `I2C1 PCA9548A ch1` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |
| `J4A` | `I2C1 PCA9548A ch2` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |
| `J4B` | `I2C1 PCA9548A ch3` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |
| `J6` | `I2C1 PCA9548A ch4` | `________` | `MD=__ ML=__ MH=__` | `______` | `[ ]` |

### 5.3 K-DOCK `T1`–`T5` Passive `R_id` Calibration (`R_ref = 22.0 kΩ`, `74HC4053` LOW)

| Adapter | E24 Bin & Resistor | Spec Window `[V_min, V_max]` | Nominal Typ (`120 Ω`) | Measured `GPIO36` (V) | Classified Bin |
| :-: | :--- | :---: | :---: | :---: | :-: |
| `T1` | Bin `01` (`1.2 kΩ 1%`) | `[0.168, 0.214] V` | `0.187 V` | `________ V` | `____` |
| `T2` | Bin `02` (`1.8 kΩ 1%`) | `[0.245, 0.293] V` | `0.265 V` | `________ V` | `____` |
| `T3` | Bin `03` (`2.4 kΩ 1%`) | `[0.319, 0.367] V` | `0.339 V` | `________ V` | `____` |
| `T4` | Bin `04` (`3.3 kΩ 1%`) | `[0.423, 0.472] V` | `0.444 V` | `________ V` | `____` |
| `T5` | Bin `05` (`4.3 kΩ 1%`) | `[0.531, 0.580] V` | `0.552 V` | `________ V` | `____` |

### 5.4 Tendon Pluck Frequencies & Barrett-WAM Sign Check

- [ ] **Non-Crossing Barrett-WAM Sign Check:** Lock `J3/J4A/J4B`, jog `J2` `+30.0°` → `J3 AS5600` reads **`-5.16° ± 0.4°`** (Measured: `________ °`). *(If positive, tendons are crossed — STOP and re-route!)*
- [ ] **Pre-10k Pluck Hz:** `J2`: `______ Hz` (`1,694 ± 80`) | `J3`: `______ Hz` (`2,070 ± 90`) | `J4A/B`: `______ / ______ Hz` (`1,336 ± 70`)
- [ ] **Post-10k Pluck Hz:** `J2`: `______ Hz` (`≥ 1,550`) | `J3`: `______ Hz` (`≥ 1,850`) | `J4A/B`: `______ / ______ Hz` (`≥ 1,200`)
- [ ] **5-Bay Cam Rack Coordinates Recorded (`R_rack = 260 mm`):** Bay 1–5 saved in NVS (`[ ] YES`)

---

## 6. Mandatory Physical Unit #1 Safety & Release Sign-Off Block

> **Anti-Fabrication Rule:** This traveler is **NOT** valid for shipping or autonomous laboratory deployment unless `unit1_qualification_dossier.json` carries `"execution_mode": "PHYSICAL_HARDWARE_UNIT"` and `"physical_bench_signoff": "SIGNED_OFF_PHYSICAL_UNIT"`, AND both mandatory human safety checks (`BHMS-SEC-042` & `BHMS-SEC-050`) are physically witnessed and countersigned below.

- [ ] **BHMS-SEC-042 (Physical Hardware Safety Interlock):** I personally witnessed Unit #1 drop `VM_MOTOR` to `0.00 V` via the physical red mushroom E-stop under a `500 g` full-reach (`500 mm`) load with `<= 0.50 mm` gravity-seated sag, zero back-driving, and confirmed twisting the mushroom open does NOT re-energize the motors without pressing Green Reset.
- [ ] **BHMS-SEC-050 (Physical Identity & Ownership):** I personally verified Unit #1's physical serial tag, `11.80 V` SMPS trim, `3.3 V` logic rail safety, cable routing separation (PWM opposite chord from `I2C1`), and BHMS server transport ownership.
- [ ] **Tamper-Evident Dossier Archive Verified:**
  - `unit1_qualification_dossier.json` SHA-256: `sha256:________________________________________________________________`
  - Archived `out/` folder (`b1..b5` JSONs, `b1_creep_fatigue.png`, `b5_bhms_hil_cert.md`, `unit1_qualification_dossier.json`) retained with unit build record.

| Role | Printed Name | Signature | Date (UTC) |
| :--- | :--- | :--- | :--- |
| **Manufacturing / Bench QC Engineer** | `___________________________` | `___________________________` | `____________` |
| **Independent Safety / QA Sign-Off** | `___________________________` | `___________________________` | `____________` |
