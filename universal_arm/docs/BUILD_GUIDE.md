# TendoBrick v1.4.0 — Complete Hobbyist Build, Wiring, Calibration & Extensibility Manual

**Build a Stress-Hardened Universal 6-DOF Tendon-Driven Robotic Arm + Passive Auto-Tool-Changer + 5 Adapters + 5-Bay Rack from Scratch in India for ₹9,943 INR (≤ ₹10,000) — ZERO CNC Mill, ZERO Lathe!**

> **Canonical Specification Reference:** Every dimension, torque, voltage, bearing size, pin assignment, thermal/EMC safeguard, and price in this manual strictly matches **TendoBrick v1.4.0** (`TENDOBRICK-V1.4.0`, Stress-Hardened Production Candidate — ₹0 BOM delta over v1.3.1). See [`../spec/ARCHITECTURE.md`](../spec/ARCHITECTURE.md) and [`../spec/architecture.json`](../spec/architecture.json) as the machine-verified single source of truth.

---

## Table of Contents

1. [Overview & Zero-CNC Workshop Tooling Checklist](#1-overview--zero-cnc-workshop-tooling-checklist)
2. [Indian Procurement & Vendor Shopping List (₹9,943 Total)](#2-indian-procurement--vendor-shopping-list-9943-total)
3. [3D Printing Plan — Fits One 1 kg Numakers PETG-HS Spool (839 g Net / 965 g Gross)](#3-3d-printing-plan--fits-one-1-kg-numakers-petg-hs-spool-839-g-net--965-g-gross)
4. [Mechanical Assembly — Primitives `P1` through `P6` & Adapters `T1`–`T5`](#4-mechanical-assembly--primitives-p1-through-p6--adapters-t1t5)
5. [Dyneema Tendon Routing, Non-Crossing Barrett-WAM Geometry & Pre-Tensioning](#5-dyneema-tendon-routing-non-crossing-barrett-wam-geometry--pre-tensioning)
6. [Electronics Perfboard Assembly, Wiring & First Power-Up Smoke Test](#6-electronics-perfboard-assembly-wiring--first-power-up-smoke-test)
7. [Calibration & Commissioning](#7-calibration--commissioning)
8. [Extensibility Guide — ₹55 Custom DIY Adapter in 15 Minutes & Scaling Blueprint](#8-extensibility-guide--55-custom-diy-adapter-in-15-minutes--scaling-blueprint)
9. [Workshop Quick-Reference Troubleshooting Matrix](#9-workshop-quick-reference-troubleshooting-matrix)

---

## 1. Overview & Zero-CNC Workshop Tooling Checklist

### 1.1 Why TendoBrick v1.3.1 Works Under ₹10,000 Where Conventional Arms Fail

Most hobbyist 6-DOF robotic arms place heavy serial bus servos (like `STS3215`) or geared motors directly inside the elbow and wrist joints. That design traps you in a **compounding gravity-cost spiral**:
* A typical 6-DOF `STS3215` arm in India costs **₹21,500–₹24,000**, carries **730 g** of distal moving mass (producing **2.329 N·m** of shoulder self-weight torque alone), **fails to lift 500 g at 500 mm**, overheats while holding static loads, and crashes onto the desk (`> 200 mm` drop) the instant power is cut.

**TendoBrick v1.3.1** breaks this limit by combining **six composable hardware primitives (`P1`–`P6`)** that any maker can build with a `220 × 220 mm` 3D printer and off-the-shelf Indian retail components:

1. **Base-Clustered Muscle Pods (`P1_MUSCLE_POD`):** All four heavy gravity-bearing worm gearmotors (`J2` Shoulder, `J3` Elbow, `J4/J5` Differential Wrist) sit down on the rotating `Ø190 mm` base carousel — driving open-air braided UHMWPE (Dyneema) tendons through widened hollow twin-CFRP trusses (`P4_LINK_BONE`) over flanged coaxial `688ZZ` ball-bearing idlers (`P3_JOINT_CONDYLE`). This slashes total distal moving arm mass to an honest **520 g** (`L1 = 205 mm`, `L2 = 205 mm`, `L3 = 90 mm`, exact **500.0 mm** reach) and cuts shoulder self-weight torque to **1.499 N·m** (`1.55×` lighter than `STS3215` and `2.53×–3.03×` lighter than joint-mounted `JGY-370` arms!).
2. **All-Metal Single-Start Self-Locking Worm Pods:** All four gravity axes (`J2, J3, J4` Pitch, `J5` Yaw) use `JGY-370` all-metal single-start worm gearboxes (`d_w = 5.5 mm`, `m = 0.50 mm`, `tan λ = 0.09091 < μ_eff = 0.12770` → `SF_lock = 1.405×`). On an IEC Category-0 E-stop, the arm locks mechanically at **0.0 W** (`≤ 0.5 mm` static sag; `≤ 8.6 mm` dynamic catch even under simultaneous 3-axis full `2.0°` worm-backlash reversal!).
3. **Zero-Collision Local `L3` `J6` Roll (`P1_LOCAL_J6_MICRO`):** Instead of routing `J6` through high-friction Bowden tubing from the base, a `10 g` `N20 60 RPM` motor mounts locally inside the `52.0 mm` open bay of `L3 = 90 mm` driving a `Ø15 × 11 mm` `6061-T6` aluminum hollow barrel via a zero-collision `4:1` open-air capstan (`0.000 N·m` Bowden drag) paired with a `1:1` solid-axis `AS5600` encoder — delivering **48.83 nm/step** (`200 µm/rev` knob) / **24.41 nm/step** (`100 µm/rev` knob) optical microscope fine-focusing (`87.95 nm` worst-case closed-loop error!).
4. **Forearm Twisted-String Booster (`P2_TSA_BOOSTER`):** A single `38 g` forearm-mounted `N20 600 RPM` twisted-string actuator (`x = 260 mm` from `J2`) delivers **5–50 N** regulated linear force through a hollow-bore pushrod to power the `T1` soft gripper, `T2` zero-insertion-force 3-jaw ER drawbar collet, `T3` trigger/stylus, and `T5` zero-pump syringe vacuum picker.
5. **Passive Maxwell Kinematic Auto-Tool-Changer (`P5_KDOCK_COUPLER`):** All precision dowel pins, `3× Ø20 × 7 mm` N52 pot magnets (`135 N` net preload at `0.20 mm` air gap), and gold pogo pins live **once** on the `71 g` Master Flange (`6.5 µm` coupling repeatability, `15.2 µm` at 100 mm TCP). Every tool-side blank plate has **zero actuators, zero magnets, and zero moving parts** (`52 g`, **₹55 INR** each), identified across 24 passive E24 resistor bins through a `3.3 V` `74HC4053` cold-switched analog/I2C bus.
6. **Zero-Oracle `3.3 V` Control & Safety Core (`P6_CONTROLLER_CORE`):** One `ESP32-WROOM-32` (`17` safe outputs + `4` `ADC1` pins), `3× SN74HC595N`, `4× TB6612FNG-MOD`, `3×` high-side `INA219` I2C current monitors (ZERO `LM358`!), distal `J3` `PCA9548A + 74HC4053`, and a `12V 10A` hardware Cat-0 safety relay drive all 7 actuators over BHMS-Compact v3 (Wi-Fi TCP/WebSocket primary, USB-UART fallback).

### 1.2 Headline Performance Summary (Desktop Standard)

| Parameter | Verified TendoBrick v1.3.1 Spec |
| :--- | :--- |
| **Total Indian Retail BOM** | **₹9,943 INR** (42 line items incl. PETG & ₹220 courier; ₹57 below ₹10,000 ceiling) |
| **Reach & Link Geometry** | **500.0 mm** full reach (`L1 = 205 mm`, `L2 = 205 mm`, `L3 = 90 mm`) |
| **Honest Distal Moving Mass** | **520 g** (`J2` self-weight torque = `1.499 N·m`) |
| **Rated Continuous Payload @ 500 mm** | **500 g** (`J2 SF_cont = 1.366×` uncoupled / **`1.567×`** Barrett-WAM; `795 g` max static; `1,529 g` @ 1 A clamp) |
| **Passive E-Stop Hold Power / Sag** | **0.0 W** (`J2–J5` worm lock) / **`≤ 0.5 mm`** static (`≤ 8.6 mm` worst-case 3-axis 2° reversal) |
| **K-DOCK Repeatability / Blank Plate** | **6.5 µm** coupling plane (`15.2 µm` @ 100 mm TCP) / **₹55 INR** blank plate (`24` passive E24 bins) |
| **Microscope Fine-Focus Z-Step** | **48.83 nm/step** (`200 µm/rev`) / **24.41 nm/step** (`100 µm/rev`), `87.95 nm` closed-loop error |
| **3D Print Filament Required** | **839 g net / 965 g gross (+15%)** — fits inside **one** 1 kg Numakers PETG-HS spool! |

### 1.3 Workshop Tooling Checklist (ZERO CNC Mill or Lathe Required!)

You can build the entire arm on a study desk or college lab bench with these basic tools:

| Category | Required Tools & Shop Supplies |
| :--- | :--- |
| **3D Printing** | Any `220 × 220 mm` FDM printer (Ender-3, Neptune 3/4, Prusa MK3/4, Bambu A1, etc.) with `0.4 mm` nozzle & heated bed (`80 °C` for PETG) |
| **Hand Cutting & Finishing** | Fine-tooth junior hacksaw (`32 TPI` blade for `6061-T6` aluminum tube & CFRP rods), round & flat needle files, `220` & `400` grit sandpaper, hobby knife, dust mask (MANDATORY when cutting CFRP rods!) |
| **Fastening & Measurement** | Metric hex keys (`1.5, 2.0, 2.5, 3.0, 4.0 mm`), small Phillips/flathead screwdrivers (for SMPS & LM2596 trimpots), digital vernier calipers (`0.01 mm`), `0.20 mm` feeler gauge (or 2 stacked sheets of standard `80 GSM` A4 printer paper = `0.20 mm`), kitchen/luggage scale (`0–20 kg`) |
| **Soldering & Electronics** | `40–60 W` temperature-controlled soldering iron, `60/40` rosin-core solder, flux paste, wire strippers (`16–26 AWG`), flush side-cutters, heat-shrink tubing & lighter/heat gun, digital multimeter (DC V, Ω, continuity beep) |
| **Tendon Conditioning & Tuning** | `20 L` household water bucket or Bisleri water jar (for 24-hour deadweight pre-stretch!), permanent marker, smartphone with free **Phyphox** or **Spectroid** audio frequency analyzer app |
| **Estimated Build Time** | ~16–20 hours unattended 3D printing (5 plates) + 24-hour passive tendon pre-stretch + ~10–12 hours hands-on assembly, soldering & calibration (comfortable weekend project!) |

---

## 2. Indian Procurement & Vendor Shopping List (₹9,943 Total)

The canonical 42-line BOM is grouped below into **five clean shopping carts** so you minimize Pan-India courier charges (total shipping = **₹220 INR**). Every line number (`L01`–`L42`) maps 1:1 to `bom_inr.items` in [`architecture.json`](../spec/architecture.json).

### 2.1 Cart 1 — Robu.in (`₹3,859 INR` — FREE Shipping `> ₹499`)

| BOM # | Primitive | Component Description | SKU / Spec | Qty | Unit (₹) | Subtotal (₹) |
| :-: | :--- | :--- | :--- | :-: | --: | --: |
| `L01` | `P1-W23` | JGY-370 12V **23 RPM** (`260:1`) All-Metal Self-Locking Worm Gearmotor (`J2, J3`) | `JGY-370-12V-23RPM` | 2 | 599 | 1,198 |
| `L02` | `P1-W40` | JGY-370 12V **40 RPM** (`150:1`) All-Metal Self-Locking Worm Gearmotor (`J4, J5`) | `JGY-370-12V-40RPM` | 2 | 599 | 1,198 |
| `L04` | `P1-J6` | N20 12V **60 RPM** (`298:1`) Micro Metal Gearmotor (`10 g`, Local `L3 J6` Roll) | `N20-12V-60RPM` | 1 | 229 | 229 |
| `L05` | `P2` | N20 12V **600 RPM** Micro Metal Gearmotor (`10 g`, Forearm `5–50 N` TSA) | `N20-12V-600RPM` | 1 | 229 | 229 |
| `L27` | `P4` | PTFE `2 mm ID × 4 mm OD` Tubing (`0.5 m` Base Deck Fairleads Only) | `PTFE-2X4-0P5M` | 1 | 35 | 35 |
| `L28` | `ALL` | **Numakers PETG-HS** `1.75 mm` `1 kg` 3D Print Filament Spool (GST-incl.) | `Numakers-PETG-1KG` | 1 | 780 | 780 |
| `L29` | `P4` | Pultruded Carbon Fiber Rods `4.0 mm OD × 500 mm` (Twin `L1` & `L2` Spines) | `CFRP-ROD-4X500` | 2 | 95 | 190 |
| | | **Robu.in Cart Subtotal (7 Lines — FREE Pan-India Shipping)** | | | | **₹3,859** |

### 2.2 Cart 2 — QuartzComponents.com (`₹3,495 INR` + ₹79 Courier in `L40`)

> **Note on Split Lines (`L16`, `L19`, `L38`):** Three lines combine a primary QuartzComponents order with tiny local electrical items (the ₹48 3-pin AC mains cord in `L16`, the ₹10 green reset button + ₹15 inline 5 A fuse holder in `L19`, and local silicone wire/USB cable in `L38`). Buying those small pieces at your neighbourhood electrical shop avoids extra shipping while preserving exact 1:1 BOM line totals.

| BOM # | Primitive | Component Description | SKU / Spec | Qty | Unit (₹) | Subtotal (₹) |
| :-: | :--- | :--- | :--- | :-: | --: | --: |
| `L03` | `P1-S` | 12V 60 RPM Center-Shaft Metal Geared DC Motor (`J1` Base Pedestal) | `MTR-QC6224` | 1 | 135 | 135 |
| `L06` | `P1` | **`6 mm × 18 mm` Brass Hex Shaft Couplings** (`12 mm` AF / `13.86 mm` AC, `J2–J5`) | `QC-BRASS-HEX-6X18` | 4 | 93 | 372 |
| `L08` | `P6` | ESP32-WROOM-32 38-Pin Dev Board (Dual-Core 240 MHz, 2× HW I2C, Wi-Fi/BLE) | `ESP32-38PIN` | 1 | 378 | 378 |
| `L09` | `P6` | TB6612FNG Dual MOSFET H-Bridge Module (`4× = 8 ch`, `VCC = 3.3 V`) | `TB6612FNG-MOD` | 4 | 131 | 524 |
| `L10` | `P6` | `3× SN74HC595N` Shift Registers (`VCC = 3.3 V`) + DIP-16 Sockets + `10 kΩ` PU/PDs | `SN74HC595N-3X-KIT` | 1 | 60 | 60 |
| `L11` | `P6` | PCA9548A 8-Ch I2C Mux (`J3` Junction, `100 kHz I2C1`) + `2.2 kΩ` PUs + `100 Ω` R | `CJMCU-9548` | 1 | 65 | 65 |
| `L12` | `P3` | AS5600 12-Bit Magnetic Absolute Encoder + **Diametric Magnet** (`J1–J6`) | `AS5600-MOD` | 6 | 122 | 732 |
| `L13` | `P6` | **`3× INA219`** High-Side I2C Current/Voltage Modules (`VCC = 3.3 V`, `0x40/41/44`) | `CJMCU-219` | 3 | 86 | 258 |
| `L14` | `P2` | A3144E Open-Collector Hall Sensor TO-92 (`P2` TSA Counter + 1 Spare) | `A3144E` | 2 | 8 | 16 |
| `L15` | `P5` | K-DOCK Cold-Switch, PTC & `J3` LDO Kit: `IRF9540N` (22), `2× 2N2222` (6), `SMBJ15A` (10), `2N7000` (6), `5× 1.1 A PTC` (25), `AMS1117-3.3` + `22 kΩ`/`100 kΩ` R's (8) | `KDOCK-EFUSE-PTC-KIT` | 1 | 77 | 77 |
| `L16` | `P6` | 12V 5A (60 W) Metal Body SMPS (₹352 Quartz) + AC Mains Cord (₹48 Local) | `SMPS-12V-5A-60W` | 1 | 400 | 400 |
| `L17` | `P6` | LM2596 3A DC-DC Buck Converter Module (`11.8 V → 5.0 V` Always-On Rail) | `LM2596-MOD` | 1 | 53 | 53 |
| `L19` | `P6` | `12V 10A` Sugar-Cube Relay `SRD-12VDC-SL-C` (25) + `IRLZ44N` (20) + Green Reset (10) + `5 A` Fuse & Holder (15) | `SRD-12VDC-ESTOP-KIT` | 1 | 70 | 70 |
| `L20` | `P6` | Surge & EMI Kit: `SMBJ12A` TVS + `2× 1000 µF` 25V + `1N4007` + `2× 100 nF` + `2×` Ferrites | `TVS-EMI-KIT` | 1 | 60 | 60 |
| `L38` | `P6` | `5×7 cm` Perfboards & JST-XH/2.54 Headers (75) + `16/20/26 AWG` Silicone Flex & Shielded I2C Wire (135) + `1 m` USB Data Cable (70) | `WIRING-USB-KIT` | 1 | 280 | 280 |
| `L41` | `P5` | **`74HC4053`** Triple SPDT High-Speed CMOS Analog Switch (`VCC = 3.3 V` @ `J3`) | `74HC4053-MUX` | 1 | 15 | 15 |
| | | **QuartzComponents + Companion Electrical Subtotal (16 Lines)** | | | | **₹3,495** |

### 2.3 Cart 3 — Amazon.in (`₹299 INR` + ₹40 Courier in `L40`)

| BOM # | Primitive | Component Description | SKU / Spec | Qty | Unit (₹) | Subtotal (₹) |
| :-: | :--- | :--- | :--- | :-: | --: | --: |
| `L26` | `P1` | `100 m` 4X Braided UHMWPE Dyneema PE Fishing Line (`0.50 mm`, 80 lb / 40 kg; Firefox Super Braid) | `PE-UHMWPE-050-100M` | 1 | 299 | 299 |
| | | **Amazon.in Subtotal (1 Line)** | | | | **₹299** |

### 2.4 Cart 4 — IndiaMART / Probots / Specialist Online (`₹515 INR` + ₹101 Courier in `L40`)

| BOM # | Primitive | Component Description | SKU / Spec | Qty | Unit (₹) | Subtotal (₹) |
| :-: | :--- | :--- | :--- | :-: | --: | --: |
| `L30` | `P5` | `3× Ø20 × 7 mm` N52 Steel-Cup Pot Magnets (`~115 N` flush; `135 N` net @ `0.20 mm` gap) | `POT20X7-N52` | 3 | 100 | 300 |
| `L32` | `P5` | 4-Pin 3 A Gold Spring Pogo Header + `5×` 4-Pad Gold FR4 Target Strips + `24×` 1% E24 `R_id` Pack | `POGO-4P-RID-KIT` | 1 | 120 | 120 |
| `L35` | `T3, T5` | `T3` Conductive Capacitive Dome (25) + `P75` Gold Spring Probe (25) + `T5` `20 mL` Medical Syringe (20, local pharmacy) + `Ø30 mm` Silicone Suction Cup (25) | `T3-T5-DESKTOP-HW` | 1 | 95 | 95 |
| | | **Specialist Online + Pharmacy Subtotal (3 Lines)** | | | | **₹515** |

### 2.5 Cart 5 — Local Bearing, Hardware, Switchgear, Metal & Timber Shops (`₹1,555 INR` — ₹0 Shipping!)

> **Indian Maker Market Tip:** In any Tier-1/Tier-2 Indian city (SP Road Bengaluru, Lamington Road Mumbai, Bhagirath Palace / Chawri Bazar Delhi, Ritchie Street Chennai, Budhwar Peth Pune, Koti Hyderabad, or any local industrial estate), all 14 lines below can be picked up in a single 45-minute market trip with zero shipping!

| BOM # | Primitive | Component Description | SKU / Spec | Qty | Unit (₹) | Subtotal (₹) |
| :-: | :--- | :--- | :--- | :-: | --: | --: |
| `L07` | `P1` | `1× 6 mm` Steel Cross-Pin Hub Collar (`J1`, ₹30) + `1× 3 mm` Brass D-Hub Insert (`J6 N20`, ₹20) | `HUB-COLLAR-6MM-3MM` | 1 | 50 | 50 |
| `L18` | `P6` | 22 mm Red Latching Mushroom Emergency Stop Switch (NC Contact, IEC Cat-0) | `XB2-ES542` | 1 | 70 | 70 |
| `L21` | `P3-J1` | **`6002ZZ`** Deep Groove Bearings (`15 × 32 × 9 mm`: `2×` Hollow `J1` Turret) | `6002ZZ` | 2 | 35 | 70 |
| `L22` | `P3-J6` | **`6802ZZ`** Thin-Section Hollow Bearings (`15 × 24 × 5 mm`, `7 g`: `2×` Hollow `J6` Barrel) | `6802ZZ` | 2 | 35 | 70 |
| `L23` | `P3` | **`608ZZ`** Deep Groove Bearings (`8 × 22 × 7 mm`: `2× J2`, `2× J3` Condyles) | `608ZZ` | 4 | 15 | 60 |
| `L24` | `P3-IDL` | **`688ZZ`** Coaxial Rolling Idlers (`8 × 16 × 5 mm`: `6×` on `J2`, `4×` on `J3`) | `688ZZ` | 10 | 15 | 150 |
| `L25` | `P1–P3` | **`625ZZ`** Mini Bearings (`5 × 16 × 5 mm`: `4×` Pillows, `2×` TSA, `4×` Paired `J4/J5`, `1×` Cam, `4×` Paired `J1/J6` Encoders) | `625ZZ` | 15 | 15 | 225 |
| `L31` | `P5` | `6× Ø4 × 10 mm` AISI 52100 Dowel Pins + `15× Ø8 mm` G25 Chrome Steel Balls + `15× Ø22 × 2.5 mm` CRCA Mild-Steel Keeper Discs (Master + 5 Tools) | `KDOCK-52100-KIT` | 1 | 160 | 160 |
| `L33` | `T1, T4` | `T1` Ribbed Silicone Strips (40) + `T4` `20 mm` Velcro Cinch Strap (30) + `3×` Shore-35A Silicone RCC Grommets (60) | `T1-T4-DESKTOP-HW` | 1 | 130 | 130 |
| `L34` | `T2` | `T2` `60 mm` `1/4"` (6.35 mm) Steel Magnetic Hex Bit Extension (45) + `1.5 mm` Shore-60A EPDM Sheet (45) | `T2-HEX-LINER-HW` | 1 | 90 | 90 |
| `L36` | `ALL` | M3/M4/M5 SS Screws & Locknuts, `15×` M4 SS Backing/Fender Washers, DIN 127 M3 Spring Washers, `2× Ø8 mm` Hollow Steel Axles, `Ø5 mm` Pins, Return Springs (245) + **`150 mm` of `Ø15.0 mm OD × Ø11.0 mm ID` `6061-T6` Aluminum Seamless Tube** (`75 mm J1 + 75 mm J6`, ₹55) | `FASTENERS-SHAFTS-AL15X11-KIT` | 1 | 300 | 300 |
| `L37` | `ALL` | `15 g` Araldite 2-Part Epoxy (45) + `20 g` Lithium Worm Grease Tube (35) | `EPOXY-GREASE-KIT` | 1 | 80 | 80 |
| `L39` | `P6` | Weighted Base: `220 × 220 × 18 mm` Local MDF/Plywood Offcut (65) + `2 kg` Stone/Sand Ballast Pouch (20) | `WEIGHTED-MDF-BASE` | 1 | 85 | 85 |
| `L42` | `P3-IDL` | **`12× M8 × Ø19.0 × 0.5 mm`** Stamped Stainless Steel Cable-Flange Shim Washers (`7× J2`, `5× J3`) | `SHIM-SS-M8X19X0P5` | 1 | 15 | 15 |
| | | **Local Shops Subtotal (14 Lines — ₹0 Shipping)** | | | | **₹1,555** |

### 2.6 Consolidated Shipping & Grand Total Verification

| Cart / Line | Lines | Subtotal (₹) |
| :--- | :-: | --: |
| Cart 1: Robu.in (FREE Shipping `> ₹499`) | 7 | 3,859 |
| Cart 2: QuartzComponents.com (+ companion local splits) | 16 | 3,495 |
| Cart 3: Amazon.in (Dyneema 100 m) | 1 | 299 |
| Cart 4: IndiaMART / Probots / Pharmacy | 3 | 515 |
| Cart 5: Local Bearing / Hardware / Metal / Timber Shops | 14 | 1,555 |
| `L40`: Consolidated Pan-India Courier (Robu ₹0 + Quartz ₹79 + Amazon ₹40 + IndiaMART/Probots ₹101) | 1 | 220 |
| **GRAND TOTAL (ALL 42 CANONICAL BOM LINES)** | **42** | **₹9,943 INR** |
| **Hard Ceiling (`₹10,000`) Buffer** | — | **₹57 INR under ceiling** |

> **STOP — CRITICAL PART-SUBSTITUTION WARNINGS (DO NOT COMPROMISE THESE 5 ITEMS!):**
> 1. **NEVER use `DRV8833` motor drivers** — TI's max operating voltage is `10.8 V` (abs max `11.8 V`); they will instantly fail on an `11.8 V` bus! Use genuine **`TB6612FNG-MOD`** (`13.5 V` operating max). Never use `L298N` (loses `2–3 V` and overheats).
> 2. **NEVER substitute `CD4053B` for `74HC4053`** — `CD4053B` has `470–1,050 Ω` on-resistance at low voltage, which breaks `I2C1` logic-low (`V_OL = 1.07 V > 0.99 V`) and collapses 7 adjacent K-DOCK resistor bins! Buy **`74HC4053`** (₹15).
> 3. **NEVER use `LM358` + low-side shunts** — TB6612FNG internally ties `PGND` and `GND`, shorting low-side shunts. Use the **`3× INA219` (`CJMCU-219`)** high-side I2C sensors powered at **`3.3 V`**.
> 4. **Verify `AS5600` magnets are DIAMETRICALLY magnetized** (N/S split across the flat face, NOT top-to-bottom axial!). Test with a second magnet: a diametric magnet flips sideways when held near another magnet.
> 5. **Verify `JGY-370` RPM stickers on arrival** — Mark `23 RPM` (`J2, J3`) and `40 RPM` (`J4A, J4B`) in bold permanent marker immediately so you cannot swap them during assembly.

---

## 3. 3D Printing Plan — Fits One 1 kg Numakers PETG-HS Spool (839 g Net / 965 g Gross)

Every structural plastic part of the arm, carousel, 5 adapters, and 5-bay cam rack fits cleanly inside **one single `1,000 g` spool of Numakers PETG-HS** (`839 g` net + `15%` brims/supports/scrap = **`965 g ≤ 1,000 g`**, leaving `35 g` margin). Because your spool margin is `35 g`, run the **5-minute Tolerance Calibration Check** first so you never waste filament on reprints!

### 3.1 Universal Slicer Settings (PrusaSlicer / OrcaSlicer / Cura)

| Slicer Parameter | Recommended Setting | Engineering Reason |
| :--- | :--- | :--- |
| **Filament** | Numakers PETG-HS `1.75 mm` (dried at `60 °C` for 4 h if humid Indian monsoon!) | `50 MPa` tensile yield, ductile impact toughness, zero PLA creep at `40 °C` Indian ambient |
| **Nozzle / Layer Height** | `0.40 mm` nozzle / **`0.20 mm` layer height** (`0.16 mm` optional on Zone A capstan V-grooves & `T2` collet) | Optimal balance of Z-layer fusion and helical groove precision |
| **Wall Loops (Perimeters)** | **`4` perimeters (`1.60 mm`)** on ALL structural flanges, clevises, condyles, and K-DOCK bodies; **`22+` perimeters (100% solid)** on Zone B `Ø32 × 10 mm` hex flange! | Guarantees `9.07 mm` solid radial PETG wall around the `12 mm` AF brass hex (`SF = 7.35×` unif / `4.90×` peak @ `2.45 N·m` stall; `9.60×` @ 1 A!) |
| **Top / Bottom Shells** | `5` top layers / `5` bottom layers (`1.00 mm`) | Prevents M3/M4 bolt washers crushing hollow skins |
| **Infill Pattern & Density** | **`25%` Gyroid** (`40%` Gyroid on `J2` `28 g` sector & `J3` `18 g` rim) | True isotropic 3D shear stiffness with zero continuous weak planes |
| **Nozzle / Bed Temp** | **`240 °C`** nozzle (`235–245 °C`) / **`80 °C`** bed (`75–80 °C`) | Higher nozzle temp maximizes interlayer weld strength |
| **Part Cooling Fan** | **`30%` max** (`0%` first 3 layers, `50%` bridges only) | Excess fan on PETG ruins Z-layer adhesion — keep cooling low! |
| **Supports / Brims** | Tree supports (`touching buildplate only`) + `5 mm` outer brim on tall/slender parts (`L1`/`L2` trusses) | Keeps scrap strictly `≤ 15%` (`126 g` total scrap budget) |

### 3.2 Mandatory 5-Minute Tolerance Test (Before Printing Plate 1!)

Print a tiny `~6 g` test coupon containing:
* Bearing bores: `Ø16.0 mm` (`688ZZ` / `625ZZ`), `Ø22.0 mm` (`608ZZ`), `Ø24.0 mm` (`6802ZZ`), `Ø32.0 mm` (`6002ZZ`)
* Hex socket: `12.0 mm` across-flats (for QuartzComponents `6 × 18 mm` brass hex coupling)
* CFRP channel: `Ø4.0 mm` rod groove

Adjust your slicer's **XY Hole Compensation** (`-0.05` to `+0.10 mm`) until bearings seat with a firm **thumb-press slip/snug fit** (never hammer bearings so hard that you crack PETG!) and the brass hex pushes cleanly into Zone B with zero rotational rattle.

### 3.3 Complete 18-Subassembly Print Schedule, Mass Budget & Z-Layer Tension Rules

> **THE GOLDEN ORIENTATION RULE:** FDM 3D prints are weakest between Z-layers (`~55–65%` of XY strength). Every single part below is oriented so **tension, hoop, and bending loads run strictly along continuous XY extruded filaments — Z-layers are NEVER loaded in tension!** (And the two vertical hollow tubes — `J1` turret and `J6` barrel — are **`6061-T6` seamless aluminum**, permanently eliminating printed tube delamination!)

| Plate | Subassembly (`architecture.json` Verified Breakdown) | Net PETG (g) | Exact Bed Orientation | Why Z-Layers Are Never Loaded in Tension |
| :-: | :--- | --: | :--- | :--- |
| **1** | Base pedestal `6002ZZ` turret housing, `J1` motor mount & `J1 R=60 mm` ring | **82** | Base flange flat on bed (`Z = vertical`) | `6002ZZ` bores are continuous XY hoops; bending load is carried by `6061-T6` Al tube, not PETG Z-layers! |
| **1** | Rotating `Ø190 mm` skeletonized `J1` carousel deck, `J2` towers & rear `P6` saddle | **140** | Print deck flat (`Ø190 mm` fits `220×220` bed cleanly!); print **`J2` towers separately flat on their X-Z side** & bolt to deck! | Printing `J2` towers on their X-Z cheek plane puts `85 N` shoulder tension & `608ZZ` axle shear across continuous XY fibers! |
| **2** | `4× P1_MUSCLE_POD` **open-top ventilated** cradles, `625ZZ` straddle pillows & two-zone `Ø16/Ø32 mm` **filleted** hex drums (`4× 24 g` max budget; open-top pod saves `~33%` pod plastic!) | **96** | **Drums:** flat on Zone B `Ø32 mm` cheek face (`2.5 mm` conical root fillet + `45°` support-free top chamfer -> `3.96%` overhang, `SF_delam = 3.131 ≥ 3.0`!); **Open-Top Cradles:** flat on base flange (`1.5 mm` radial air gap around motor can -> `61.19 °C < 75 °C` Tg @ `40 °C` ambient!) | Hex socket flats (`12 mm` AF) are continuous unbroken XY perimeters (`22` loops!); `2.5 mm` conical fillet cuts Z-delam stress `7.006 → 6.387 MPa`; M4 axial bolt compresses Z-layers! |
| **2** | `J2` moving condyle yoke + reinforced `28 g R=64 mm` sector + `AS5600` cap | **42** | Sector & yoke flat on X-Z pulley plane | All `R=64 mm` spoke & rim tension loads (`155.3 N` clamped) lie 100% in the XY plane! |
| **2** | `J3` moving condyle yoke (`13 g`) + `R=48 mm` spoked rim (`18 g`) + `AS5600`/mux mounts (`3 g`) | **34** | Rim & yoke flat on X-Z pulley plane | Identical continuous XY filament path around `608ZZ` bores and pulley rim |
| **3** | `L1` `P4_175` **`47 × 24 mm`** twin-CFRP Warren-truss skeleton (`1.5 mm` walls) | **30** | Flat on wide `47 mm` face (`X` along `175 mm` length) | Truss diagonals & CFRP rod channels print continuously in XY; `Ø4 mm` CFRP rods carry bending tension! |
| **3** | `L2` `P4_175` **`36 × 24 mm`** twin-CFRP Warren-truss skeleton (`1.5 mm` walls) | **30** | Flat on wide `36 mm` face (`X` along `175 mm` length) | Continuous XY Warren-truss struts + `Ø4 mm` twin CFRP spines |
| **3** | `P2_TSA_BOOSTER` forearm housing, guide & plunger | **16** | Housing flat on side (`50 N` string axis parallel to XY bed!) | `50 N` string reaction between `625ZZ` thrust pocket & front guide pulls strictly along continuous XY lines! |
| **3** | `J4/J5` split-axle diff wrist clevis/carriers (`26 g`) + `2× R=24 mm` rims (`10 g`) | **36** | Rims flat on pulley plane; split clevis cheeks flat on X-Z plane | Paired `625ZZ` bearing bores & `R=24 mm` cable grooves run in continuous XY loops |
| **3** | `L3` open-frame `J6` housing (`14 g`) + `R=20 mm` drum (`8 g`) + `R=9 mm` enc pulleys (`4 g`) | **26** | Housing flat on mounting spine; drums/pulleys flat on cheek face | `6802ZZ` & `625ZZ` hoops in XY; barrel bending carried by `75 mm 6061-T6` Al tube! |
| **3** | `J1` parallel encoder bracket, wire strain-relief clips & wedge-turnbuckle blocks | **26** | Flat on side (turnbuckle load axis in XY) | `85 N` tendon wedge compression stays strictly within XY walls |
| **4** | `P5_KDOCK_DESKTOP` master flange PETG body & pogo carrier | **24** | Flat on rear mounting face (`Z = axial`) | `135 N` magnetic preload compresses Z-layers (PETG is strong in compression; zero tensile pull on Z!) |
| **4** | `T1` Soft Gripper (`18 g` blank plate + `24 g` Fin-Ray fingers & bell-crank) | **42** | Plate flat on mating face; Fin-Ray fingers & bell-crank **on edge** (`XY = flex plane`) | Fin-Ray living ribs flex cleanly in XY without ever snapping along a Z-seam! |
| **4** | `T2` Rotary Driver (`18 g` blank plate + `20 g` 3-jaw ER drawbar collet & Oldham) | **38** | Plate flat; Oldham discs flat; 3-jaw collet cone upright (`0.16 mm` layer) | `15°` taper wedge presses radially outward into continuous XY hoops |
| **4** | `T3` Tactile Stylus (`18 g` blank plate + `14 g` dual-stage flexure & T-slot) | **32** | Plate flat; Stage-A/B leaf flexures **on edge** (`XY = bending plane`) | `0.80 N/mm` and `25 N/mm` flexure blades bend across unbroken XY perimeter lines! |
| **5** | `T4` Wrench/V-Cradle (`18 g` blank plate + `26 g` serrated V-block & RCC collar) | **44** | Plate flat; V-block on side so wrench reaction loads XY ribs | Sagittal wrench lever force loads solid XY cross-ribs in shear/compression |
| **5** | `T5` Universal Blank + Syringe Clip (`18 g` blank plate + `8 g` syringe bracket) | **26** | Plate flat; syringe clip on side (`XY` C-clip spring arms!) | Syringe clip snaps over barrel without snapping between Z-layers |
| **5** | 5-Bay Closed-Loop Dual-Rail `6°` Static Undock Cam Rack (skeletonized perimeter rails) | **75** | Modular rail segments printed flat on base mounting flange | `65.53 N` closed-loop vertical peel loads the upper/lower rail truss cleanly |
| | **TOTAL NET PRINTED PETG (ALL 18 SUBASSEMBLIES)** | **839 g** | | |
| | **TOTAL GROSS PRINTED PETG (+15% Brims, Supports & Calibration Coupon)** | **965 g** | **≤ 1,000 g Single Spool (`35 g` remaining margin!)** | Weigh spool before & after each plate! |

---

## 4. Mechanical Assembly — Primitives `P1` through `P6` & Adapters `T1`–`T5`

Assemble the robot from the ground up in five modular stages. Do **NOT** glue anything until you complete the dry-fit sanity check for that stage!

### 4.1 Weighted MDF Base Pedestal & Hollow `J1` Aluminum Turret

```
             Rotating Ø190 mm Carousel Deck (bolts to top flange)
        ===========================[  ]===========================
                                   |  |   <-- 75 mm Ø15×11 mm 6061-T6 Al Tube
          [625ZZ]  R_enc=9 mm (1:1)|  |       (2× 6002ZZ spaced 30 mm apart)
           |   |===================|  |       7 Silicone Wires inside Ø11 mm ID
          [625ZZ]  C_enc = 23.0 mm |  |       (20.52 mm² / 95.03 mm² = 21.6% fill)
          AS5600                   |  |
        ===========================|  |===========================
        [MTR-QC6224 J1 Motor]     (6002ZZ ×2)     [2 kg Ballast Pouch]
        [12V 5A SMPS + E-Stop + Safety Relay]
        ================ 220 × 220 × 18 mm MDF Base ================
```

1. **Cut the `6061-T6` Aluminum Seamless Tube (`L36`):** Measure your `150 mm` length of **`Ø15.0 mm OD × Ø11.0 mm ID`** `6061-T6` aluminum tube (`₹55`) and hacksaw cleanly into **two exact `75.0 mm` pieces** (Piece #1 = `J1` hollow turret shaft; Piece #2 = `J6` hollow wrist barrel). Use a round needle file and `400`-grit sandpaper to chamfer the inner `Ø11.0 mm` rims glass-smooth on all four ends so wire insulation can never snag or chafe!
2. **Prepare the Weighted MDF Base (`L39`):** Drill four `Ø4.5 mm` mounting holes in the `220 × 220 × 18 mm` MDF/plywood offcut matching the PETG pedestal turret baseplate, plus mounting holes for the `12V 5A` SMPS, `XB2-ES542` mushroom E-stop enclosure (front-left corner, instant hand reach!), and `2 kg` stone/sand ballast pouch strapped cleanly across the rear/under-frame.
3. **Press `2× 6002ZZ` Turret Bearings (`L21`):** Seat both `6002ZZ` (`15 × 32 × 9 mm`) bearings into the top and bottom pockets of the PETG turret pedestal (**`30.0 mm` center-to-center spacing**). Slide Piece #1 of the `75.0 mm` `6061-T6` aluminum shaft through both bearings.
   * *Structural check:* The `6061-T6` tube (`Z = 235.5 mm³`, `276 MPa` yield) gives **`SF = 16.4×`** at `3.95 N·m` rated 500 g load and **`SF = 7.2×`** at `9.0 N·m` clamped peak — zero vertical PETG layer delamination!
4. **Mount Stationary `J1` Motor (`L03`, `L07`):** Bolt the `MTR-QC6224` (`12V 60 RPM`) motor inside the stationary base pedestal below the carousel deck. Lock the `6.0 mm` steel cross-pin hub collar (`L07`) through the factory cross-pin bore of the motor shaft and fit the `r_c = 8.0 mm` `J1` drive drum (drives the `R_j1 = 60.0 mm` carousel ring at **`7.5:1`** capstan ratio → `1.323 N·m` cont / `3.038 N·m` @ `0.8 A`).
5. **Assemble Parallel `1:1` `J1` `AS5600` Counter-Shaft (`L12`, `L25`):**
   * Press **PAIRED `2× 625ZZ` bearings** (`5 × 16 × 5 mm`) spaced `15 mm` apart into the `J1` parallel encoder bracket (eliminates all single-bearing cantilever tilt!).
   * Slide the PETG `R_enc1 = 9.0 mm` pitch (`Ø20.0 mm` flange, `1.5 mm` radial wall) sleeve over the `Ø15.0 mm` aluminum turret tube, and fit the matching `R_enc2 = 9.0 mm` (`Ø20.0 mm` flange) pulley onto the `Ø5.0 mm` solid steel encoder counter-shaft at exact center distance **`C_enc = 23.0 mm`** (`5.0 mm` pitch clearance / **`3.0 mm` flange-to-flange gap**, `L_enc = 23.0 mm`).
   * Glue one diametric magnet flush onto the bottom end of the `Ø5 mm` solid shaft (`< 0.2 mm` eccentricity) and bolt the `J1 AS5600` PCB `1.0–1.5 mm` below it.
6. **Thread the 7-Wire Spiral Flex Loop Through the `J1` Bore:** Bundle these **exact 7 flexible silicone conductors** (`20.52 mm²` total / `95.03 mm²` bore = **`21.6% < 35%` fill**) in a `1.5`-turn spiral clock-spring loop (`±170°` mechanical end-stops):
   * `1. VM_MOTOR` (`16 AWG` red) • `2. GND` (`16 AWG` black) • `3. V_LOGIC 5V` (`20 AWG` orange) • `4. ESTOP_SENSE` (`24 AWG` yellow) • `5. WATCHDOG` (`24 AWG` green) • `6. J1_M+` (`20 AWG` blue) • `7. J1_M-` (`20 AWG` white).
   * *Why `J1_M+ / J1_M-` run down the bore:* `TB6612 #4` lives up on the rotating carousel while the `J1` motor sits inside the stationary pedestal; passing this 2-wire pair through the hollow turret keeps all four motor drivers together on one single perfboard!

> **Sanity Check 4.1:** Spin the aluminum turret shaft between the `±170°` stops by hand. Confirm: (a) butter-smooth bearing rotation with zero play, (b) `3.0 mm` clean flange gap on the `J1` encoder micro-capstan, (c) zero tugging or pinching of the 7-wire flex loop at both `±170°` extremes.

---

### 4.2 Rotating `Ø190 mm` Carousel, `2×2` `P1_MUSCLE_POD` Bay & Two-Zone Brass-Hex Drums

```
        Two-Zone Capstan Drum Cross-Section (J2, J3, J4A, J4B)
        ======================================================
          6 mm JGY-370 D-Shaft       Zone B (Ø32×10 mm)    Zone A (Ø16×14 mm)     625ZZ Pillow
                                    +------------------+ +--------------------+   +---------+
        =================[==========| 12 mm AF Brass   | | 6 Helical Dyneema  |===|  625ZZ  |
          Motor Gearbox             | Hex Coupling     | | V-Grooves (r=8 mm) |   | Straddle|
                                    | (9.07 mm Wall!)  | |                    |   | Bearing |
                                    +------------------+ +--------------------+   +---------+
                                     ^ M4 Axial Clamp      ^ M3 Pinch Anchor
                                       + SS Fender Washer    on Zone B Cheek
```

1. **Inspect & Label All Four `JGY-370` Worm Pods (`L01`, `L02`):**
   * Mark the two **23 RPM (`260:1`)** pods **`J2`** and **`J3`** (`750 mN·m` cont / `1,250 mN·m` @ `1.0 A` / `2,450 mN·m` stall).
   * Mark the two **40 RPM (`150:1`)** pods **`J4A`** and **`J4B`** (`350 mN·m` cont / `700 mN·m` @ `1.0 A` / `1,079 mN·m` stall).
   * Optional longevity check: crack the gearbox cover screws and verify a thin film of lithium grease (`L37`) coats the bronze worm wheel (add a pea-sized smear if dry; do NOT overpack).
2. **Assemble All Four v1.4.0 Stress-Hardened Two-Zone Brass-Hex Capstan Drums (`L06`, `L25`, `L36`) & Open-Top Ventilated Motor Pods:**
   * **v1.4.0 Thermal-Hardened Open-Top Pod:** Clamp each `JGY-370` strictly by its **front `32 × 32 mm` gearbox faceplate** (`4× M3` screws) and leave a **`1.5 mm` radial air gap** around the `Ø24.4 mm` cylindrical motor can inside an **open-top `Ø27.4 mm` rear U-saddle** (NEVER wrap the motor can in a closed PETG sleeve!). CalculiX `*HEAT TRANSFER` @ `40 °C` Indian ambient confirms this drops peak PETG from **`71.47 °C → 61.19 °C`** (`-10.28 °C`, `13.81 °C` below `75 °C` PETG `Tg`), uses `~33%` less pod plastic, and costs `₹0`!
   * **v1.4.0 Filleted Two-Zone Capstan Drum:** Print each drum with the **`2.5 mm` conical root fillet** (`r = 10.5 → 8.0 mm`, `z = 10..12.5 mm`) and **`45°` support-free top chamfer** (`z = 23.5..27.5 mm`, overhang `3.96% ≤ 5.0%`), which boosts CalculiX anisotropic Z-delamination safety factor from `2.855 → 3.131 ≥ 3.0` (`₹0` cost). Press each QuartzComponents **`6 × 18 mm` Brass Hex Shaft Coupling** (`12.0 mm` AF / `13.86 mm` AC, `₹93/ea`) fully into **Zone B** — the **`Ø32.0 mm OD × 10.0 mm` thick** reinforced PETG side cheek flange located **strictly outside** the **`Ø16.0 mm` (`r_c = 8.0 mm`) × `14.0 mm`** Zone A helical winding drum.
   * *Why Two-Zone Matters:* Sitting outside the `Ø16 mm` winding zone gives `(32.0 - 13.86)/2 = 9.07 mm` of solid radial PETG wall (`~22` solid perimeters!). Across the 6 active hex half-faces (`h = 10.0 mm`), true normal-bearing stress at `2.45 N·m` full stall is only **`6.81 MPa` uniform (`SF = 7.35×`)** / **`10.21 MPa` linear-elastic peak (`SF = 4.90×`)**, and just **`5.21 MPa` (`SF = 9.60×`)** at `1.0 A` operational clamp!
   * Install the **M4 stainless axial clamping screw + M4 stainless fender washer** into the end of the brass hex coupling to lock the PETG drum axially with zero creep.
   * Slide each drum assembly onto its `6.0 mm` JGY-370 D-shaft, align one M4 set-screw squarely onto the D-flat, and tighten firmly (add a tiny drop of blue threadlocker or nail polish on the set-screws).
   * Install an **outboard `625ZZ` straddle pillow-block bearing** (`4×` total) onto the `Ø5 mm` free-end boss of every drum so the pillow reacts `> 50%` of the radial pretension (protecting the JGY-370 sleeve bushing from cantilever wear!).
3. **Mount the `2×2` L-Interlocked Pod Bay on the `Ø190.0 mm` Carousel (`R = 95.0 mm`):**
   * Bolt the rotating `Ø190 mm` skeletonized carousel deck onto the top flange of the `J1` aluminum turret shaft.
   * Arrange the 4 right-angle pods (`77 × 25 × 32 mm` motor/gearbox + `32 × 28 × 32 mm` drum/pillow = `53 mm` transverse, shafts parallel to `Y` for X–Z sagittal tendon wrap) in the **symmetric L-interlocked `2×2` bay**:
     * Inner clearance: `y_inner = ±13.0 mm` (cleanly clears central `Ø24 mm` turret boss).
     * Inter-pod X/Y gaps: `3.0 mm` → total footprint **`114.0 × 132.0 mm`** (`±57.0 mm X`, `±66.0 mm Y`), worst-case corner radius `r_max = √(57² + 66²) = 87.21 mm < 95.0 mm` (**`7.79 mm` radial rim margin**!).
     * Vertical deck envelope: **`z = 0..42.0 mm`**.
4. **Bolt the `J2` Shoulder Towers & Rear `P6` Perfboard Saddle:**
   * Bolt both side-printed `J2` towers onto the carousel so the `J2` axle centerline sits at exactly **`z_shoulder_rel = 115.0 mm`** above the deck.
   * Bolt the rear vertical `P6_CONTROLLER_CORE` perfboard saddle (`50 × 70 mm` board envelope) at **`x = -88..-66 mm, y = ±25 mm, z = 42..112 mm`**.
   * Verify `r_max = √(88² + 25²) = 91.48 mm < 95.0 mm` (`3.52 mm` inside the carousel rim!).

> **Sanity Check 4.2:** Dry-fit the `R_j2 = 64.0 mm` shoulder sector onto the `J2` towers (`z = 115 mm`) and swing it through `-110°..+110°`. Confirm:
> * Bottom edge of `J2` sector (`z = 115 - 64 = 51.0 mm`) clears the top of the `z = 42.0 mm` motor deck by **`9.0 mm`**.
> * Rear edge of `J2` sector (`x = -64.0 mm`) clears the front face of the rear `P6` perfboard saddle (`x = -66.0 mm`) by **`≥ 2.0 mm`** at ALL `q2` angles!

---

### 4.3 `J2` Shoulder, `L1` (`205 mm`), `J3` Elbow, `L2` (`205 mm`) & Forearm `P2_TSA_BOOSTER`

1. **Assemble the `J2` Stationary Axle Stack-Up (`35.0 mm` Span / `57.0 mm` Outer Clevis):**
   * Slide the flanged coaxial rolling idlers (`L24`, `L42`) onto the `Ø8.0 mm` hollow steel `J2` axle (`57 mm` outer clevis width) in this **exact alternating order**:
     ```
     [Left Tower] ─ [608ZZ] ─ (Inner Clevis Face)
        [0.5 mm SS Shim #1]
        [688ZZ #1: J4A Upper]  <-- r_i = 8.25 mm
        [0.5 mm SS Shim #2]
        [688ZZ #2: J4B Upper]
        [0.5 mm SS Shim #3]
        [688ZZ #3: J3 Upper]
        [0.5 mm SS Shim #4]    <-- Centerline (y = 0)
        [688ZZ #4: J3 Lower]
        [0.5 mm SS Shim #5]
        [688ZZ #5: J4B Lower]
        [0.5 mm SS Shim #6]
        [688ZZ #6: J4A Lower]
        [0.5 mm SS Shim #7]
     (Inner Clevis Face) ─ [608ZZ] ─ [Right Tower]
     ```
   * *Exact axial math:* `6 × 5.0 mm` (`688ZZ`) `+ 7 × 0.5 mm` (`M8 × Ø19 × 0.5 mm` SS shims) `+ 1.5 mm` running clearance = **`35.0 mm`** intercondylar span! The `Ø19.0 mm` shims overhang the `Ø16.0 mm` bearing OD by **`1.5 mm`** (`3.0×` the `0.50 mm` Dyneema line), making it physically impossible for any tendon to walk off or jam between races.
   * Mount the moving `J2` condyle yoke (`2× 608ZZ`) and reinforced `28 g` `R_j2 = 64.0 mm` 240° spoked sector (`60 g` total moving `J2` module). Glue a diametric magnet centered on the solid outer axle cap and bolt the `J2 AS5600` PCB (`0.5–1.5 mm` gap).
2. **Bond & Assemble `L1` (`205.0 mm` Pitch Span, `47.0 × 24.0 mm` Twin-CFRP Truss):**
   * **WEAR A DUST MASK!** Wrap masking tape around two `Ø4.0 mm` pultruded CFRP rods (`L29`) and hacksaw two `~195 mm` spines (cutting wet reduces dust). Lightly scuff ends with `220`-grit sandpaper and wipe clean with isopropyl alcohol.
   * Mix a small batch of 2-part Araldite epoxy (`L37`) and bond both rods into the `L1` `P4_175` PETG Warren-truss channels at **`y = ±20.0 mm`** (`40.0 mm` center spacing; `1.5 mm` outer wall + `1.5 mm` inner bonding wall → **`±16.50 mm` clear interior** enclosing all 6 tendons `|y| ≤ 15.25 mm`, rod inner edges at `±18.0 mm` clearing `J2`'s `±16.75 mm` bearing race, and `47.0 mm < 57.0 mm` clevis!).
   * Clamp flat on a level surface to cure for 12 hours (zero twist!). Snap into the `J2` 4-way 90°-clocked bayonet collar and lock with `2× M3` stainless cross-bolts.
3. **Assemble the `J3` Elbow Condyle (`24.0 mm` Span / `46.0 mm` Outer Clevis, `94 g` Installed):**
   * Load the `46 mm` hollow `Ø8 × 6 mm` steel axle in this **exact alternating order**:
     `[Shim #1] [688ZZ: J4A-Up] [Shim #2] [688ZZ: J4B-Up] [Shim #3] [688ZZ: J4B-Dn] [Shim #4] [688ZZ: J4A-Dn] [Shim #5]`
     = `4 × 5.0 mm + 5 × 0.5 mm + 1.5 mm clearance` = **`24.0 mm`** intercondylar span!
   * Press `2× 608ZZ` into the `J3` moving yoke (`13 g`), bolt the `18 g R_j3 = 48.0 mm` spoked rim, and mount the solid-axis `J3 AS5600` magnet & PCB (`6 g`). Leave the side boss clear for the `5 g` distal `J3` Junction Board (`PCA9548A + 74HC4053 + AMS1117-3.3`, Section 6.4).
4. **Bond & Assemble `L2` (`205.0 mm` Pitch Span, `36.0 × 24.0 mm` Twin-CFRP Truss):**
   * Cut and Araldite-bond the remaining two `Ø4.0 mm` CFRP rods into the `L2` `P4_175` PETG skeleton at **`y = ±14.5 mm`** (`29.0 mm` spacing; symmetric `1.5 mm` outer & `1.5 mm` inner walls → **`±11.00 mm` clear interior** enclosing all 4 wrist tendons `|y| ≤ 10.25 mm`, and `36.0 mm < 46.0 mm` `J3` outer clevis!).
   * Snap and M3 cross-bolt `L2` onto `J3`.
5. **Assemble & Mount Forearm `P2_TSA_BOOSTER` (`38 g`, at `x = 260 mm` = `55 mm` Past `J3`):**
   * **EMI First:** Solder one `100 nF` ceramic capacitor (`L20`) directly across the two motor terminals of the `N20 12V 600 RPM` (`L05`) before installing!
   * Press a **`625ZZ` axial thrust-decoupler bearing** (`> 300 N` axial load rating) into the pod bulkhead and seat the pinned `Ø5 mm` spool shaft through it. Couple the N20 D-shaft via the printed **floating dog-clutch** so the N20 gearbox transmits pure torque and **NEVER sees the 50 N axial pull!**
   * Glue **4 equally spaced (`90°` apart) small trigger magnets** around the spool rim (`4 pulses/rev` in v1.4.0!) and mount the `A3144E` Hall sensor (`L14`) `1.0–1.5 mm` away — this feeds the v1.4.0 `TB_FAULT_TSA_STALL = 10` watchdog (`|V_tsa| ≥ 4.5 V` for `≥ 260 ms` with `< 2` pulses -> immediate Cat-0 lockout even when `INA219 #3` shares `VM3` with `J6`!).
   * Tie a twin-strand loop of `0.50 mm` UHMWPE (`L_0 = 90.0 mm` exact untwisted active span, `r_eff = 0.30 mm`) from the spool pins to the spring-return **`Ø5.0 mm` linear dog-pushrod** carrying its coaxial **`625ZZ` thrust-swivel collar** (allows the rod to push/pull `50 N` while `J6` rotates freely!).
   * Clamp the `P2_TSA_BOOSTER` saddle proximally onto `L2` `55 mm` past `J3` (`x = 260 mm` from `J2` → adds only `0.0969 N·m` to shoulder gravity!).

> **Sanity Check 4.3:** Flick each of the `10× 688ZZ` idlers (`6×` on `J2`, `4×` on `J3`) with a fingertip. Every single idler MUST spin freely and independently between its `0.5 mm` SS flange shims with zero rubbing! Verify `L1` and `L2` center-to-center pivot spans measure **`205.0 ± 0.5 mm`**.

---

### 4.4 `J4/J5` Differential Wrist (`70 g`), `L3 = 90 mm` Hollow `6061-T6` Barrel (`85 g`) & Local `J6`

```
        L3 = 90.0 mm End-View (Looking Along +X Toward K-DOCK Ø74 mm Outer Rim)
        =======================================================================
                          .- - - - - - - - - - - - -.
                       .'    K-DOCK Rim (R=37 mm)     '.
                     /        .---.                     \
                    |        ( r=5 )  <-- Local N20      |
                    |         '---'       Pinion (Ø12 fl)|
                    |         |2 mm gap   C_j6 = 29.0 mm |
                    |      .-'-----'-.    L_j6 = 24.82 mm|
                    |     /  R2=20 mm \   Max r = 35 mm  |
                    |    |  [Ø15/11 Al]|  (< 37 mm!)     |
                    |    |  (TSA+4 W)  |                 |
                    |     \   R_enc=9 /---3 mm gap-.     |
                    |      '-._____.-'   / R_enc=9  \    |
                    |                   | Paired 2×  |   |
                     \                   \ 625ZZ    /   /
                       '.                 'AS5600--'  .'
                          '- - - - - - - - - - - - -'
                         C_enc = 23.0 mm (Max r = 33 < 37 mm!)
```

1. **Assemble the `J4/J5` Split-Axle `1:1` 3-Bevel Differential Wrist (`70 g`):**
   * Press **PAIRED `4× 625ZZ` bearings** (`2×` spaced bearings on the left solid stub `q_A`, `2×` spaced bearings on the right solid stub `q_B` — zero single-bearing cantilever tilt!) into the split-axle clevis cheeks, leaving the central `Ø14 mm` intercondylar passage completely open for the `Ø5 mm` TSA rod and 4 K-DOCK wires.
   * Mount the two `R_w = 24.0 mm` lateral pulley rims and the symmetric **`1:1` 3-bevel differential gears** (`Z_out = Z_side` → **`J4` Wrist Pitch `[0, -1, 0]`** `= (q_A + q_B)/2`, **`J5` Wrist Yaw `[0, 0, 1]`** `= (q_A - q_B)/2`, orthogonal to coaxial `J6` Roll `[1, 0, 0]`).
   * Glue diametric magnets dead-center onto both **solid outer stub ends (`q_A, q_B`)** and bolt the `J4A` and `J4B` `AS5600` PCBs (`1.0–1.5 mm` gap) — zero hollow-bore conflict!
2. **Assemble the `L3 = 90.0 mm` Hollow `6061-T6` Barrel & Zero-Collision Local `J6` (`85 g`):**
   * Verify axial bay layout: `L3 (90.0 mm) - wrist clevis half (24.0 mm) - K-DOCK Master (14.0 mm)` = **`52.0 mm` clear axial bay**.
   * Press **`2× 6802ZZ`** thin-section bearings (`15 × 24 × 5 mm`, `7 g` ea, `L22`) into the `14 g` open-frame `L3` housing.
   * Slide Piece #2 (`75.0 mm`) of the **`Ø15.0 mm OD × Ø11.0 mm ID` `6061-T6` aluminum tube** through both `6802ZZ` bearings (`SF = 18.4×–32.1×` under wrist bending!).
   * Fit the PETG **`R_2 = 20.0 mm`** (`Ø40.0 mm` pitch, `Ø42.0 mm` flange) J6 drive drum and **`R_enc1 = 9.0 mm`** (`Ø18.0 mm` pitch, `Ø20.0 mm` flange, `1.5 mm` radial wall) encoder sleeve onto the aluminum tube and secure with radial M2.5/M3 set-pins or Araldite.
   * **Local `4:1` `J6` Drive (`L04`, `L07`):** Solder one `100 nF` EMI cap across the `N20 12V 60 RPM` (`10 g`) terminals! Fit the `3 mm` brass D-hub (`L07`) inside the **`r_1 = 5.0 mm`** (`Ø10.0 mm` pitch, `Ø12.0 mm` flange) pinion. Mount the N20 in the `L3` cradle at exact center-to-center distance **`C_j6 = 29.0 mm`** (`2.0 mm` flange-to-flange gap; outer radial reach `29 + 6 = 35.0 mm < 37.0 mm` K-DOCK outer radius; exact tangent span **`L_j6 = 24.819 mm`**!).
   * **Parallel `1:1` `J6` `AS5600` Counter-Shaft (`L12`, `L25`):** Press **PAIRED `2× 625ZZ` bearings** into the `L3` encoder boss; fit the `Ø5 mm` solid shaft + `R_enc2 = 9.0 mm` (`Ø20.0 mm` flange) pulley at exact **`C_enc = 23.0 mm`** (`3.0 mm` flange-to-flange gap; outer reach `23 + 10 = 33.0 mm < 37.0 mm` K-DOCK radius; tangent span **`L_enc = 23.0 mm`**!). Glue diametric magnet on the solid shaft end and bolt the `J6 AS5600` PCB.
   * **Thread Hollow `J6` Bore:** Pass **ONLY** the `Ø5.0 mm` TSA dog-pushrod (`19.63 mm²`) and the **4 K-DOCK wires** (`2× 20 AWG` + `2× 26 AWG` = `8.33 mm²`) through the `Ø11.0 mm` ID (`95.03 mm²`) aluminum tube (`27.96 / 95.03` = **`29.4% < 35%` bore fill**!).

> **Sanity Check 4.4:** Rotate the `J6` barrel through `±180°` while sliding the central `Ø5 mm` TSA pushrod in and out `15 mm`. Verify: (a) `2.0 mm` clear gap between `r_1` & `R_2` flanges, (b) `3.0 mm` clear gap between `R_enc` flanges, (c) zero interference with the `Ø74 mm` K-DOCK envelope, (d) zero wire binding across `±180°`.

---

### 4.5 `P5_KDOCK_COUPLER` (`71 g` Master), 5-Bay Cam Rack & All 5 Universal Adapters (`T1`–`T5`)

```
        P5_KDOCK_DESKTOP (Ø74.0 mm, PCD = 60.0 mm — Top Face View)
                            90° [V-Groove #1: 2× Ø4×10 Pins]
                                         |
                    150° (Pot Mag #2)    |    (Pot Mag #1) 30°
                         R_m=18.5 mm   (O)    R_m=18.5 mm
                                   [4-Pin Pogo]
                                  [Central Ø12 ]
                                  [  TSA Bore  ]
               210° [V-Groove #2]        |        [V-Groove #3] 330°
                                 270° (Pot Mag #3)
                             [-Y Poka-Yoke + 625ZZ Cam Roller]
```

1. **Assemble the `P5_KDOCK_DESKTOP` Master Flange (`71 g`, `Ø74.0 × 14.0 mm`):**
   * **Hardened V-Grooves (`L31`):** Press `6× Ø4.0 × 10.0 mm` AISI 52100 dowel pins in 3 radial pairs at **`90°, 210°, 330°`** on **`PCD = 60.0 mm`** (`R = 30.0 mm`; center spacing `8.485 mm`, clear gap `4.485 mm` → exact **`45.0°`** ball contact normal!). Wick a tiny dab of Araldite at the outer ends only — keep the central contact lines spotless!
   * **N52 Pot Magnets with Exact `0.20 mm` Air Gap (`L30`):** Install the `3× Ø20 × 7 mm` N52 steel-cup pot magnets at **`30°, 150°, 270°`** on **`R_m = 18.5 mm`**. **CRITICAL:** Lay a `0.20 mm` feeler gauge (or 2 stacked sheets of `80 GSM` A4 paper) flat over the keeper datum before locking the magnet screws so the magnet cups sit recessed by **`0.20 mm`** when a tool is docked! *Why:* Direct magnet-to-steel contact over-constrains the 6-DOF Maxwell spheres; the `0.20 mm` controlled air gap keeps **100% of alignment on the 6 hardened steel ball-pin contacts** while delivering **`145 N` gross − `7.2 N` pogo = `135.0 N` net preload**!
   * **4-Pin Gold Pogo Bus (`L32`):** Solder the 4 flexible K-DOCK wires (`Pin 1: 12V_SW`, `Pin 2: GND [+0.6 mm longer First-Mate-Last-Break!]`, `Pin 3: R_id / SDA / T3-Touch`, `Pin 4: Mode-Sense / SCL`) to the gold 3 A spring pogo header and bolt flush into the carrier.
   * **Poka-Yoke & Cam Roller (`L25`):** Bolt the stainless `-Y` orientation lug (`0.35 mm` radial clearance when seated → blocks `120°/240°` mismating by `> 4 mm` with zero over-constraint) and the **`625ZZ` upper cam roller**. Bolt the Master Flange squarely onto the end of the `L3` aluminum `J6` barrel!
2. **Assemble All 5 Tool-Side Plates (`T1`–`T5` — Mechanically Trapped Balls, ZERO Epoxy Peel!):**
   * On each tool's PETG blank plate (`18 g`), drop **one M4 stainless steel backing washer** into the floor of each of the 3 ball sockets (`90°, 210°, 330°` on `PCD = 60.0 mm` — spreads `31.82 N` contact load to `< 4 MPa` on PETG!).
   * Drop the `3× Ø8.0 mm` Grade G25 chrome steel balls (`L31`) onto the M4 washers, place the PETG retaining bezel (`Ø6.8 mm` chamfered apertures) on top, and **dry-dock the plate onto the Master Flange V-grooves BEFORE tightening the `3× M3` bezel screws!** Using your Master Flange as a self-aligning assembly jig guarantees `< 10 µm` pitch-triangle accuracy on every tool plate!
   * Press/screw `3× Ø22 × 2.5 mm` CRCA mild-steel keeper discs (`L31`) into the `30°, 150°, 270°` pockets (`R_m = 18.5 mm`).
   * Solder the exact **1% E24 `R_id` resistor** (between **Pin 3 & Pin 2 GND**) and a **passive short wire** (between **Pin 4 Mode-Sense & Pin 2 GND**) onto the 4-pad gold FR4 target strip (`L32`), then mount it squarely on the plate:
     * **`T1` Soft Gripper (`Bin 01: 1.2 kΩ`, `92 g`):** Mount the `1:1.2` TSA bell-crank, return spring, Fin-Ray PETG fingers, and ribbed silicone grip strips (`L33`). Check dorsal T-slot slides cleanly for `T1 ⊕ T3` piggyback.
     * **`T2` Rotary Driver & Micro-Focus Nose (`Bin 02: 1.8 kΩ`, `88 g`):** Bond `1.5 mm` Shore-60A EPDM liner (`L34`) inside the 3-jaw PETG split collet (`Ø58 mm` open → `Ø8–55 mm` clamped via `15°` ER drawbar taper cone & return spring); press the `60 mm 1/4"` magnetic hex bit extension (`L34`) coaxially behind the jaws; assemble the Oldham (`±2.5 mm` radial / `4.0 mm` axial float) compliance stage.
     * **`T3` Dual-Regime Tactile Stylus (`Bin 03: 2.4 kΩ`, `74 g`):** Assemble Stage-A (`3.5 mm`, `k1 = 0.80 N/mm`, `2.8 N` stop) and Stage-B (`1.5 mm`, `k2 = 25.0 N/mm`) flexures; wire the conductive silicone capacitive dome (`L35`) directly to **Pin 3** (driven to GND via controller-side `2N7000`!); keep the P75 gold test probe (`L35`), breaker pad, and trigger hook ready on the bayonet tip.
     * **`T4` High-Torque Wrench Jaw, Light Tool Cradle & Pass-Through Whitney RCC (`Bin 04: 3.3 kΩ`, `140 g`):** Assemble serrated V-block, `20 mm` Velcro cinch strap (`L33`), and the quarter-turn rigid/RCC lock collar carrying the `3×` angled Shore-35A silicone RCC grommets (`L33`, `L_c = 84.8 mm` elastic center).
     * **`T5` Universal Blank + Syringe Vacuum Picker (`Bin 05: 4.3 kΩ`, `52 g` blank + clip):** Snap a standard `20 mL` pharmacy syringe (`L35`) into the clip, engage its plunger head onto the central TSA dog-pushrod, and connect the nozzle via short tubing to the `Ø30 mm` silicone suction cup (`L35`).
3. **Mount the 5-Bay Closed-Loop Dual-Rail `6.0°` Static Undock Cam Rack:**
   * Screw the printed 5-bay cam rack along the front perimeter arc at **`R_rack = 260.0 mm`** centered radially on `+X` (`q_2 = 50.64°`, `q_3 = -101.29°` — NEVER use weak tangential `J1` yaw for undocking!).
   * Verify each bay has an **upper `0°` horizontal rail** (for the Master Flange's `625ZZ` shoulder roller) and a **lower `6.0°` peel-then-drop cam** (for the Tool Plate ear). When the arm pushes radially into the bay, 100% of the `65.53 N` magnetic peel force closes internally inside the rack frame — the arm pushes only **`7.87 N`** (roller) / **`12.13 N`** (PTFE) vs its `22.51 N` continuous radial capacity (`SF = 1.86×–2.86×`) until the magnets separate by `5.5 mm` (`6.0 N` residual) and drop neatly into the bay!

> **Sanity Check 4.5 (Final Mechanical Mass & Click Check):**
> * Place the complete assembled distal arm (`J2` moving half through `P5` Master Flange — without tools) on a digital kitchen scale: target **`520 g ± 15 g`**!
> * Snap each adapter `T1`–`T5` onto the Master Flange: you should hear a crisp metallic click with **zero wobble** (`135 N` straight pull-off), and sliding the Master+Tool into any rack bay by hand should peel it off effortlessly with one finger (`~0.8 kgf`).

---

## 5. Dyneema Tendon Routing, Non-Crossing Barrett-WAM Geometry & Pre-Tensioning

This section is the mechanical heart of TendoBrick v1.3.1. Take your time — neat pre-stretched non-crossing tendons make the arm feel as crisp as a gear-driven industrial robot!

### 5.1 Step 1: Cut All Tendons & Run Mandatory 24-Hour Deadweight Pre-Stretch

Braided UHMWPE Dyneema (`L26`: `0.50 mm` 4X braid, `445 N` single-strand / `890 N` twin-strand break strength) has zero material creep at low stress, **but brand-new braid undergoes ~1–2% constructional bedding-in** when first loaded. Hanging a deadweight for **24 hours before rigging removes `> 85%`** of this initial stretch permanently!

**Total line needed: `11.00 m`** out of your `100 m` spool (enough for 9 full arms or future re-strings!):

| Tendon Circuit | Strands | Exact Cut Length | 24-Hr Pre-Stretch Deadweight (Bucket + Water/Bricks!) | Target Operating Pretension `T_0` |
| :--- | :-: | :-: | :--- | :--- |
| **`J2` Shoulder** | **Twin (2×)** | `2 × 1.25 m` (`2.50 m`) | **`170 N`** total (`~17.3 kg` bucket = `85 N` / `8.7 kg` per strand) | **`85.0 N`** total (`42.5 N` / strand) |
| **`J3` Elbow** | Single (1×) | `1 × 1.65 m` (`1.65 m`) | **`120 N`** (`~12.2 kg` bucket) | **`60.0 N`** |
| **`J4/J5` Wrist A & B** | Single (1× ea) | `2 × 2.05 m` (`4.10 m`) | **`80 N`** each (`~8.2 kg` bucket) | **`35.0 N`** Desktop v1.4.0 (**`55.0 N`** Industrial — prevents slack under `1.5%` creep!) |
| **`J1` Base Yaw** | Single (1×) | `1 × 1.00 m` (`1.00 m`) | **`70 N`** (`~7.1 kg`) | **`35.0 N`** |
| **`J6` Local `4:1` Drive** | Single (1×) | `1 × 0.50 m` (`0.50 m`) | **`30 N`** (`~3.1 kg`) | **`12.0 N`** |
| **`J1` & `J6` `1:1` Encoders** | Single (1× ea) | `2 × 0.45 m` (`0.90 m`) | **`25 N`** each (`~2.5 kg`) | **`10–12 N`** |
| **`P2` Forearm TSA Loop** | Twin loop | `1 × 0.35 m` (`0.35 m`) | **`100 N`** (`~10.2 kg`, `50 N`/strand) | Zero slack at `L_0 = 90.0 mm` |

> **Indian Workshop Pre-Stretch Hack:** Tie a sturdy figure-8 loop at both ends of each cut tendon, hang from a ceiling fan hook / balcony grill / sturdy rod, and clip a **`20 L` Bisleri water jar or household bucket** below (`1 L water ≈ 1.0 kg ≈ 9.81 N` — fill `17.3 L` for `170 N`!). Make two ink marks `1,000 mm` apart on the `J2` line: after 24 hours, stretch stabilizes (`< 0.5 mm` over the last 6 hours).

### 5.2 Step 2: Strict Non-Crossing (Same-Side) Barrett-WAM Routing Rule

```
        STRICT NON-CROSSING (SAME-SIDE) ROUTING — SIDE VIEW (X-Z PLANE)
        ===============================================================
                                 +r_i = +8.25 mm (UPPER LIFTING SIDE)
           [Pod] =======>  (O) ==================== (O) ===========> [Wrist R_w=24]
          Capstan       J2 688ZZ                  J3 688ZZ              Upper Arc
           Drum         Idlers                    Idlers
           [Pod] <=======  (O) ==================== (O) <=========== [Wrist R_w=24]
                                 -r_i = -8.25 mm (LOWER ANTAGONIST SIDE)

        *** NEVER CROSS UPPER AND LOWER TENDONS IN AN "X" INSIDE L1 OR L2! ***
```

* **Insert PTFE Anti-Chafe Fairleads (`L27`) ONLY at the Base Carousel Deck Exits:** Cut `~25 mm` snippets of `2 × 4 mm` PTFE tubing and press them into the carousel deck exit holes above the 4 base capstans. **Zero Bowden tubing runs up the arm** — all `L1` and `L2` spans run completely open-air inside the widened twin-CFRP trusses!
* **Follow the Non-Crossing Rule Religiously:**
  * Every **upper lifting tendon** (`J3-Up`, `J4A-Up`, `J4B-Up`) MUST pass **strictly over the TOP (`+r_i = +8.25 mm`)** of its assigned `688ZZ` idler on `J2` and `J3` and attach to the **TOP** of its distal pulley!
  * Every **lower antagonistic tendon** (`J3-Dn`, `J4A-Dn`, `J4B-Dn`) MUST pass **strictly under the BOTTOM (`-r_i = -8.25 mm`)** of its assigned `688ZZ` idler on `J2` and `J3` and attach to the **BOTTOM** of its distal pulley!
* **Why This Rule Is Sacred:**
  1. **Zero mid-link chafing** — upper and lower lines stay `16.5 mm` apart vertically inside `L1` (`47 × 24 mm`) and `L2` (`36 × 24 mm`).
  2. **Exact Pretension Conservation (`ΔL_+ + ΔL_- = 0`)** at EVERY joint angle `q_2, q_3`.
  3. **Free Upward Gravity Assist on `J2`:** When `J3` and `J4` pull upward to support the forearm and payload, their upper tendons pull slightly **upward** over the top of `J2`'s `+8.25 mm` idlers — boosting `J2` continuous safety factor from `1.366×` (uncoupled) to **`1.567×`**! (A bad figure-8 X-crossing reverses the sign and crashes `J2 SF` below `1.20×`!)

### 5.3 Step 3: Capstan Winding (6 Wraps), Positive Anchor & M3 Wedge-Turnbuckle

1. **Lock the Arm in Calibration Zero (`q = [0°, 0°, 0°, 0°, 0°, 0°]`):** Support `L1`, `L2`, and `L3` horizontally straight along `+X` using books or cardboard blocks.
2. **Center-Anchor on Zone B Cheek (`6` Helical Wraps on Zone A):**
   * Find the exact midpoint of the tendon and clamp it positively under the **M3 stainless pinch-washer screw** on the **Zone B `Ø32 mm` cheek flange** (zero drilling through the 6 mm motor shaft!).
   * Wind **3 neat non-overlapping helical wraps** toward one side of the `Ø16.0 mm` (`r_c = 8.0 mm`) V-grooved Zone A drum for the upper strand, and **3 neat wraps** in the opposite helix for the lower strand (**`6` total wraps** → Eytelwein holding gain `e^(μ·6·2π) = 14.0×` at ultra-conservative `μ = 0.07`, Taylor-4 certified `12.2× > 10.57×` peak `1.0 A` tension ratio!).
   * *Note for Twin-Strand `J2`:* Route both `1.25 m` strands side-by-side cleanly in parallel V-grooves so they share the `85 N` load evenly (`42.5 N` each).
3. **Distal Termination (Figure-8 Knot + M3 Wedge-Turnbuckle):**
   * Route the tendon cleanly into the distal pulley groove (`J2 R=64`, `J3 R=48`, or `J4/J5 R=24`).
   * Tie a tight **Figure-8 Stopper Knot** at the exact anchor length (retains `~80%` of UHMWPE strength; sear the cut tail with a lighter and put ONE microscopic drop of Araldite/CA on the dead tail tip ONLY — never glue the load-bearing strand!).
   * Seat the knot behind the printed **M3 Stainless Wedge-Turnbuckle Block** with a **DIN 127 M3 spring washer** (`> 1,000 N/mm` rigid seating — never use soft coil springs that ruin joint stiffness!).

### 5.4 Step 4: Pre-Tensioning Targets & Guitar-Tuner Pluck Frequency Check

Turn each M3 wedge-turnbuckle screw clockwise in half-turn increments until the open tendon span hits its target tension. You can verify tension with **ZERO expensive tensiometer** using two cross-checked workshop methods:

* **Method A — Smartphone Audio Pluck Check (Free `Phyphox` / `Spectroid` App):** Pluck the clear open tendon span like a guitar string right next to your phone microphone and read the fundamental peak frequency `f = (1 / 2L) · √(T / μ)` (for `0.50 mm` 4X UHMWPE with `60%` braid fill, linear mass density `μ_1 = 0.1143 g/m`; twin `J2` strands share `T/2` each so `T/μ` is identical!).
* **Method B — Luggage-Scale Lateral Deflection Check:** Hook a digital luggage/fishing scale at the exact midpoint of the open span and pull sideways by **`δ = 2.0 mm`**: `F_lat = 4 · T · δ / L`.

| Axis | Nominal Operating `T_0` | Clear Pluck Span `L` | Target Pluck Frequency (Musical Pitch) | 2.0 mm Mid-Span Pull Force (`F_lat`) |
| :--- | :--- | :-: | :--- | :--- |
| **`J2` Shoulder (Twin)** | **`85.0 N`** total (`42.5 N`/strand) | `180 mm` (base → `J2`) | **`1,694 Hz`** (`~G#6` ± 80 Hz) | **`3.78 N`** (`~385 gf`) |
| **`J3` Elbow (Single)** | **`60.0 N`** | `175 mm` (`L1` clear) / `205 mm` (pitch) | **`2,070 Hz`** (`~C7`) / **`1,767 Hz`** (`~A6`) | **`2.74 N`** (`~280 gf` @ `175 mm`) |
| **`J4/J5` Wrist (v1.4.0 Desktop Spec)** | **`35.0 N`** (v1.4.0 anti-creep; drag `0.0711 N·m = 4.03%`) | `175 mm` (`L2` clear) / `205 mm` (pitch) | **`1,581 Hz`** (`~G6`) / **`1,350 Hz`** (`~F6`) | **`1.60 N`** (`~163 gf` @ `175 mm`) |
| **`J4/J5` Wrist (v1.4.0 Industrial Spec)** | **`55.0 N`** (Industrial `3 kg` / `nail_gun` / `ball_valve`) | `175 mm` (`L2` clear) / `205 mm` (pitch) | **`1,982 Hz`** (`~B6`) / **`1,692 Hz`** (`~G#6`) | **`2.51 N`** (`~256 gf` @ `175 mm`) |
| **`J6` Local `4:1` Drive** | **`12.0 N`** | `24.82 mm` (too short for audio) | Hand-taut, zero rotational lash | Zero play when nudging `R2=20` drum |
| **`J1` & `J6` `1:1` Encoders** | **`10–12 N`** (positive-pinned!) | `23.0 mm` | Snug & positive-pinned at pulley mid-wrap | Zero slip over full `±180°` sweep |

> **v1.4.0 Wrist Pretension Upgrade (`25 → 35 N` Desktop / `45 → 55 N` Industrial):** Path A stress testing showed that raising nominal wrist pretension to **`35.0 N`** Desktop (`55.0 N` Industrial, still `< 12.5%` of `445 N` single-strand Dyneema break strength -> `SF > 8×`) preserves strictly positive slack-side tension even after `1.5%` constructional creep under heavy wrist loads (`quarter_turn_ball_valve` / `nail_gun`), while keeping 4-strand `688ZZ` rolling-idler drag to just `0.0711 N·m` (`4.03%` of `1.764 N·m` continuous torque). After tensioning, flex all joints through `±90°` ten times, re-check pluck frequencies, and tighten the M3 locknut!

---

## 6. Electronics Perfboard Assembly, Wiring & First Power-Up Smoke Test

### 6.1 Complete Power, Safety & Signal Architecture

```
[230 V AC] -> [12V 5A SMPS trimmed to 11.80 V]
                 │
                 ├──(ALWAYS-ON LOGIC BRANCH)──> [LM2596 Buck trimmed to 5.00 V]
                 │                                  └──(J1 Bore: V_LOGIC 5V + GND)──> Carousel:
                 │                                        ├──> ESP32-WROOM-32 5V/VIN
                 │                                        │      └──> ESP32 Onboard 3.3 V Reg (~30 mA ext!)
                 │                                        │             ├──> 3× INA219 VCC (0x40/41/44)  [I2C0]
                 │                                        │             ├──> 3× SN74HC595N VCC (V_IH=2.31V)
                 │                                        │             ├──> 4× TB6612FNG VCC  (V_IH=2.31V)
                 │                                        │             └──> J1 AS5600 VCC (0x36)        [I2C0]
                 │                                        └──(Across J2: 5V_LOGIC)──> Distal Arm:
                 │                                              ├──> Forearm A3144E Hall (PU to 3.3 V -> GPIO35)
                 │                                              └──> J3 AMS1117-3.3 LDO (Clean Local 3.3 V!)
                 │                                                     ├──> PCA9548A (0x70)      [I2C1]
                 │                                                     ├──> 74HC4053 (VCC=3.3V!) [Direct SR3 Q2]
                 │                                                     └──> 5× AS5600 (J2,J3,J4A,J4B,J6)
                 │
                 └──(IEC CAT-0 E-STOP BRANCH)──> [5 A Inline Fuse] ──> [12V 10A Relay NO Contacts]
                                                                              │ (Coil: E-Stop NC + Green Reset
                                                                              │  + GPIO2 IRLZ44N WDT + 1N4007)
                                  [SMBJ12A TVS + 2× 1000 µF 25V Bulk Caps] <──┤
                                                                              └──(J1 Bore: VM_MOTOR 16 AWG)──>
                                        ├──> INA219 #1 (0x40) -> VM1 -> TB6612 #1 (J2 + J3, 2× 1.1 A PTC)
                                        ├──> INA219 #2 (0x41) -> VM2 -> TB6612 #2 (J4A + J4B, 2× 1.1 A PTC)
                                        ├──> INA219 #3 (0x44) -> VM3 -> TB6612 #3 (P2 TSA + Local L3 J6)
                                        ├──> Direct 1.1 A PTC -> VM4 -> TB6612 #4 (J1 + Aux, NO Shunt!)
                                        └──> IRF9540N Soft-Start Cold-Switch -> KDOCK_12V_SW (SMBJ15A TVS)
```

> **CRITICAL `3.3 V` CAROUSEL LOGIC RULE:** NEVER wire `5.0 V` to the `VCC` pins of the `3× INA219`, `3× SN74HC595N`, `4× TB6612FNG-MOD`, or `J1 AS5600`! Powering ALL of them natively from the **ESP32 `3.3 V` rail** (`~30 mA` total external draw, leaving `> 400 mA` headroom):
> 1. Keeps all three `CJMCU-219` onboard `10 kΩ` pull-ups strictly tied to **`3.3 V`** (`3.33 kΩ` net on `I2C0`) — ZERO `5 V` damage to the non-5V-tolerant ESP32 (`3.6 V` abs max) while `INA219` still measures `0–26 V` high-side `VM1–VM3`!
> 2. Drops `SN74HC595N` and `TB6612FNG` logic-high threshold to `V_IH(min) = 0.7 × 3.3 = 2.31 V << 3.3 V` — rock-solid CMOS signaling!

### 6.2 Exact `ESP32-WROOM-32` Pinout (`17` Safe Outputs + `4` `ADC1` Inputs)

**FORBIDDEN PINS (ZERO USED):** Never connect anything to `GPIO0` (boot strap), `GPIO1/3` (UART0 USB), `GPIO6–11` (internal flash), or `GPIO12` (flash voltage strap). `GPIO15` remains an unused spare!

| Group | ESP32 Pin | Signal Name | Exact Destination & Boot-Safety Hardware |
| :--- | :---: | :--- | :--- |
| **LEDC PWM (8)** | `GPIO13` | `PWM_J2` | `TB6612 #1 PWMA` (`J2` Shoulder) |
| | `GPIO14` | `PWM_J3` | `TB6612 #1 PWMB` (`J3` Elbow — boot glitch blocked by `TB_STBY = LOW`) |
| | `GPIO16` | `PWM_J4A` | `TB6612 #2 PWMA` (`J4/J5` Diff A) |
| | `GPIO17` | `PWM_J4B` | `TB6612 #2 PWMB` (`J4/J5` Diff B) |
| | `GPIO18` | `PWM_TSA` | `TB6612 #3 PWMA` (Forearm `P2_TSA` Booster) |
| | `GPIO19` | `PWM_J6` | `TB6612 #3 PWMB` (Local `L3 J6` Roll) |
| | `GPIO23` | `PWM_J1` | `TB6612 #4 PWMA` (`J1` Base Pedestal Yaw) |
| | `GPIO25` | `PWM_AUX` | `TB6612 #4 PWMB` (Aux / 7th-DOF Humeral Roll) |
| **`3× 74HC595` (4)** | `GPIO26` | `SR_SER` | Serial data into `SR1 (Pin 14)` → `QH' (Pin 9)` → `SR2` → `SR3` |
| | `GPIO27` | `SR_SRCLK` | Shared Shift Clock (`Pin 11` on all 3 chips) |
| | `GPIO32` | `SR_RCLK` | Shared Storage Latch Clock (`Pin 12` on all 3 chips) |
| | `GPIO33` | `SR_nOE` | Shared Active-LOW `/OE` (`Pin 13`) + **`10 kΩ` pull-up to `3.3 V`** → boot Hi-Z! |
| **Dual HW I2C (4)** | `GPIO21` | `I2C0_SDA` | Base `400 kHz` `I2C0`: `INA219` `0x40/41/44` + `J1 AS5600` (`0x36`), strictly `3.3 V`! |
| | `GPIO22` | `I2C0_SCL` | Base `400 kHz` `I2C0` clock |
| | `GPIO4` | `I2C1_SDA` | Arm `100 kHz` `I2C1` → `J3 PCA9548A` (`0x70`), `2.2 kΩ` PU to `3.3 V` + `100 Ω` damping |
| | `GPIO5` | `I2C1_SCL` | Arm `100 kHz` `I2C1` clock (strapping default HIGH → safe w/ `2.2 kΩ` PU to `3.3 V`) |
| **Watchdog (1)** | `GPIO2` | `SAFETY_WDT_EN` | `IRLZ44N` gate for `12V 10A` safety relay + **`10 kΩ` pull-down to GND** → boot OFF! |
| **Input-Only `ADC1` (4)** | `GPIO34` | `ESTOP_SENSE` | Post-relay `VM_MOTOR` voltage divider (`100 kΩ` top / `22 kΩ` bottom → `~2.13 V` @ `11.8 V`) |
| | `GPIO35` | `TSA_HALL` | Forearm `A3144E` open-collector output + **`10 kΩ` pull-up strictly to `3.3 V`**! |
| | `GPIO36 (VP)` | `KDOCK_RID_ADC` | K-DOCK Pin 3 via `74HC4053 LOW` + `R_ref = 22.0 kΩ` `1%` pull-up to `3.3 V` + **mandatory v1.4.0 `100 nF` ceramic cap to star GND** (`17,473×` PWM crosstalk cut!) |
| | `GPIO39 (VN)` | `KDOCK_MODE_ADC` | K-DOCK Pin 4 via `74HC4053 LOW` + **`100 kΩ` pull-up to `3.3 V`** |

#### Daisy-Chained `3× SN74HC595N` (`VCC = 3.3 V`, `24` Latched Outputs)

Tie `SRCLR (Pin 10)` on all three chips to `3.3 V` and add a `100 nF` decoupling cap per chip:

| Shift Register | Bit(s) | Signal Name(s) | Mandatory Boot-Safety Pull-Down / Driver |
| :--- | :--- | :--- | :--- |
| **`SR1`** | `Q0..Q7` | `J2_AIN1/2`, `J3_BIN1/2`, `J4A_AIN1/2`, `J4B_BIN1/2` | Direct `3.3 V` CMOS to `TB6612 #1 & #2` (`VCC = 3.3 V`) |
| **`SR2`** | `Q0..Q7` | `TSA_AIN1/2`, `J6_BIN1/2`, `J1_AIN1/2`, `AUX_BIN1/2` | Direct `3.3 V` CMOS to `TB6612 #3 & #4` (`VCC = 3.3 V`) |
| **`SR3`** | `Q0` | `TB_STBY` | Shared `STBY` on all `4× TB6612` + **`10 kΩ` pull-down to GND** (boot OFF!) |
| | `Q1` | `KDOCK_12V_SW_EN` | **`10 kΩ` PD to GND** → `1 kΩ` → `2N2222` → `IRF9540N` gate (`10 kΩ` PU to `11.8 V` + `100 nF` `5 ms` soft-start ramp + `SMBJ15A` TVS) |
| | `Q2` | `KDOCK_I2C_MODE_SEL` | **`10 kΩ` PD to GND** → wire **DIRECTLY (non-inverting, ZERO `2N2222`!)** across `J2` to `3.3 V 74HC4053` select pins (`0.0 V` boot LOW = isolated ADC1!) |
| | `Q3` | `T3_TOUCH_EN` | **`10 kΩ` PD to GND** → `2N7000` gate pulling `KDOCK_RID_ADC` net to GND for capacitive touch! |
| | `Q4 / Q5` | `LED_R / LED_G` | Red fault/E-stop LED & Green ready LED (with `330 Ω` series resistors) |
| | `Q6 / Q7` | `AUX_EN / SPARE` | Auxiliary digital enable / spare latched bit |

### 6.3 Carousel Perfboard (`50 × 70 mm`) & `3× INA219` High-Side Wiring (`0x40 / 0x41 / 0x44`)

Mount all carousel electronics onto one `50 × 70 mm` double-sided perfboard (`L38`) — or order the **optional `₹250` `50 × 70 mm` 2-layer KiCad PCB** (`electronics/pcb/tendobrick_v131.kicad_pcb`, `0` DRC errors, `114/114` routed) — sized to bolt directly to the rear vertical carousel saddle (`x = -88..-66 mm, y = ±25 mm, z = 42..112 mm` — `+2.0 mm` behind `R_j2 = 64 mm`!). **MANDATORY v1.4.0 EMC STEP (₹0 extra, inside `L20`):** solder a **`100 nF` ceramic capacitor** directly from `GPIO36 (VP)` (`KDOCK_RID_ADC`) to carousel star `GND` (cuts `20 kHz` PWM crosstalk **`17,473×`**, `7,164 mV → 0.41 mV p-p`), and wire `I2C1_SDA/SCL` inside a twisted/shielded ground guard (`I2C1 V_OL = 0.717 V < 0.99 V`). Use DIP-16 sockets for the `3× SN74HC595N` and female pin headers for the ESP32 and `4× TB6612FNG-MOD` so you can unplug them for the smoke test!

**Configure the `3× CJMCU-219` (`INA219`) I2C Address Bridges BEFORE Soldering:**

| Module | `A1` Pad | `A0` Pad | I2C0 Address | High-Side Series Wiring (`VIN+` → `VIN-`) | Monitored Channels |
| :--- | :-: | :-: | :-: | :--- | :--- |
| **`INA219 #1`** | Open | Open | **`0x40`** | `VM_MOTOR` → `VIN+` \| `VIN-` → `TB6612 #1 VM` | `J2` Shoulder + `J3` Elbow (+ `2× 1.1 A` PTCs on motor outs) |
| **`INA219 #2`** | Open | **Bridge** | **`0x41`** | `VM_MOTOR` → `VIN+` \| `VIN-` → `TB6612 #2 VM` | `J4A` + `J4B` Wrist (+ `2× 1.1 A` PTCs on motor outs) |
| **`INA219 #3`** | **Bridge** | Open | **`0x44`** | `VM_MOTOR` → `VIN+` \| `VIN-` → `TB6612 #3 VM` | `P2` TSA Booster + Local `L3 J6` Roll (direct `0.8 mA` `I_TSA` when `J6` idle!) |
| *`TB6612 #4`* | — | — | *No Shunt* | `VM_MOTOR` → **`1.1 A` PTC** → `TB6612 #4 VM` | `J1` Base Yaw + Aux 7th-DOF (protected by `1.1 A` PTC + firmware back-EMF clamp `≤ 0.8 A`) |

### 6.4 Distal `J3` Elbow Junction Board (`PCA9548A` + `3.3 V 74HC4053` + `AMS1117-3.3`) & Harnesses

Cut a compact `~25 × 30 mm` perfboard (`5 g` total assembled) and mount it on the `J3` condyle side boss:
1. **`AMS1117-3.3` LDO (`L15`):** Input from incoming `5V_LOGIC` (`10 µF` cap to GND) → clean **`3.30 V`** output (`10 µF` cap to GND) powering `PCA9548A`, `74HC4053`, and all `5×` distal `AS5600` encoders.
2. **`PCA9548A` (`L11`):** Tie `A0 = A1 = A2 = GND` (`0x70`). Place `2.2 kΩ` pull-ups to local `3.3 V` + `100 Ω` series damping resistors on `SDA1/SCL1`. Assign mux channels strictly as:
   * **`ch0`:** `J2 AS5600` (short return spur back along `L1` — zero `J2` pivot wire crossing!)
   * **`ch1`:** `J3 AS5600` (local right next to the board!)
   * **`ch2`:** `J4A AS5600` • **`ch3`:** `J4B AS5600` • **`ch4`:** `J6 AS5600`
   * **`ch5`:** K-DOCK Active `100 kHz` I2C (routed through `74HC4053` `HIGH` side!)
   * **`ch6`:** Free (reserved for `7_DOF_REDUNDANT` humeral roll) • **`ch7`:** Spare.
3. **`74HC4053` Triple SPDT Analog Switch (`L41`, `VCC = 3.3 V`!):**
   * Power: `Pin 16 (VCC) = local 3.3 V`, `Pin 8 (GND) = GND`, `Pin 7 (VEE) = GND`, `Pin 6 (/E) = GND`, unused `S3 (Pin 9)` & `3Z` tied to GND.
   * Select: Tie `S1 (Pin 11)` and `S2 (Pin 10)` directly to incoming **`KDOCK_I2C_MODE_SEL`** (from `SR3 Q2`, with `10 kΩ` pull-down to GND — **strictly `0.0 V` boot LOW**!).
   * **Switch 1 (K-DOCK Pin 3):** Common `1Z (Pin 14)` → K-DOCK Pin 3; `LOW` throw `1Y0 (Pin 12)` → `KDOCK_RID_ADC` (`GPIO36 VP`); `HIGH` throw `1Y1 (Pin 13)` → `PCA9548A ch5 SDA`.
   * **Switch 2 (K-DOCK Pin 4):** Common `2Z (Pin 15)` → K-DOCK Pin 4; `LOW` throw `2Y0 (Pin 2)` → `KDOCK_MODE_ADC` (`GPIO39 VN`); `HIGH` throw `2Y1 (Pin 1)` → `PCA9548A ch5 SCL`.

#### Exact Arm Harness Conductor Budgets & EMI Discipline
* **Across `J2` Shoulder (`13` ultra-flex silicone wires, `Ø4.8 mm` loom, gentle service loop around `J2`):**
  1–2: `I2C1_SDA / SCL` (shielded twisted `26 AWG`) • 3–4: `5V_LOGIC` (`26 AWG`) + `GND_COMMON` (`20 AWG`) • 5–6: `TSA_M+ / M-` (twisted `20/24 AWG`) • 7–8: `J6_M+ / M-` (twisted `20/24 AWG`) • 9: `KDOCK_12V_SW` (`20 AWG`) • 10: `TSA_HALL` (`26 AWG`) • 11–12: `KDOCK_RID_ADC / KDOCK_MODE_ADC` (`26 AWG`) • 13: `KDOCK_I2C_MODE_SEL` (`26 AWG`).
* **Along `L2` Forearm (`13`-conductor `L2` flex harness + `4` short proximal `P2_TSA` wires):** `6×` (`ch2/ch3/ch4` `AS5600` I2C pairs) + `3.3V` + `GND` + `J6_M+/M-` + `KDOCK_12V_SW` + `KDOCK_P3/P4` (`= 13` wires along full `L2`), plus `4` short wires (`TSA_M+/M-`, `5V_LOGIC`, `TSA_HALL`) terminating `55 mm` past `J3` at `P2_TSA`!
* **EMI Rule:** Clip the two ferrites (`L20`) onto the `TSA` and `J6` twisted motor pairs, and zip-tie the motor power pairs strictly along the **OPPOSITE CFRP truss chord** from the shielded `I2C1` bus!

### 6.5 Staged First Power-Up Smoke Test (FOLLOW IN EXACT ORDER!)

> **STOP:** NEVER apply power with the ESP32 and motors plugged in on the first try! Follow Stages 1–4 in exact order with your multimeter in hand.

#### Stage 1 — Bare Power Rails (ESP32 UNPLUGGED, All 4 `TB6612` UNPLUGGED, Motors UNPLUGGED)
1. Plug the `12V 5A` SMPS into AC mains (double-check `L / N / Earth` terminals and cover with electrical tape/shroud!).
2. Measure SMPS DC output with multimeter and turn the yellow trimpot counter-clockwise to **`11.80 V ± 0.05 V`** (gives `+1.7 V` safety margin below `TB6612FNG` `13.5 V` max!).
3. Measure `LM2596` output and adjust its brass multi-turn trimpot to **`5.00 V ± 0.05 V`**!
4. Measure the distal `J3` `AMS1117-3.3` output: confirm **`3.30 V ± 0.05 V`**.
5. Measure `VM_MOTOR` after the safety relay NO contacts: confirm **`0.00 V`** (relay MUST stay open!). Power off.

#### Stage 2 — `3.3 V` Logic Rail, Boot-Safety & Dual-I2C Scan (Plug ESP32 + `74HC595` ONLY — Motors Still UNPLUGGED)
1. Plug the `ESP32-WROOM-32` into its socket (keep motors unplugged) and power on.
2. **CRITICAL `3.3 V` CHECK:** Measure `ESP32 3V3` pin (`3.30 V ± 0.05 V`), `I2C0_SDA (GPIO21)` (`3.30 V` — **IF YOU EVER SEE `> 3.6 V`, KILL POWER IMMEDIATELY**, you accidentally tied an `INA219` `VCC` to `5 V`!), and `I2C1_SDA (GPIO4)` (`3.30 V`).
3. **Boot-Safe `/OE` & Enable Check:** Hold the ESP32 `EN` (reset) button down and probe:
   * `SR_nOE (GPIO33)` = **`3.30 V`** (HIGH = shift registers tri-stated!)
   * `TB_STBY (SR3 Q0)` = **`0.00 V`**
   * `KDOCK_12V_SW_EN (SR3 Q1)` & `KDOCK_12V_SW` = **`0.00 V`**
   * `KDOCK_I2C_MODE_SEL (SR3 Q2)` & `74HC4053 S1/S2` = **`0.00 V`** (LOW = isolated ADC1 mode!)
   * `SAFETY_WDT_EN (GPIO2)` = **`0.00 V`** (safety relay strictly OFF!)
4. Flash the I2C bus-scanner test sketch over USB-UART and verify BOTH buses report every chip cleanly:
   * **`I2C0` (`GPIO21/22`, `400 kHz`):** `0x36` (`J1 AS5600`), `0x40` (`INA219 #1`), `0x41` (`INA219 #2`), `0x44` (`INA219 #3`).
   * **`I2C1` (`GPIO4/5`, `100 kHz`):** `0x70` (`PCA9548A`), and stepping `ch0..ch4` finds `0x36` on ALL FIVE channels (`J2, J3, J4A, J4B, J6` `AS5600`s!).

#### Stage 3 — Hardware Cat-0 E-Stop Bench Test (Plug `4× TB6612`, Motors Still Unplugged)
1. Twist-release the Red Mushroom E-Stop (`NC` closed), send the firmware watchdog heartbeat (`GPIO2 = HIGH`), and press the Momentary Green Reset button.
2. Confirm a crisp relay click, `VM_MOTOR = 11.80 V`, `ESTOP_SENSE (GPIO34)` reads `~2.13 V` (`HIGH`), and all three `INA219` bus-voltage registers report `11.80 V ± 0.1 V` at `0 mA`.
3. **Slam the Red Mushroom E-Stop:** Confirm `VM_MOTOR` drops to `0.00 V` immediately (`< 10 ms`), `ESTOP_SENSE` drops to `0.00 V`, **and twisting the mushroom back out does NOT re-energize `VM_MOTOR`** until the Green Reset button is consciously pressed!

#### Stage 4 — MANDATORY Loaded IEC Cat-0 E-Stop Drop Test!
1. Connect all 7 motors (`J1`–`J6`, `P2_TSA`). With `TB_STBY` enabled at low PWM (`25%`), nudge each motor briefly to confirm direction signs match your joint definitions (swap the 2 motor leads on any reversed axis).
2. Strap a **`500 g` test payload** (e.g., a full `500 mL` water bottle) onto the K-DOCK flange and extend the arm horizontally to **`500 mm`** (`q_2 = 0°, q_3 = 0°, q_4 = 0°`).
3. Command a gentle upward lift on `J2`, then **SLAM THE RED MUSHROOM E-STOP MID-MOTION!**
4. **Mandatory Pass Criteria:**
   * `VM_MOTOR` drops to **`0.00 V`** (`0.0 W` actuator hold; logic rail stays live at `~3.2 W` so `AS5600` telemetry never blinks out!).
   * ALL FOUR gravity-bearing axes (`J2` Shoulder, `J3` Elbow, `J4` Wrist Pitch, `J5` Wrist Yaw) **lock passively with ZERO collapse**: tip sag measures **`≤ 0.5 mm`** from a gravity-seated lift (and stays **`< 8.6 mm`** even if slammed during a downward drive that flips all `2.0°` commercial worm flanks!).

---

## 7. Calibration & Commissioning

### 7.1 `AS5600` Magnet Alignment Health Check & Mechanical Zero Offsets

1. **Read `AS5600` Status (`0x0B`) & `AGC` (`0x1A`) on All 6 Encoders:**
   * Confirm **`MD = 1`** (magnet detected), **`ML = 0`** (not too weak/far), and **`MH = 0`** (not too strong/close), with **`AGC` between `60` and `180`** (`0–255` range). If `ML = 1`, shim the PCB `0.5 mm` closer to the magnet; if `MH = 1`, back it off `0.5 mm`.
2. **Record Canonical `q = [0°, 0°, 0°, 0°, 0°, 0°]` Offsets:**
   * Rest the arm horizontally straight forward along `+X` (`L1, L2, L3` collinear at `z = 115 mm` above carousel deck, `J1` centered forward, K-DOCK poka-yoke lug pointing straight down `-Y`/`-Z` reference). Use a spirit level or ruler height block from the desk to confirm `L1, L2, L3` are flat within `±1 mm`.
   * Read raw 12-bit counts (`0..4095`, `0.0879°/LSB`) from `J1, J2, J3, J4A, J4B, J6` and save as `zero_offset[0..5]` in ESP32 NVS flash.
   * Verify wrist differential recovery:
     * `q_4` (Wrist Pitch, up `+`) `= (q_A + q_B) / 2`
     * `q_5` (Wrist Yaw, left `+`) `= (q_A - q_B) / 2`
   * Rotate each axis gently by `+30°` and verify exact `±0.2°` tracking with zero wrap glitches.
3. **v1.4.0 1-Revolution `AS5600` Eccentricity LUT Calibration (`tb_set_as5600_eccentricity_cal`):**
   * Hand-glued diametric magnets with `0.2–0.4 mm` radial eccentricity induce a `±0.5°–1.0°` once-per-revolution sinusoidal error. Sweep each axis through 1 slow revolution (or use a dial indicator / known steps on `J6`), fit the first-harmonic amplitudes `(a_sin, a_cos)`, and store them via `tb_set_as5600_eccentricity_cal(ctrl, axis, a_sin, a_cos)` — this collapses `±1.0°` eccentricity **`> 10×` to `< 0.08°`** (`< 0.06 µm` optical focus error!).
4. **v1.4.0 ISO/TS 15066 Operating Profile Check (`collaborative` vs `workshop`):**
   * Firmware boots strictly in **`TB_MODE_COLLABORATIVE`** (`TCP ≤ 0.25 m/s`, `TSA ≤ 15.0 N`, `T1` `1.5 cm²` silicone pads, `≤ 500 g` desktop -> `10.67×` below ISO/TS 15066 transient hand limits).
   * To run `> 15 N` TSA gripping, `0.65 m/s` speed, or `T4`/cascaded workshop tools (nail gun, drill, heavy wrench), wire an **optical safety light curtain NC contact in series with the Cat-0 E-Stop chain (`SW1 → Light Curtain → K1`)** and explicitly switch to **`TB_MODE_WORKSHOP`** (`set_safety_mode("workshop", interlock_confirmed=True)`).

### 7.2 Barrett-WAM Non-Crossing Decoupling Matrix Verification (`M`, `M⁻¹`, `C`)

Because `J3` and `J4/J5` tendons roll non-crossing over coaxial `688ZZ` idlers (`r_i = 8.25 mm`, `r_c = 8.0 mm`, `R_2 = 64 mm`, `R_3 = 48 mm`, Desktop `R_w = 24 mm`), your ESP32 firmware runs the exact Desktop `4 × 4` Barrett-WAM kinematic (`θ_capstan = M · q`) and torque-decoupling (`τ_drive,eq = C · τ_q`) matrices:

```text
Desktop M (q -> capstan rad):               Desktop M⁻¹ (capstan -> q):
[ 8.00000  0.00000  0.00000  0.00000 ]      [  0.125000   0.000000  0.000000   0.000000 ]
[ 1.03125  6.00000  0.00000  0.00000 ]      [ -0.021484   0.166667  0.000000   0.000000 ]
[ 1.03125  1.03125  3.00000  3.00000 ]      [ -0.035583  -0.057292  0.166667   0.166667 ]
[ 1.03125  1.03125  3.00000 -3.00000 ]      [  0.000000   0.000000  0.166667  -0.166667 ]

Desktop Torque Decoupling C = D · M⁻ᵀ (exact joint-equivalent torque assist!):
  τ_J2,eq = τ_q2 - 0.171875·τ_q3 - 0.284668·τ_q4
  τ_J3,eq =        τ_q3          - 0.343750·τ_q4
  τ_A,eq  =                        0.5·τ_q4 + 0.5·τ_q5
  τ_B,eq  =                        0.5·τ_q4 - 0.5·τ_q5
```

* **Bench Verification Test:**
  1. Disable `J3, J4A, J4B` motion (worm-locked stationary) and jog ONLY `J2` up by **`+30.0°`**. Watch `J3 AS5600`: you MUST see `q_3` shift negatively by **`-5.16° ± 0.4°`** (`-30° × 8.25 / 48 = -5.156°`). If it shifts *positively*, your `J3` upper/lower tendons are accidentally crossed — fix immediately!
  2. Now enable full closed-loop Barrett-WAM decoupling (`arm.move_joints`) and command `q_2 = +30.0°, q_3 = 0.0°, q_4 = 0.0°`. Confirm `q_3` and `q_4` hold **`0.0° ± 0.2°`** smoothly throughout the move while `INA219 #1 (0x40)` stays well below `0.9 A`!

### 7.3 K-DOCK 24-Bin `R_id` (`R_ref = 22 kΩ`), `Mode-Sense` & Auto-Tool-Change Test

1. **Confirm `ADC1` Calibration:** Configure `ESP32` `ADC1` (`GPIO36 VP`, `GPIO39 VN`) with `ADC_ATTEN_DB_11` (`esp_adc_cal` eFuse two-point calibration; linear strictly up to `2.45 V`). All 24 E24 bins stay strictly inside **`[0.1675 V .. 2.3860 V] ≤ 2.40 V`** (zero ESP32 saturation, `+914 mV` open-circuit guard to `3.30 V`!).
2. **Verify `Mode-Sense` (`GPIO39 VN`, `74HC4053 LOW`):**
   * **Undocked (no tool):** reads **`3.25–3.30 V`** (`> 3.0 V`) → `KDOCK_12V_SW` stays **OFF**.
   * **Dock Passive Tool (`T1`–`T5`):** Pin 4 shorts to Pin 2 GND → reads **`0.000–0.010 V`** (`<< 0.2 V`) → `KDOCK_12V_SW` stays **OFF**, `74HC4053` stays **LOW**, firmware reads `R_id` on `GPIO36`.
   * **Optional Active Tool Bench Check:** Touch a `100 kΩ` resistor between Master Pin 4 and Pin 2 → reads **`1.650–1.653 V`** → firmware ramps `KDOCK_12V_SW` ON (`5 ms` soft-start), asserts `SR3 Q2 HIGH` (`74HC4053` switches Pins 3 & 4 to `PCA9548A ch5`), and scans `100 kHz` I2C (`V_OL ≤ 0.54 V << 0.99 V`!).
3. **Dock `T1`–`T5` & Verify Exact `R_id` Voltages (`R_ref = 22 kΩ` `1%`, `R_ON ≈ 120 Ω` typ):**
   * **`T1` (`Bin 01`, `1.2 kΩ`):** `~0.187 V` (`[0.168, 0.214] V`) • **`T2` (`Bin 02`, `1.8 kΩ`):** `~0.265 V` (`[0.245, 0.293] V`)
   * **`T3` (`Bin 03`, `2.4 kΩ`):** `~0.339 V` (`[0.319, 0.367] V`) • **`T4` (`Bin 04`, `3.3 kΩ`):** `~0.444 V` (`[0.423, 0.472] V`)
   * **`T5` (`Bin 05`, `4.3 kΩ`):** `~0.552 V` (`[0.531, 0.580] V`)
4. **Teach & Run the 5-Bay Cam Rack (`R_rack = 260 mm`):** Jog the arm to each bay (`q_2 ≈ 50.64°, q_3 ≈ -101.29°`), record the 5 bay coordinates, and run `atc.swap_tool(T1 -> T2 -> T3 -> T4 -> T5)`. Confirm `~3.5 s` per swap with smooth radial peel and zero wrist hesitation!

### 7.4 Forearm `P2_TSA_BOOSTER` Force & Stroke Calibration

1. **Zero Stroke & Hall Count:** Unwind the twin `0.50 mm` UHMWPE string until the `Ø5 mm` pushrod sits gently against its rear return stop (`L_0 = 90.0 mm`, `x = 0.0 mm`, `hall_revs = 0`).
2. **Verify Kinematic Stroke Law (`x(θ) = L_0 - √(L_0² - (θ · r_eff)²)` with `r_eff = 0.30 mm`):**
   * `x = 5.0 mm` → **`15.7` shaft revs** (`19.2°` helix)
   * `x = 10.0 mm` → **`21.9` shaft revs** (`27.3°` helix)
   * `x = 15.0 mm` (nominal full grip) → **`26.4` shaft revs** (`33.6°` helix, `~2.64 s` no-load / `2.85 s` @ `35 N`)
   * `x = 20.0 mm` (**HARD SOFTWARE STOP!**) → **`30.0` shaft revs** (`38.9°` max helix — never twist beyond `30` revs!).
3. **Calibrate Force Against `INA219 #3 (0x44)`:** With `J6` idle (`I_J6 = 0`), record no-load running current `I_0` (`~0.06 A`), then grip a luggage scale or kitchen scale between `T1` jaws and verify `tsa.set_force` at **`5 N, 20 N, 35 N, 50 N`** (operating current stays in `0.25–0.40 A`, direct `0.8 mA` reading!).

### 7.5 Optical Microscope Sub-50 nm Fine-Focus Commissioning

1. Dock **`T2`** (3-jaw ER drawbar collet relaxed wide open at `Ø58 mm`).
2. Position `J2–J5` coaxially over a compound microscope's fine-focus knob (`Ø8–55 mm`) with **`0.0 N`** insertion force — zero lateral bump to the optics!
3. **Enter Zero-Jitter Passive Worm Hold:** Command `I = 0 A` (**`0.0 W`**) to `J2, J3, J4, J5`. All four proximal worm gearboxes lock rock-solid — zero servo hum, zero cogging, zero thermal drift!
4. **Engage Active Drawbar Clamp:** Run `P2_TSA` to `8 N` pull (`~18 N` radial clamp on the `1.5 mm` Shore-60A EPDM liner → `0.26 N·m` slip threshold = `5.8×` over `0.045 N·m` knob drag, only `7.0 nm` elastic liner twist!).
5. **Verify Sub-50 nm Steps:** Send monotonic unidirectional `arm.micro_focus_step` pulses on local `L3 J6` (using a `5 µm` pre-approach overshoot whenever reversing Z direction to clear microscope gear backlash). Verify:
   * **`48.83 nm/step`** on a standard `200 µm/rev` fine-focus knob (**`24.41 nm/step`** on a `100 µm/rev` knob!)
   * Worst-case closed-loop error **`≤ 87.95 nm`** (`73.24 nm` quantization + `14.07 nm` full-reversal EPDM twist + `0.64 nm` paired-`625ZZ` parallel encoder wind-up) — **`5.68×` finer** than the `500 nm` ceiling and well inside a `40× / 0.65 NA` objective's `650 nm` half-depth-of-field!

---

## 8. Extensibility Guide — ₹55 Custom DIY Adapter in 15 Minutes & Scaling Blueprint

### 8.1 Build a Custom ₹55 Passive K-DOCK Adapter for ANY New Device in 15 Minutes

Need to manipulate a brand-new laboratory sensor, soldering iron, ultrasonic cleaner basket, camera gimbal, or custom agricultural tool? Because all magnets, dowel pins, and pogo pins live ONCE on the Robot Master Flange, **every new tool costs just ₹55 INR** (₹27 INR at 1,000-pc injection-molded volume!):

| Itemized Blank Plate Component (`52.0 g` Total) | Maker 100-pc Cost (₹) |
| :--- | --: |
| Printed Numakers PETG-HS Blank Plate + Retaining Bezel (`18 g` @ `₹780/kg`) | 14 |
| `3× Ø8.0 mm` Grade G25 AISI 52100 Chrome Steel Balls | 12 |
| `3× Ø22 × 2.5 mm` CRCA Mild-Steel Keeper Discs | 8 |
| 4-Pad Gold FR4 Target Strip + One `1%` E24 `R_id` Resistor | 11 |
| `3× M3` SS Bezel Screws + `3× M4` SS Backing Washers + Captive Nuts | 10 |
| **TOTAL CUSTOM K-DOCK ADAPTER PLATE** | **₹55 INR** (`≤ ₹60`) |

#### 15-Minute Custom Adapter Recipe
1. **Bolt Your Fixture to the Blank Plate (5 min):** Use the standardized front bolt pattern on the `Ø74 mm` blank plate — **`4× M3` on a `36.0 mm` square** OR **`3× M3` on a `44.0 mm` BCD** — plus the central **`Ø12.0 mm` bore** if you want the forearm `P2_TSA_BOOSTER` pushrod (`5–50 N`, `15 mm` stroke) to actuate your tool!
2. **Capture Balls & Keepers on the Master Jig (5 min):** Seat the `3× M4` backing washers + `3× Ø8 mm` balls, dry-dock onto your Master Flange, tighten the `3× M3` bezel screws, and drop in the `3×` CRCA keeper discs.
3. **Solder One `1%` E24 Resistor from Bins `06–24` (3 min):** Pick the next free bin below, solder that resistor between **Pin 3 & Pin 2 (GND)**, and short **Pin 4 (Mode-Sense) to Pin 2 (GND)** (passive tool).
   * *Want an **Active `12 V` + `I2C` Smart Tool** (like a camera, stepper, micro-pump, or `K-SPIN` continuous rotator)?* Solder a **`100 kΩ` `1%`** resistor between **Pin 4 & Pin 2** instead of a short, wire your tool's `12 V` power to **Pin 1 (`12V_SW`, `3 A` cont / `5 A` peak)**, and connect your I2C slave to **Pin 3 (`SDA`) & Pin 4 (`SCL`)**! The controller automatically sees `1.65 V`, cold-ramps `12 V` in `5 ms`, flips `74HC4053` HIGH onto `PCA9548A ch5`, and enumerates your tool over `100 kHz` I2C!
4. **Register the Tool Offset in BHMS-Compact v3 (2 min):** Add one JSON entry (`bin_id`, `tcp_offset_mm`, `mass_g`, `tsa_force_limit_N`) to your controller tool table and dock it in any open rack slot!

#### Complete Canonical 24-Bin E24 Passive Resistor ID Registry (`R_ref = 22.0 kΩ` `1%` to `3.3 V`)

Guaranteed **`≥ 24.94 mV` (`≥ 41.7 LSB` on `2.45 V / 12-bit` scale)** worst-case gap across ALL 23 adjacent pairs under both `±1%` resistor tolerance AND `R_ON ∈ [0, 300] Ω` on `3.3 V 74HC4053`, strictly `≤ 2.40 V` (`< 2.45 V` ESP32 `ADC1` linear ceiling) with `+914 mV` open-circuit guard!

| Bin | E24 `R_id` (`1%`) | Typ `V` (`120 Ω`) | Worst-Case Band `[V_min, V_max]` | Approx `ADC1` (`2.45 V` FS) | Assignment |
| :-: | --: | :-: | :-: | :-: | :--- |
| **`01`** | **`1.2 kΩ`** | `0.187 V` | `[0.168, 0.214] V` | `~312` | Reserved: **`T1_SOFT_GRIPPER_TRIGGER`** |
| **`02`** | **`1.8 kΩ`** | `0.265 V` | `[0.245, 0.293] V` | `~443` | Reserved: **`T2_COMPLIANT_ROTARY_DRIVER`** |
| **`03`** | **`2.4 kΩ`** | `0.339 V` | `[0.319, 0.367] V` | `~567` | Reserved: **`T3_TACTILE_STYLUS_PUSHER`** |
| **`04`** | **`3.3 kΩ`** | `0.444 V` | `[0.423, 0.472] V` | `~742` | Reserved: **`T4_HIGH_TORQUE_WRENCH_JAW`** |
| **`05`** | **`4.3 kΩ`** | `0.552 V` | `[0.531, 0.580] V` | `~923` | Reserved: **`T5_UNIVERSAL_BLANK_MOUNT` (Syringe Vac)** |
| `06` | `5.1 kΩ` | `0.633 V` | `[0.611, 0.661] V` | `~1058` | User Custom Tool #1 (e.g., Micropipette Cradle) |
| `07` | `6.2 kΩ` | `0.736 V` | `[0.714, 0.764] V` | `~1231` | User Custom Tool #2 (e.g., Soldering Iron Cradle) |
| `08` | `7.5 kΩ` | `0.849 V` | `[0.827, 0.876] V` | `~1419` | User Custom Tool #3 (e.g., Oscilloscope Probe Jig) |
| `09` | `9.1 kΩ` | `0.975 V` | `[0.952, 1.002] V` | `~1629` | User Custom Tool #4 |
| `10` | `11.0 kΩ` | `1.108 V` | `[1.085, 1.135] V` | `~1852` | User Custom Tool #5 |
| `11` | `13.0 kΩ` | `1.233 V` | `[1.210, 1.259] V` | `~2061` | User Custom Tool #6 |
| `12` | `15.0 kΩ` | `1.344 V` | `[1.322, 1.370] V` | `~2247` | User Custom Tool #7 |
| `13` | `18.0 kΩ` | `1.490 V` | `[1.469, 1.515] V` | `~2491` | User Custom Tool #8 |
| `14` | `20.0 kΩ` | `1.576 V` | `[1.555, 1.600] V` | `~2635` | User Custom Tool #9 |
| `15` | `22.0 kΩ` | `1.655 V` | `[1.634, 1.678] V` | `~2765` | User Custom Tool #10 |
| `16` | `24.0 kΩ` | `1.726 V` | `[1.705, 1.748] V` | `~2885` | User Custom Tool #11 |
| `17` | `27.0 kΩ` | `1.822 V` | `[1.802, 1.844] V` | `~3045` | User Custom Tool #12 |
| `18` | `30.0 kΩ` | `1.907 V` | `[1.888, 1.928] V` | `~3188` | User Custom Tool #13 |
| `19` | `33.0 kΩ` | `1.983 V` | `[1.964, 2.003] V` | `~3314` | User Custom Tool #14 |
| `20` | `36.0 kΩ` | `2.051 V` | `[2.033, 2.070] V` | `~3428` | User Custom Tool #15 |
| `21` | `43.0 kΩ` | `2.185 V` | `[2.168, 2.203] V` | `~3652` | User Custom Tool #16 |
| `22` | `47.0 kΩ` | `2.250 V` | `[2.233, 2.267] V` | `~3760` | User Custom Tool #17 |
| `23` | `51.0 kΩ` | `2.307 V` | `[2.292, 2.323] V` | `~3856` | User Custom Tool #18 |
| `24` | `56.0 kΩ` | `2.371 V` | `[2.356, 2.386] V` | `~3962` | User Custom Tool #19 (`+914 mV` below `3.30 V` open!) |

---

### 8.2 Scaling Blueprint: Stack the Exact Same `P1`–`P6` Primitives (From `₹3,550` 1-DOF to `3.0 kg` Industrial!)

Because TendoBrick v1.3.1 is a true **modular primitive grammar** (with `4` parallel lateral tendon tracks already built into `P3_JOINT_CONDYLE`, an unused 8th H-bridge channel on `TB6612 #4`, an unused `ch6` on `PCA9548A`, and BHMS-Compact v3 Channel 2 multi-drop controller sync), you NEVER throw away your hardware when your requirements grow:

| Configuration | Primitive Stack | Reach / Moving Mass | Rated Payload (Max Cont. Static) | Est. Indian BOM | Key Upgrade Notes |
| :--- | :--- | :---: | :---: | --: | :--- |
| **`1_DOF_SPINDLE`** | `1× P1-W40` + `1× P3` + `P4_60` + `P5` + `P6` + `T2` | `90 mm` / `128 g` | `0.882 N·m` cont (`1.764` @ 1 A) | **₹3,550** | Infinite-turn `48.83 nm/step` microscope Z-stage or rotary test bench (`0 W` worm hold) |
| **`3_DOF_PLANAR`** | `2× P1-W23` + `1× P1-S` + `P2` + `3× P3` + `2× P4_175` + `P4_60` + `P5` + `P6` | `500 mm` / `400 g` | **500 g** (`865 g` max static) | **₹7,150** | PCB probing, switch/breaker panel automation, planar lab dispensing |
| **`3_DOF_DELTA_BONUS`** | `3× P1-W40` @ `120°` + `3× (P3 + P4_115 + Twin P4_175)` + `P5` + `P6` | `Ø320 mm` / `255 g`/limb | **1,200 g** | **₹8,550** | Self-locking parallel high-speed pick-and-place / heavy dispensing |
| **`6_DOF_UNIVERSAL_DESKTOP`** *(This Guide)* | `2× W23` + `2× W40` + `1× S` + `1× J6` + `P2` + `P3–P6` + `T1–T5` | `500 mm` / `520 g` | **500 g** (`795 g` static; `1,529 g` @ 1 A) | **₹9,943** | Canonical universal desktop standard (`98` verified everyday/lab devices!) |
| **`7_DOF_REDUNDANT`** | **`6_DOF_DESKTOP`** + Mid-Humerus `J3_roll` (`1×` local `N20` + `1× AS5600` + `2× 6802ZZ` + `6061` Al stub; splits `L1` into `115 + 60 + 30 mm`) | `530 mm` / `568 g` | **500 g** (`J2 SF = 1.302×`; `740 g` static) | **₹10,563** (`+₹620`!) | Drops right onto existing free `TB6612 #4 Aux Ch 8` (`VM4` PTC) + free `J3 PCA9548A ch6`! Nullspace obstacle avoidance around fume-hood sashes! |
| **Single-Limb `k = 2..4` Pod Stack** | Add `1..3` extra **`P1-W23`** pods (`₹895`/pod) onto the existing 4 lateral grooves of `J2`/`J3`! | `500 mm` / `520 g` | **`k=2`: 1,455 g** (`1,896 g`) • **`k=3`: 2,336 g** (`2,997 g`) • **`k=4`: 3,217 g** (`4,098 g`) | `+₹895` / pod | **Super-linear payload scaling!** Adding base pods adds **0 g** to distal self-weight (`k=4` delivers `5.155×` payload of `k=1`!) |
| **`2X_PARALLEL_INDUSTRIAL_3KG`** | Twin parallel limbs (`2× [J2-L1-J3-L2]`) + **EXACTLY `13` Worm Pods** (`2× J1 W40`, `4× J2 W23`, `4× J3 W23`, **STRICTLY `2× J4/J5 W23`** on `R_w=28 mm` [`4.410 N·m`], `1× J6 W40`) + `2× P6` synced on BHMS Ch 2 + **`P5_KDOCK_INDUSTRIAL`** (`240 N` + `15 N·m` bayonet) + **`₹420 T4` Preloaded Recoil Cartridge** | `500 mm` (and **`510 mm`** @ `100 mm` wrist offset!) / **`842 g`** | **3,000 g (3.0 kg) RATED** (`J2 SF = 1.255×` uncoupled / **`1.462×`** B-WAM @ `510 mm`! `3,954 g` max static) | **₹22,850** | Handles all `16` heavy industrial devices: **`1.5 kg` cordless nail gun** (`F_pre = 40 N`, `k_c = 1,000 N/m`, `c_c = 50 N·s/m` → `2.11 mm` slide, `54.9 N` peak [`5.72×` cut], `≤ 225 ms` settle), **`1.4 kg` power drill**, and **`12–24 N·m` M8–M16 wrenching** — 100% self-locking across all 6 axes! |

---

## 9. Workshop Quick-Reference Troubleshooting Matrix

| Symptom | Most Likely Root Cause | Exact 2-Minute Fix |
| :--- | :--- | :--- |
| **`I2C0` scan hangs or misses `INA219`/`AS5600`** | `INA219` address bridges not set (`0x40/41/44`), OR `VCC` accidentally wired to `5 V`, OR swapped `GPIO21/22` | Verify `3.30 V` on `I2C0` idle; check `A0` bridged on `#2 (0x41)` and `A1` bridged on `#3 (0x44)` |
| **Distal `AS5600` (`ch0..ch4`) reads `0` or glitches when `TSA`/`J6` runs** | `I2C1` pair routed alongside motor power wires, or missing `100 nF` EMI caps across `N20` terminals | Move `I2C1` shielded pair to opposite CFRP truss chord; solder `100 nF` caps directly across both `N20` motor cans & snap on ferrites |
| **`AS5600` reports `ML = 1` or `MH = 1`** | Wrong magnet type (axial instead of **diametric**) OR magnet-to-IC gap outside `0.5–2.0 mm` | Verify magnet flips sideways near another magnet (diametric!); adjust PCB standoffs until `AGC ∈ [60, 180]` |
| **Tendon goes slack after first day of use** | Skipped 24-hour `170 N` deadweight pre-stretch OR figure-8 knot not fully seated before tensioning | Re-tension M3 wedge-turnbuckle using `Phyphox` pluck frequency table (Section 5.4) and lock DIN 127 M3 spring washer |
| **Jogging `J2` up makes `J3` move UP instead of DOWN** | `J3` upper and lower tendons accidentally X-crossed inside `L1`! | Unhook `J3` distal ends and re-route strictly same-side (`+r_i` top-to-top, `-r_i` bottom-to-bottom — Section 5.2!) |
| **K-DOCK `R_id` reads `3.30 V` when tool is docked OR bin mis-reads** | `74HC4053` `S1/S2` stuck HIGH, missing `R_ref = 22 kΩ`, OR `CD4053B` accidentally bought instead of `74HC4053` | Confirm `KDOCK_I2C_MODE_SEL = 0.00 V` at boot, `Pin 4 Mode-Sense = 0.00 V` on passive tool, and chip silkscreen reads **`74HC4053`** |
| **Safety relay clicks ON then immediately drops OFF** | `GPIO2` (`SAFETY_WDT_EN`) watchdog not held HIGH, E-stop mushroom still latched, or Green Reset latch wire open | Release mushroom (twist clockwise), verify firmware asserts `GPIO2 = 3.3 V`, then press Green Reset; check `1N4007` diode polarity across coil! |
| **K-DOCK tool rocks slightly on Master Flange** | Pot magnets flush/protruding past `0.20 mm` air gap and touching steel keepers! | Re-seat `3× Ø20 × 7 mm` pot magnets using `0.20 mm` feeler gauge (2× `80 GSM` paper sheets) so ONLY the 3 chrome balls contact the 6 dowel pins! |
