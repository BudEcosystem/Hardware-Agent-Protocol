# TendoBrick v1.4.0 — Electronics, Pinout, Bus, EMC & Safety Engineering Specification

> **Canonical Reference:** `universal_arm/spec/architecture.json` (TENDOBRICK-V1.4.0, Stress-Hardened Production Candidate — ₹0 BOM Delta = `₹9,943`)  
> **Formal Proof Parity:** `universal_arm/proofs/UniversalArmTheorems.lean` (Theorems 5, 6, 8, 11, 12, **13**)  
> **Schematic & Optional PCB Files:** [`tendobrick_v131.kicad_sch`](tendobrick_v131.kicad_sch) (KiCad 7/8 S-expression), [`pcb/tendobrick_v131.kicad_pcb`](pcb/tendobrick_v131.kicad_pcb) (**optional `₹250` `50×70 mm` 2-layer PCB: 63 nets, 114/114 routed, `0` DRC errors, `17.6 mm ≤ 22.0 mm` stack height**), [`schematic_diagram.svg`](schematic_diagram.svg), [`schematic_diagram.png`](schematic_diagram.png)

---

## 1. Architecture Overview & Mechanical Packaging

The **`P6_CONTROLLER_CORE`** mounts vertically on the rear saddle of the rotating `Ø190.0 mm` (`R = 95.0 mm`) J1 base carousel strictly behind the `R_j2 = 64.0 mm` shoulder pulley (`50 × 70 mm` perfboard envelope: `x = -88..-66 mm`, `y = ±25 mm`, `z = 42..112 mm`):

- **Pulley Non-Collision Margin:** Front perfboard face at `x = -66 mm` clears `R_j2 = 64 mm` by `+2.0 mm` at all shoulder angles `q2`.
- **Carousel Outer Radius Containment:** Worst-case saddle corner `r_max = sqrt(88² + 25²) = 91.48 mm < 95.0 mm` (`+3.52 mm` rim margin).
- **Strictly 3.3 V Logic Discipline:** Every carousel logic IC (`3× INA219`, `3× SN74HC595N`, `4× TB6612FNG-MOD VCC`, `J1 AS5600`) runs strictly at `+3V3_CAROUSEL`, and every distal J3 IC (`PCA9548A`, `74HC4053`, `5× AS5600`) runs strictly at `+3V3_DISTAL`. **ZERO 5 V I2C pull-ups or `V_IH` violations** exist anywhere on the non-5V-tolerant ESP32 (`3.6 V` abs max).
- **Disqualified Components Eliminated:** **ZERO `LM358`** low-side shunts (replaced by 3× high-side `CJMCU-219 INA219`), **ZERO `CD4053B`** (replaced by low-`R_ON` 3.3 V `74HC4053`), **ZERO `DRV8833`** (disqualified at 12 V), **ZERO `L298N`**.

---

## 2. ESP32-WROOM-32 (38-Pin Dev Board) Complete Pinout Table

**Budget Summary:** `17 / 18` safe output GPIOs used (`GPIO15` spare) + `4 / 4` input-only ADC1 pins used = `21` active GPIOs. **ZERO forbidden pins** (`GPIO0`, `GPIO1`, `GPIO3`, `GPIO6–11`, `GPIO12`) used.

| Phys Pin | ESP32 Pin | Category | Signal Name | Direction / Mode | Connected Circuit / Boot-Safe Hardware State |
|---:|---|---|---|---|---|
| 1 | `3V3` | Power Out | `+3V3_CAROUSEL` | Power Out (Onboard LDO) | Powers `3× INA219`, `3× 74HC595`, `4× TB6612 VCC`, `J1 AS5600` (`~30 mA` draw) |
| 2 | `EN` | Reset | `ESP_EN` | Input (Board RC) | DevKit onboard reset pull-up & button |
| 3 | `GPIO36 (VP)` | **ADC1 In** | `KDOCK_RID_ADC` | Analog Input (12-bit) | K-DOCK Pin 3 via `3.3V 74HC4053` `S=LOW` (`R_ref = 22 kΩ 1%` to 3.3 V + **mandatory v1.4.0 `100 nF` ceramic filter cap to star GND** -> `0.41 mV p-p` PWM crosstalk, `17,473×` cut!) |
| 4 | `GPIO39 (VN)` | **ADC1 In** | `KDOCK_MODE_ADC` | Analog Input (12-bit) | K-DOCK Pin 4 via `3.3V 74HC4053` `S=LOW` (`100 kΩ 1%` pull-up to 3.3 V) |
| 5 | `GPIO34` | **ADC1 In** | `ESTOP_SENSE` | Analog/Digital Input | Post-relay `VM_MOTOR` `100 kΩ / 22 kΩ` divider (`2.13 V` @ 11.8 V, `< 9.8 V` UVLO lockout, `< 8.0 V` Cat-0 E-Stop) |
| 6 | `GPIO35` | **ADC1 In** | `TSA_HALL` | Digital/ADC Input | Forearm `A3144E` open-collector Hall (`5 V` supply, `10 kΩ` pull-up strictly to `3.3 V`, **v1.4.0 4-magnet spool ring** -> direct `TB_FAULT_TSA_STALL = 10` watchdog @ `260 ms`) |
| 7 | `GPIO32` | Safe Out | `SR_RCLK` | Output (Shift Latch) | `3× SN74HC595N` Pin 12 (`RCLK`) storage latch clock |
| 8 | `GPIO33` | Safe Out | `SR_nOE` | Output (Active-LOW) | `3× SN74HC595N` Pin 13 (`/OE`) + **hardware `10 kΩ` pull-up to 3.3 V -> Boot Hi-Z!** |
| 9 | `GPIO25` | Safe Out | `PWM_AUX` | LEDC PWM Ch 7 | `TB6612 #4 PWMB` (Aux / optional 7th-DOF humeral roll) |
| 10 | `GPIO26` | Safe Out | `SR_SER` | Output (Serial Data) | `SN74HC595N #1` Pin 14 (`SER` -> daisy-chain `#1 -> #2 -> #3`) |
| 11 | `GPIO27` | Safe Out | `SR_SRCLK` | Output (Shift Clock) | `3× SN74HC595N` Pin 11 (`SRCLK`) |
| 12 | `GPIO14` | Safe Out | `PWM_J3` | LEDC PWM Ch 1 | `TB6612 #1 PWMB` (J3 Elbow `W23`); boot glitch blocked by `TB_STBY = LOW` |
| 13 | `GPIO12` | *Forbidden* | `NC` | **UNCONNECTED** | MTDI flash voltage strapping pin — strictly unused |
| 14 | `GND` | Power | `GND` | Star Ground | Common logic & pedestal star ground |
| 15 | `GPIO13` | Safe Out | `PWM_J2` | LEDC PWM Ch 0 | `TB6612 #1 PWMA` (J2 Shoulder `W23`) |
| 16 | `GPIO9` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (SD2) |
| 17 | `GPIO10` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (SD3) |
| 18 | `GPIO11` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (CMD) |
| 19 | `VIN (5V)` | Power In | `+5V_LOGIC` | Power In (`5.0 V`) | Always-on `LM2596` buck (tapped pre-relay — telemetry live in E-Stop!) |
| 20 | `GPIO6` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (CLK) |
| 21 | `GPIO7` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (SD0) |
| 22 | `GPIO8` | *Forbidden* | `NC` | **UNCONNECTED** | Internal SPI Flash (SD1) |
| 23 | `GPIO15` | *Spare* | `GPIO15_SPARE` | Reserved Safe Out | 18th safe output — unallocated spare |
| 24 | `GPIO2` | Safe Out | `SAFETY_WDT_EN` | Output (Watchdog) | `Q1 IRLZ44N` safety relay MOSFET gate + **hardware `10 kΩ` pull-down -> Boot-Safe OFF!** |
| 25 | `GPIO0` | *Forbidden* | `NC` | **UNCONNECTED** | Boot mode strap — strictly unused |
| 26 | `GPIO4` | Safe Out | `I2C1_SDA` | HW I2C1 (100 kHz) | Distal Arm I2C1 -> J3 Junction Board `PCA9548A` (`0x70`) via `100 Ω` damping |
| 27 | `GPIO16` | Safe Out | `PWM_J4A` | LEDC PWM Ch 2 | `TB6612 #2 PWMA` (J4/J5 Differential Wrist Pod A `W40`) |
| 28 | `GPIO17` | Safe Out | `PWM_J4B` | LEDC PWM Ch 3 | `TB6612 #2 PWMB` (J4/J5 Differential Wrist Pod B `W40`) |
| 29 | `GPIO5` | Safe Out | `I2C1_SCL` | HW I2C1 (100 kHz) | Distal Arm I2C1 SCL (strapping default HIGH -> safe with `2.2 kΩ` pull-up to 3.3 V) |
| 30 | `GPIO18` | Safe Out | `PWM_TSA` | LEDC PWM Ch 4 | `TB6612 #3 PWMA` (Forearm `P2_TSA_BOOSTER` N20 600 RPM) |
| 31 | `GPIO19` | Safe Out | `PWM_J6` | LEDC PWM Ch 5 | `TB6612 #3 PWMB` (Distal Local L3 J6 N20 60 RPM) |
| 32 | `GND` | Power | `GND` | Star Ground | Common ground |
| 33 | `GPIO21` | Safe Out | `I2C0_SDA` | HW I2C0 (400 kHz) | Local Carousel I2C0 (`3× INA219` + `J1 AS5600`, strictly `3.3 V`) |
| 34 | `GPIO3` | *Forbidden* | `NC` | **UNCONNECTED** | UART0 RX (USB-UART BHMS umbilical / flash console) |
| 35 | `GPIO1` | *Forbidden* | `NC` | **UNCONNECTED** | UART0 TX (USB-UART BHMS umbilical / flash console) |
| 36 | `GPIO22` | Safe Out | `I2C0_SCL` | HW I2C0 (400 kHz) | Local Carousel I2C0 SCL (`3.33 kΩ` net pull-up to `3.3 V`) |
| 37 | `GPIO23` | Safe Out | `PWM_J1` | LEDC PWM Ch 6 | `TB6612 #4 PWMA` (Pedestal J1 Base Yaw `MTR-QC6224`) |
| 38 | `GND` | Power | `GND` | Star Ground | Common ground |

---

## 3. Daisy-Chained 3× SN74HC595N Shift Register Bit Map (24 Latched 3.3 V Outputs)

All three `SN74HC595N` ICs are powered at `VCC = +3V3_CAROUSEL` (`V_IH = 0.7 × 3.3 V = 2.31 V << 3.3 V` ESP32 logic), with `/SRCLR` (Pin 10) tied to `+3V3_CAROUSEL` and `/OE` (Pin 13) pulled HIGH via `R4 = 10 kΩ` so all 24 outputs boot strictly in Hi-Z until firmware shifts a clean `0x000000` vector and pulls `GPIO33` LOW.

- **Shift Order:** 24 bits shifted MSB-first (`SR3.Q7` first ... `SR1.Q0` last) from `GPIO26` (`SR_SER`) -> `U2 (SR1)` -> `U2.QH' (Pin 9)` -> `U3 (SR2)` -> `U3.QH' (Pin 9)` -> `U4 (SR3)`.

| Register | Bit | DIP-16 Pin | Global Bit | Signal Name | Destination & Hardware Boot-Safe Default |
|---|---|---:|---:|---|---|
| **SR1 (`U2`)** | `Q0 (QA)` | 15 | 0 | `J2_AIN1` | `TB6612 #1 AIN1` (J2 Shoulder direction A) |
| **SR1 (`U2`)** | `Q1 (QB)` | 1 | 1 | `J2_AIN2` | `TB6612 #1 AIN2` (J2 Shoulder direction B) |
| **SR1 (`U2`)** | `Q2 (QC)` | 2 | 2 | `J3_BIN1` | `TB6612 #1 BIN1` (J3 Elbow direction A) |
| **SR1 (`U2`)** | `Q3 (QD)` | 3 | 3 | `J3_BIN2` | `TB6612 #1 BIN2` (J3 Elbow direction B) |
| **SR1 (`U2`)** | `Q4 (QE)` | 4 | 4 | `J4A_AIN1` | `TB6612 #2 AIN1` (J4/J5 Diff Pod A direction A) |
| **SR1 (`U2`)** | `Q5 (QF)` | 5 | 5 | `J4A_AIN2` | `TB6612 #2 AIN2` (J4/J5 Diff Pod A direction B) |
| **SR1 (`U2`)** | `Q6 (QG)` | 6 | 6 | `J4B_BIN1` | `TB6612 #2 BIN1` (J4/J5 Diff Pod B direction A) |
| **SR1 (`U2`)** | `Q7 (QH)` | 7 | 7 | `J4B_BIN2` | `TB6612 #2 BIN2` (J4/J5 Diff Pod B direction B) |
| **SR2 (`U3`)** | `Q0 (QA)` | 15 | 8 | `TSA_AIN1` | `TB6612 #3 AIN1` (Forearm `P2_TSA` direction A) |
| **SR2 (`U3`)** | `Q1 (QB)` | 1 | 9 | `TSA_AIN2` | `TB6612 #3 AIN2` (Forearm `P2_TSA` direction B) |
| **SR2 (`U3`)** | `Q2 (QC)` | 2 | 10 | `J6_BIN1` | `TB6612 #3 BIN1` (Local L3 J6 Roll direction A) |
| **SR2 (`U3`)** | `Q3 (QD)` | 3 | 11 | `J6_BIN2` | `TB6612 #3 BIN2` (Local L3 J6 Roll direction B) |
| **SR2 (`U3`)** | `Q4 (QE)` | 4 | 12 | `J1_AIN1` | `TB6612 #4 AIN1` (Pedestal J1 Yaw direction A) |
| **SR2 (`U3`)** | `Q5 (QF)` | 5 | 13 | `J1_AIN2` | `TB6612 #4 AIN2` (Pedestal J1 Yaw direction B) |
| **SR2 (`U3`)** | `Q6 (QG)` | 6 | 14 | `AUX_BIN1` | `TB6612 #4 BIN1` (Aux 7th-DOF direction A) |
| **SR2 (`U3`)** | `Q7 (QH)` | 7 | 15 | `AUX_BIN2` | `TB6612 #4 BIN2` (Aux 7th-DOF direction B) |
| **SR3 (`U4`)** | `Q0 (QA)` | 15 | 16 | `TB_STBY` | Shared `4× TB6612 STBY` — **`R5 10 kΩ` PD -> Boot LOW (All H-bridges OFF)** |
| **SR3 (`U4`)** | `Q1 (QB)` | 1 | 17 | `KDOCK_12V_SW_EN` | `Q4 2N2222 -> Q2 IRF9540N` — **`R6 10 kΩ` PD -> Boot LOW (0 V Cold-Switched)** |
| **SR3 (`U4`)** | `Q2 (QC)` | 2 | 18 | `KDOCK_I2C_MODE_SEL` | Direct non-inverting to `3.3V 74HC4053 S1/S2` — **`R7 10 kΩ` PD -> Boot LOW (ADC1 Mode)** |
| **SR3 (`U4`)** | `Q3 (QD)` | 3 | 19 | `T3_TOUCH_EN` | `Q3 2N7000` capacitive GND switch on `KDOCK_RID_ADC` — **`R8 10 kΩ` PD -> Boot LOW** |
| **SR3 (`U4`)** | `Q4 (QE)` | 4 | 20 | `LED_R` | Red Fault / E-Stop LED via `R18 = 330 Ω` |
| **SR3 (`U4`)** | `Q5 (QF)` | 5 | 21 | `LED_G` | Green Ready / BHMS Active LED via `R19 = 330 Ω` |
| **SR3 (`U4`)** | `Q6 (QG)` | 6 | 22 | `AUX_EN` | Auxiliary digital enable (7th-DOF / user accessory) |
| **SR3 (`U4`)** | `Q7 (QH)` | 7 | 23 | `SR3_SPARE` | Reserved latched 3.3 V output |

---

## 4. Dual Hardware I2C Bus Address & Channel Map

### 4.1 `I2C0` — Local Carousel Bus (`GPIO21 SDA` / `GPIO22 SCL`, `400 kHz`, `+3V3_CAROUSEL`)
- **Trace Length:** `< 50 mm` local PCB/perfboard traces on rear saddle.
- **Pull-Ups:** Three `CJMCU-219` modules each carry onboard `10 kΩ` pull-ups tied strictly to `+3V3_CAROUSEL` (`10 kΩ / 3 = 3.33 kΩ` net to `3.3 V`, zero external resistors needed, zero 5 V contention).
- **Poll Time:** `~325 µs` total for all 4 devices -> cleanly supports the **1 kHz inner current/back-EMF loop** with **0 ADC1 pins consumed**.

| 7-Bit Addr | Address Straps | Device (Ref) | Rail / Function | Sensing Range & Resolution |
|---|---|---|---|---|
| `0x36` | Fixed | `AS5600` (`U12`) | **J1 Base Yaw** (1:1 paired-625ZZ parallel solid shaft) | 12-bit (`4,096 CPR`, `0.0879°/LSB`) |
| `0x40` | `A1=GND, A0=GND` | `INA219 #1` (`U5`) | **VM1 High-Side** (`TB6612 #1`: J2 + J3) | `0–26 V` CM, `±3.2 A` (`0.1 Ω` shunt, `0.8 mA/LSB`) |
| `0x41` | `A1=GND, A0=3V3` | `INA219 #2` (`U6`) | **VM2 High-Side** (`TB6612 #2`: J4A + J4B) | `0–26 V` CM, `±3.2 A` (`0.1 Ω` shunt, `0.8 mA/LSB`) |
| `0x44` | `A1=3V3, A0=GND` | `INA219 #3` (`U7`) | **VM3 High-Side** (`TB6612 #3`: Forearm P2 TSA + Local L3 J6) | `0–26 V` CM, `±3.2 A` (`0.8 mA` direct TSA read when J6 idle) |
| *None* | — | `F6` 1.1 A PTC | **VM4 (`TB6612 #4`: J1 + Aux)** — *explicitly no shunt* | Protected by `1.1 A` PTC + back-EMF clamp (`≤ 0.8 A` J1) |

### 4.2 `I2C1` — Distal Arm Bus (`GPIO4 SDA` / `GPIO5 SCL`, `100 kHz`, `+3V3_DISTAL`)
- **Signal Conditioning:** `R9/R10 = 2.2 kΩ` pull-ups to `+3V3_DISTAL` (local J3 `AMS1117-3.3` with `2× 22 µF` stability caps) + `R11/R12 = 100 Ω` series damping resistors. Measured twisted shielded loom capacitance `~55 pF` vs `400 pF` I2C spec (`7.3×` margin).
- **Poll Time:** All 5 distal AS5600 channels polled in `< 2.6 ms` -> cleanly supports the **250 Hz outer position PID loop**.

| PCA9548A (`0x70`) Channel | Control Mask | Distal Device (7-Bit Addr) | Mechanical Axis / Function | Electrical Integrity Notes |
|---|---|---|---|---|
| **ch0** | `0x01` | `J2 AS5600` (`U15`, `0x36`) | Shoulder Pitch (solid axle cap) | Short L1 return spur; zero J2 pivot flex |
| **ch1** | `0x02` | `J3 AS5600` (`U16`, `0x36`) | Elbow Pitch (solid axle cap) | Local on J3 condyle |
| **ch2** | `0x04` | `J4A AS5600` (`U17`, `0x36`) | Left Diff Wrist Stub (paired 625ZZ) | `q4 = (qA + qB)/2`, `q5 = (qA - qB)/2` |
| **ch3** | `0x08` | `J4B AS5600` (`U18`, `0x36`) | Right Diff Wrist Stub (paired 625ZZ) | Zero hollow-bore magnet conflict |
| **ch4** | `0x10` | `J6 AS5600` (`U19`, `0x36`) | Distal Roll (paired-625ZZ 1:1 parallel) | `48.83 nm/step` on `200 µm/rev` knob |
| **ch5** | `0x20` | **K-DOCK Active I2C** (via `74HC4053`) | Active Tools (K-SPIN `AS5048A`, K-VAC) | Enabled ONLY when `SR3 Q2 = HIGH`; `V_OL <= 0.540 V << 0.99 V` |
| **ch6** | `0x40` | *Free* | Optional 7th-DOF Humeral Roll AS5600 | Used in `7_DOF_REDUNDANT` config |
| **ch7** | `0x80` | *Spare* | User expansion / diagnostic IMU | Unpopulated |

---

## 5. K-DOCK Dual-Mode Bus & Complete 24-Bin E24 `R_id` Auto-ID Table

### 5.1 `74HC4053` Analog / I2C Isolation & Mode-Sense Thresholds
- Powered at `VCC = +3V3_DISTAL`, `VEE = GND`, `/E = GND`, driven directly non-inverting from `SR3 Q2` (`KDOCK_I2C_MODE_SEL`, `V_IH(min) = 2.31 V`).
- Worst-case 3.3 V switch resistance band: `R_ON ∈ [0, 300] Ω` (`120 Ω` typ).
- **Mode-Sense (`GPIO39 VN`, `100 kΩ 1%` pull-up to `3.3 V`, `S = LOW`):**
  - **Undocked (Open):** `V_mode ≈ 3.30 V` (`> 2.80 V` firmware threshold) -> `12V_SW = OFF`, `S = LOW`.
  - **Passive Tool (`R_id` only, Pin 4 shorted to GND):** `V_mode ∈ [0.000, 0.010] V` (`< 0.30 V` threshold) -> `12V_SW = OFF`, `S = LOW`, decode 24-bin `R_id` on `GPIO36`.
  - **Active I2C Tool (Pin 4 has `100 kΩ 1%` pull-down to GND):** `V_mode ∈ [1.650, 1.653] V` (`[1.20, 2.10] V` window) -> ramp `12V_SW` ON (`5 ms` via `IRF9540N/2N2222`), wait `10 ms` stabilization, then assert `SR3 Q2 = HIGH` to connect `PCA9548A ch5`.
- **Active I2C `V_OL` Compliance:** Worst-case full path (`R_ON = 300 Ω + 100 Ω` damping `+ 30 Ω` slave `= 430 Ω`) against `2.2 kΩ` pull-up yields `V_OL = 3.3 × 430 / 2630 = 0.540 V << 0.990 V` (`0.3 × VCC` I2C `V_IL(max)`). Even with a parallel `4.7 kΩ` tool pull-up (`1.50 kΩ` net), `V_OL = 0.735 V << 0.990 V`.

### 5.2 Complete 24-Bin E24 1% Metal-Film `R_id` Voltage Table
Parameters: `V_CC = 3.30 V`, `R_ref = 22.0 kΩ ±1%`, `R_id ±1%`, `74HC4053 R_ON ∈ [0, 300] Ω` (`120 Ω` typ), ESP32-WROOM-32 calibrated ADC1 linear ceiling = `2.45 V` (`4,095 LSB` full scale; design ceiling `<= 2.40 V`).
- Worst-case bounds:
  - `V_min = 3.30 × (0.99 · R_id + 0) / (1.01 · 22000 + 0.99 · R_id)`
  - `V_max = 3.30 × (1.01 · R_id + 300) / (0.99 · 22000 + 1.01 · R_id + 300)`
- Verified envelope: **`[0.1675 V .. 2.3860 V] <= 2.40 V < 2.45 V`**, minimum adjacent worst-case gap **`24.94 mV` (`41.7 LSB`)**, open-circuit guard above Bin 24 **`+914.0 mV`**.

| Bin | E24 `R_id` (1%) | Assigned Tool / Role | `V_min` (`R_ON=0`, −1%/+1%) | `V_nom` (`R_ON=120 Ω`) | `V_max` (`R_ON=300 Ω`, +1%/−1%) | Worst-Case Gap to Next Bin (mV / LSB @ 2.45 V) |
|---:|---:|---|---:|---:|---:|---:|
| **01** | `1.2 kΩ` | `T1_SOFT_GRIPPER_TRIGGER` | `0.1675 V` | `0.1868 V` | `0.2142 V` | `30.79 mV` (`51.5 LSB`) |
| **02** | `1.8 kΩ` | `T2_COMPLIANT_ROTARY_DRIVER` | `0.2450 V` | `0.2649 V` | `0.2925 V` | `26.32 mV` (`44.0 LSB`) |
| **03** | `2.4 kΩ` | `T3_TACTILE_STYLUS_PUSHER` | `0.3188 V` | `0.3392 V` | `0.3668 V` | `56.16 mV` (`93.9 LSB`) |
| **04** | `3.3 kΩ` | `T4_HIGH_TORQUE_WRENCH_JAW` | `0.4230 V` | `0.4440 V` | `0.4718 V` | `58.81 mV` (`98.3 LSB`) |
| **05** | `4.3 kΩ` | `T5_UNIVERSAL_BLANK_MOUNT` (Syringe Vacuum) | `0.5306 V` | `0.5521 V` | `0.5799 V` | `31.14 mV` (`52.1 LSB`) |
| **06** | `5.1 kΩ` | User Custom Passive Tool #06 | `0.6110 V` | `0.6328 V` | `0.6606 V` | `53.69 mV` (`89.7 LSB`) |
| **07** | `6.2 kΩ` | User Custom Passive Tool #07 | `0.7143 V` | `0.7364 V` | `0.7640 V` | `62.48 mV` (`104.4 LSB`) |
| **08** | `7.5 kΩ` | User Custom Passive Tool #08 | `0.8265 V` | `0.8490 V` | `0.8763 V` | `75.66 mV` (`126.5 LSB`) |
| **09** | `9.1 kΩ` | User Custom Passive Tool #09 | `0.9520 V` | `0.9746 V` | `1.0016 V` | `83.81 mV` (`140.1 LSB`) |
| **10** | `11.0 kΩ` | User Custom Passive Tool #10 | `1.0854 V` | `1.1080 V` | `1.1345 V` | `75.88 mV` (`126.8 LSB`) |
| **11** | `13.0 kΩ` | User Custom Passive Tool #11 | `1.2103 V` | `1.2328 V` | `1.2587 V` | `63.25 mV` (`105.7 LSB`) |
| **12** | `15.0 kΩ` | User Custom Passive Tool #12 | `1.3220 V` | `1.3442 V` | `1.3695 V` | `99.22 mV` (`165.8 LSB`) |
| **13** | `18.0 kΩ` | User Custom Passive Tool #13 | `1.4687 V` | `1.4904 V` | `1.5148 V` | `40.22 mV` (`67.2 LSB`) |
| **14** | `20.0 kΩ` | User Custom Passive Tool #14 | `1.5550 V` | `1.5764 V` | `1.6000 V` | `33.45 mV` (`55.9 LSB`) |
| **15** | `22.0 kΩ` | User Custom Passive Tool #15 | `1.6335 V` | `1.6545 V` | `1.6776 V` | `27.70 mV` (`46.3 LSB`) |
| **16** | `24.0 kΩ` | User Custom Passive Tool #16 | `1.7053 V` | `1.7258 V` | `1.7483 V` | `53.71 mV` (`89.8 LSB`) |
| **17** | `27.0 kΩ` | User Custom Passive Tool #17 | `1.8020 V` | `1.8220 V` | `1.8436 V` | `44.13 mV` (`73.8 LSB`) |
| **18** | `30.0 kΩ` | User Custom Passive Tool #18 | `1.8877 V` | `1.9071 V` | `1.9278 V` | `36.29 mV` (`60.7 LSB`) |
| **19** | `33.0 kΩ` | User Custom Passive Tool #19 | `1.9641 V` | `1.9829 V` | `2.0029 V` | `29.83 mV` (`49.9 LSB`) |
| **20** | `36.0 kΩ` | User Custom Passive Tool #20 | `2.0327 V` | `2.0509 V` | `2.0701 V` | `98.13 mV` (`164.0 LSB`) |
| **21** | `43.0 kΩ` | User Custom Passive Tool #21 | `2.1683 V` | `2.1851 V` | `2.2029 V` | `30.59 mV` (`51.1 LSB`) |
| **22** | `47.0 kΩ` | User Custom Passive Tool #22 | `2.2334 V` | `2.2497 V` | `2.2666 V` | **`24.94 mV` (`41.7 LSB`, min)** |
| **23** | `51.0 kΩ` | User Custom Passive Tool #23 | `2.2915 V` | `2.3071 V` | `2.3233 V` | `32.49 mV` (`54.3 LSB`) |
| **24** | `56.0 kΩ` | User Custom Passive Tool #24 | `2.3558 V` | `2.3707 V` | **`2.3860 V`** | **`+914.0 mV` (Open Guard)** |

---

## 6. Harness Wire Gauge, Conductor Count & Bore Fill Table

All dynamic harnesses use ultra-flexible high-strand silicone-insulated wire. Hollow-bore fill ratios are strictly `< 35%` for `> 100,000` flex cycles.

| Harness Segment | Mechanical Passage | Conductors | Wire Breakdown & Gauges | Occupied Area vs Bore Area | Bore Fill / Envelope |
|---|---|---:|---|---|---|
| **J1 Hollow Turret** | `75 mm` `6061-T6` Al tube (`Ø15.0 OD / Ø11.0 ID`, `2× 6002ZZ`, `±170°` spiral clock-spring) | **7** | `VM_MOTOR` (16 AWG), `GND` (16 AWG), `+5V_LOGIC` (20 AWG), `J1_M+` (20 AWG), `J1_M-` (20 AWG), `ESTOP_SENSE` (24 AWG), `WATCHDOG` (24 AWG) | `15.44 + 5.08 = 20.52 mm²` / `95.03 mm²` | **`21.6% < 35%`** |
| **J2 Shoulder Loom** | Outside J2 clevis -> L1 `47×24 mm` twin-CFRP truss chord (opposite motor pairs from I2C1) | **13** | `I2C1_SDA/SCL` (2× 26 AWG shielded twisted), `5V_LOGIC` (26 AWG), `GND` (20 AWG star), `TSA_M+/M-` (2× 20/24 AWG twisted), `J6_M+/M-` (2× 20/24 AWG twisted), `KDOCK_12V_SW` (20 AWG), `TSA_HALL` (26 AWG), `KDOCK_RID_ADC` (26 AWG), `KDOCK_MODE_ADC` (26 AWG), `KDOCK_I2C_MODE_SEL` (26 AWG) | `Ø4.8 mm` flexible silicone loom | Clears `L1` truss chord |
| **L2 Forearm Flex** | J3 Junction Board -> J4/J5 intercondylar `Ø14 mm` passage (plus 4 short leads to proximal `P2_TSA`) | **13** | `3× AS5600` I2C pairs (`ch2 J4A`, `ch3 J4B`, `ch4 J6` = 6× 26 AWG), `+3V3_DISTAL` (26 AWG), `GND` (20 AWG), `J6_M+/M-` (2× 24 AWG twisted), `KDOCK_12V_SW` (20 AWG), `KDOCK_P3/P4` (2× 26 AWG) | Inside `36×24 mm` L2 truss & `Ø14 mm` wrist core | Zero tendon rub |
| **J6 Hollow Barrel** | `75 mm` `6061-T6` Al tube (`Ø15.0 OD / Ø11.0 ID`, `2× 6802ZZ`, `±180°` roll) | **4 wires + Ø5 mm rod** | `KDOCK_12V_SW` (20 AWG), `GND` (20 AWG FMLB), `KDOCK_P3` (26 AWG), `KDOCK_P4` (26 AWG) [`8.33 mm²`] + central `Ø5.0 mm` TSA linear pushrod [`19.63 mm²`] | `27.96 mm²` / `95.03 mm²` | **`29.4% < 35%`** |

---

## 7. Power, Current Protection & Thermal Budget (40 °C Indian Ambient)

| Operating Regime | Power Draw (W) | Supply Margin vs 60 W SMPS (`11.8 V / 5 A`) | Notes |
|---|---:|---:|---|
| **Passive Worm Hold (`I_motor = 0 A`)** | **3.2 W** | `56.8 W` spare (`94.7%`) | All 4 gravity axes (`J2, J3, J4, J5`) worm-locked at `0.0 W`; ESP32 + 6× AS5600 + 3× INA219 live |
| **Nominal 7-Axis Motion** | **30.7 W** | `29.3 W` spare (`48.8%`) | Continuous rated currents (`W23`: `0.61 A`, `W40`: `0.53 A`, `J1`: `0.30 A`, `J6`: `0.26 A`, `TSA`: `0.35 A`) |
| **Firmware-Clamped Peak** | **48.0 W** | `12.0 W` spare (`20.0%`) | 1 kHz loop enforces `<= 1.0 A` RMS (`J2–J5`), `<= 0.8 A` (`J1` back-EMF), `<= 0.5 A` (`J6`), `5 A` fuse = `59 W` |

- **TB6612FNG Thermal Margin (`R_DS(on) ≈ 0.5 Ω`):**
  - `W23` continuous (`0.61 A`): `P_ch = 0.61² × 0.5 = 0.186 W/ch` -> `<= 0.37 W` per dual SSOP24 package.
  - `W40` continuous (`0.53 A`): `P_ch = 0.53² × 0.5 = 0.140 W/ch` -> `<= 0.28 W` per dual SSOP24 package.
  - Local `J6 N20` (`0.26 A`): `P_ch = 0.034 W/ch`.
  - Temperature rise `< 20 °C` -> die `< 60 °C` in `40 °C` Indian ambient (`90 °C` margin below `150 °C` thermal shutdown!).
- **Multi-Layer Overcurrent Defense:**
  1. `1 kHz` firmware INA219 + back-EMF RMS clamp (`1.0 A` J2–J5, `0.8 A` J1, `0.5 A` J6).
  2. `5× 1.1 A` hold / `2.2 A` trip PTC resettable polyfuses (`F2–F6`: J2, J3, J4A, J4B, VM4 J1/Aux).
  3. `TB6612FNG` `3.2 A` peak hardware rating & internal thermal shutdown absorbs sub-ms startup spikes (`JGY-370` stall `1.5–1.8 A < 3.2 A`).
  4. `5 A` main inline blade fuse (`F1`) + `SMBJ12A` TVS (`D2`) + `2× 1000 µF 25 V` low-ESR bulk caps (`C1, C2`) + `SMBJ15A` K-DOCK TVS (`D3`).
- **3.3 V LDO Headroom:**
  - Carousel onboard `AMS1117-3.3`: `~30 mA` external load (ESP32 Wi-Fi bursts internal) -> `> 400 mA` headroom.
  - Distal J3 `AMS1117-3.3` (`U23`, `2× 22 µF`): `5× AS5600` (`~32 mA`) + `PCA9548A` (`< 1 mA`) + `74HC4053` (`< 1 mA`) `≈ 35 mA` (`P_diss = (5.0 - 3.3) × 0.035 = 60 mW`, negligible heating).

---

## 8. IEC 60204-1 Stop Category 0 E-Stop Commissioning & Verification Checklist

Perform in strict numerical order on initial power-up **with motors unplugged from `TB6612` outputs during Steps 1–4**:

1. **SMPS Trim Before Connection:** Power `PS1` isolated on bench; adjust trimpot to **`11.80 V ± 0.05 V`** (`+1.7 V` margin below `TB6612FNG` `13.5 V` max). Verify `F1 = 5 A` fuse installed.
2. **Pre-Relay Always-On Logic Check:** With Red Mushroom E-Stop (`SW1`) **DEPRESSED (OPEN)**, verify:
   - `VM_MOTOR = 0.00 V` (confirm `K1` open).
   - `U21 LM2596` output `= +5.00 V ± 0.05 V`.
   - `+3V3_CAROUSEL = +3.30 V ± 0.05 V` and distal `+3V3_DISTAL = +3.30 V ± 0.05 V`.
   - `ESTOP_SENSE` (`GPIO34`) reads `0.00 V` (`< 0.2 V`).
3. **Boot-Safe Hardware Clamp Check (MCU Held in Reset):** Hold ESP32 `EN` button LOW and probe:
   - `SR_nOE` (`GPIO33`) `= +3.30 V` (via `R4 10 kΩ` pull-up -> all `74HC595` outputs Hi-Z).
   - `TB_STBY` (`SR3 Q0`), `KDOCK_12V_SW_EN` (`SR3 Q1`), `KDOCK_I2C_MODE_SEL` (`SR3 Q2`), `T3_TOUCH_EN` (`SR3 Q3`), and `SAFETY_WDT_EN` (`GPIO2`) ALL measure **`0.00 V`** (enforced by `R1, R5–R8 10 kΩ` pull-downs).
   - `KDOCK_12V_SW` (Pin 1) `= 0.00 V`.
4. **I2C Bus & Sensor Enumeration (Still in E-Stop):** Release ESP32 `EN` and run `DISCOVER` / `READ_OBS` over BHMS-Compact v3:
   - Confirm `I2C0` responds at `0x36` (J1 AS5600), `0x40`, `0x41`, `0x44` (`3× INA219`). Verify idle SDA0/SCL0 `= 3.30 V` (NEVER `5.0 V`!).
   - Confirm `I2C1` responds at `0x70` (`PCA9548A`) and all 5 channels `ch0..ch4` return valid 12-bit AS5600 angles (`0..4095`).
   - Probe K-DOCK undocked: `GPIO39` reads `~3.30 V` (`UNDOCKED`). Insert passive `T1` (`1.2 kΩ` Bin 01): `GPIO39 < 0.02 V`, `GPIO36 ∈ [0.168, 0.214] V` -> reports `TOOL_T1_GRIPPER`, `12V_SW` remains `0.00 V`.
5. **Cat-0 Relay Interlock, Latch & Cutoff Timing Test:**
   - Twist-release `SW1` (NC closed) WITHOUT pressing `SW2` (Green Reset) -> confirm `VM_MOTOR` stays `0.00 V` (zero auto-restart!).
   - Send BHMS `REARM` (firmware asserts `GPIO2 = HIGH`), then momentarily press `SW2` -> confirm `K1` latches, `VM_MOTOR = 11.80 V`, `GPIO34 ≈ 2.13 V`.
   - Slap `SW1` Red Mushroom -> verify oscilloscope drop `VM_MOTOR < 1.0 V` within **`<= 10 ms`**, firmware latches `stopLockout = true`, `LED_R = ON`, `GPIO2 = LOW`, `SR_nOE = HIGH`, all PWM `= 0%`, AND all 6 AS5600 encoders remain live (`READ_OBS` succeeds).
6. **150 ms Deadman Watchdog Trip Test:**
   - Re-arm and start sending periodic `SET_TARGET` / heartbeat frames. Halt host transmissions abruptly.
   - Verify firmware trips deadman at **`150 ms`**: drives `GPIO2 = LOW` (`K1` opens -> `VM_MOTOR = 0 V`), sets `SR_nOE = HIGH` + `TB_STBY = LOW`, latches `stopLockout = true`, and rejects motion commands until explicit `REARM`.
7. **4-Axis Passive 0 W Worm Hold & Sag Verification (Motors Connected):**
   - Extend arm horizontally (`500 mm` reach) with `500 g` test mass and slap `SW1` E-Stop.
   - Verify `I_motor = 0.00 A` (`0.0 W`) on all three `INA219` channels, gravity-seated tip sag `<= 0.5 mm` (`< 2.0 mm` limit), and full 3-axis reversal catch `< 8.6 mm` (`< 10.0 mm` Cat-0 ceiling).

---

## 9. v1.4.0 EMC Hardening, ISO/TS 15066 Profiles, Firmware Fault Codes & Optional KiCad PCB

1. **Mandatory EMC Crosstalk Mitigation (Ngspice-42 Verified — ₹0 BOM Delta Inside Line 20 `TVS-EMI-KIT`):**
   - **GPIO36 (`KDOCK_RID_ADC`) `100 nF` Ceramic Filter Capacitor:** Solder a `100 nF` ceramic capacitor directly between `GPIO36` and carousel star `GND` (at the ESP32 header). Collapses `20 kHz` motor PWM capacitive crosstalk by **`17,473×`** from **`7,164 mV → 0.41 mV p-p`** (`< 10 mV` spec — zero K-DOCK bin mis-reads!).
   - **Twisted/Shielded `I2C1` Ground Guard:** Route `I2C1_SDA/SCL` inside a twisted/shielded ground-guarded pair on the opposite `L1` truss chord from `TSA`/`J6` PWM leads (`2.2 kΩ` pull-ups + `100 Ω` damping). Collapses `I2C1 V_OL` ground-bounce/crosstalk spike from **`1.598 V → 0.717 V < 0.990 V`** (`I2C V_IL max`).
2. **ISO/TS 15066 Dual Operating Profiles (`collaborative` Default vs `workshop` Guarded):**
   - **`TB_MODE_COLLABORATIVE` (Default at Boot):** Firmware strictly clamps TSA force `<= 15.0 N` (`~0.162 A` on `INA219 #3`) and Cartesian TCP speed `<= 0.25 m/s` (paired with `T1` `1.5 cm²` silicone Fin-Ray pads & `<= 500 g` desktop payload -> `26.25 N` padded transient hand impact = **`10.67×`** below `280 N` ISO/TS 15066 limit; `15.09 N` pinch = **`8.94×`** below `135 N` quasi-static limit).
   - **`TB_MODE_WORKSHOP` (Explicit Unlock Only):** Unlocks `<= 50.0 N` TSA force, `<= 0.65 m/s` TCP speed, and `T4`/cascaded tools ONLY via `TB_CMD_SET_SAFETY_MODE (0x14)` after verifying an **optical safety light curtain wired in series with the NC IEC Cat-0 E-Stop chain (`SW1 → Light Curtain NC → K1 coil`)**!
3. **v1.4.0 Complete Embedded Firmware Fault Table (`tendobrick_ctrl.h`):**
   - `0: NONE` • `1: BOOT_LOCKOUT` • `2: HW_ESTOP` (`VM < 8.0 V`) • `3: SW_ESTOP` • `4: DEADMAN_TIMEOUT` (`150 ms`) • `5: OVERCURRENT` • `6: SENSOR_LOSS` (`AS5600`/`INA219` I2C NACK `>= 3` ticks) • `7: ENCODER_STALL` (frozen `AS5600`) • `8: FOLLOWING_ERROR` (tendon snap / gravity collapse) • `9: UVLO` (`VM < 9.8 V` SMPS brownout) • **`10: TSA_STALL`** (A3144E 4-magnet Hall progression watchdog: `|V_tsa| >= 4.5 V` continuously for `>= 65 ticks / 260 ms` with `< 2` pulses delta — immune to shared `INA219 #3 VM3 = I_TSA + I_J6` current masking!).
   - Additional v1.4.0 control hardening: **1-Rev First-Harmonic AS5600 Eccentricity LUT** (`tb_set_as5600_eccentricity_cal`, reduces `±1.0°` magnet eccentricity `> 10×` to `< 0.08°` / `< 0.06 µm` fine focus) and **Digital `60 Hz` Derivative LPF** (`alpha_d = 0.60` @ `250 Hz`, `> 3.7×` below the `222.7 Hz` unloaded `L1` structural bending mode).
4. **Optional `₹250` `50 × 70 mm` 2-Layer KiCad PCB (`electronics/pcb/tendobrick_v131.kicad_pcb`):**
   - Drop-in replacement for the carousel `50 × 70 mm` perfboard on the rear vertical saddle (`x = -88..-66 mm`, `17.6 mm <= 22.0 mm` stacked depth): `63` nets, `114/114` routed links, **`0` DRC errors**, **`0` unconnected nets** (optional maker upgrade; canonical perfboard BOM stays `₹9,943`).
