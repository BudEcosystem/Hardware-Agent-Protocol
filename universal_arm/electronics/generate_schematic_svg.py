#!/usr/bin/env python3
"""
TendoBrick v1.3.1 Publication-Quality Electronics Schematic Diagram Generator
=============================================================================
Generates both crisp vector `schematic_diagram.svg` and high-DPI rasterized
`schematic_diagram.png` from a single deterministic coordinate layout covering:
  - Power Stage & IEC 60204-1 Stop Cat-0 Hardware E-Stop Safety Chain
  - 7-Wire J1 Hollow Turret (21.6% Fill), 13-Cond J2/L2 Loom, 4-Wire J6 Barrel (29.4% Fill)
  - ESP32-WROOM-32 38-Pin Exact Pinout (17 Safe Outputs + 4 ADC1 Inputs, ZERO Conflicts)
  - 3x Daisy-Chained 3.3 V SN74HC595N Shift Registers (24 Latched Outputs, Boot-Safe OFF)
  - 3x High-Side 3.3 V INA219 (I2C0: 0x40, 0x41, 0x44) + 4x TB6612FNG + 1.1 A PTCs
  - Distal J3 Junction Board (AMS1117-3.3, PCA9548A 0x70, 5x AS5600, A3144E Hall)
  - K-DOCK Cold-Switched 4-Pin Bus (IRF9540N/2N2222, SMBJ15A, 3.3 V 74HC4053, 24-Bin E24 R_id)
"""

from __future__ import annotations

from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch

OUT_DIR = Path(__file__).resolve().parent
SVG_PATH = OUT_DIR / "schematic_diagram.svg"
PNG_PATH = OUT_DIR / "schematic_diagram.png"

# Color palette (clean technical blueprint / publication style)
C_BG       = "#F8FAFC"
C_NAVY     = "#0F172A"
C_SLATE    = "#334155"
C_MUTED    = "#64748B"
C_PWR_RED  = "#DC2626"   # 11.8V / VM_MOTOR / E-stop
C_PWR_ORG  = "#EA580C"   # 5V_LOGIC
C_PWR_AMB  = "#D97706"   # 3.3V logic rails
C_I2C0     = "#2563EB"   # I2C0 400kHz blue
C_I2C1     = "#0891B2"   # I2C1 100kHz cyan
C_PWM      = "#7C3AED"   # LEDC PWM purple
C_SR       = "#059669"   # 74HC595 shift reg green
C_ADC      = "#DB2777"   # ADC1 analog magenta
C_SAFE_BG  = "#FEF2F2"
C_MCU_BG   = "#EFF6FF"
C_DRV_BG   = "#F5F3FF"
C_DIST_BG  = "#ECFEFF"
C_HARN_BG  = "#FFFBEB"


def rbox(ax, x, y, w, h, fc="white", ec=C_SLATE, lw=1.2, rad=0.6, ls="-", zorder=2):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.15,rounding_size={rad}",
        facecolor=fc, edgecolor=ec, linewidth=lw, linestyle=ls, zorder=zorder
    )
    ax.add_patch(patch)
    return patch


def ic_box(ax, x, y, w, h, title, lines=None, header_fc=C_NAVY, body_fc="#FFFFFF",
           ec=C_SLATE, title_fs=7.6, body_fs=6.4, header_h=3.2, zorder=3):
    # Outer container
    rbox(ax, x, y, w, h, fc=body_fc, ec=ec, lw=1.2, rad=0.45, zorder=zorder)
    # Header bar
    hdr = FancyBboxPatch(
        (x, y + h - header_h), w, header_h,
        boxstyle="round,pad=0.15,rounding_size=0.45",
        facecolor=header_fc, edgecolor=ec, linewidth=1.0, zorder=zorder + 1
    )
    ax.add_patch(hdr)
    ax.text(
        x + w / 2.0, y + h - header_h / 2.0, title,
        color="white", fontsize=title_fs, fontweight="bold",
        ha="center", va="center", zorder=zorder + 2, family="DejaVu Sans"
    )
    if lines:
        n = len(lines)
        usable = h - header_h - 0.8
        step = usable / max(n, 1)
        top_y = y + h - header_h - 0.4 - step / 2.0
        for idx, item in enumerate(lines):
            if isinstance(item, tuple):
                txt, col, weight = item
            else:
                txt, col, weight = item, C_NAVY, "normal"
            ax.text(
                x + 0.8, top_y - idx * step, txt,
                color=col, fontsize=body_fs, fontweight=weight,
                ha="left", va="center", zorder=zorder + 2, family="DejaVu Sans Mono"
            )


def arrow(ax, x1, y1, x2, y2, color=C_SLATE, lw=1.4, style="-|>", ls="-", rad=0.0, zorder=4):
    conn = f"arc3,rad={rad}" if rad != 0.0 else "arc3,rad=0"
    a = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle=style, mutation_scale=9.5,
        color=color, linewidth=lw, linestyle=ls,
        connectionstyle=conn, zorder=zorder
    )
    ax.add_patch(a)


def wire(ax, pts, color=C_SLATE, lw=1.4, ls="-", zorder=4):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    ax.plot(xs, ys, color=color, linewidth=lw, linestyle=ls, solid_capstyle="round", zorder=zorder)


def pill(ax, x, y, text, fc="#FFFFFF", ec=C_SLATE, tc=C_NAVY, fs=6.2, ha="center", zorder=5):
    ax.text(
        x, y, text, color=tc, fontsize=fs, fontweight="bold",
        ha=ha, va="center", family="DejaVu Sans",
        bbox=dict(boxstyle="round,pad=0.28", facecolor=fc, edgecolor=ec, linewidth=0.9),
        zorder=zorder
    )


def build_diagram():
    fig, ax = plt.subplots(figsize=(24, 15), dpi=180)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_BG)
    ax.set_xlim(0, 240)
    ax.set_ylim(-0.6, 150)
    ax.axis("off")

    # =========================================================================
    # HEADER BANNER
    # =========================================================================
    rbox(ax, 1.5, 141.5, 237.0, 7.2, fc=C_NAVY, ec=C_NAVY, lw=1.5, rad=0.8, zorder=2)
    ax.text(
        4.0, 146.3,
        "TENDOBRICK v1.3.1 — COMPLETE ELECTRONICS, SAFETY & HARNESS SCHEMATIC ARCHITECTURE",
        color="white", fontsize=14.0, fontweight="bold", ha="left", va="center", family="DejaVu Sans"
    )
    ax.text(
        4.0, 143.3,
        "Canonical 6-DOF Sub-₹10,000 INR Standard (₹9,943 BOM, 42 Lines)  |  IEC 60204-1 Cat-0 E-Stop  |  17 Safe Out + 4 ADC1 ESP32  |  Strictly 3.3 V Logic Rails  |  Zero LM358 / Zero CD4053B",
        color="#CBD5E1", fontsize=8.4, ha="left", va="center", family="DejaVu Sans"
    )
    pill(ax, 224.5, 145.1, "REV 1.3.1-R4B\nKiCad 8 Matched", fc="#1E293B", ec="#38BDF8", tc="#38BDF8", fs=7.5)

    # =========================================================================
    # ZONE 1 (TOP LEFT): POWER STAGE & IEC 60204-1 CAT-0 SAFETY CHAIN
    # =========================================================================
    rbox(ax, 1.5, 95.0, 81.5, 44.8, fc=C_SAFE_BG, ec=C_PWR_RED, lw=1.4, rad=0.8, ls="--", zorder=1)
    ax.text(3.2, 138.0, "1. POWER STAGE & IEC 60204-1 STOP CAT-0 SAFETY CHAIN (BASE PEDESTAL)",
            color=C_PWR_RED, fontsize=8.4, fontweight="bold", ha="left", va="center")

    ic_box(ax, 3.2, 121.0, 18.0, 14.2, "PS1: 12V 5A SMPS",
           ["60 W Metal Body", "Trimmed: 11.8 V", "+1.7V < TB6612", "13.5V Max Rail", "GND Star Base"],
           header_fc=C_PWR_RED, ec=C_PWR_RED, body_fs=6.0)

    ic_box(ax, 24.5, 125.0, 12.0, 10.2, "F1: 5A Fuse",
           ["Inline Blade", "11.8V_FUSED", "Main Feeder"],
           header_fc=C_PWR_RED, ec=C_PWR_RED, body_fs=6.0)

    ic_box(ax, 40.5, 122.0, 21.0, 13.2, "K1: SRD-12VDC-SL-C",
           ["12V 10A Safety Relay", "NO Power Contact", "Cutoff <= 10 ms", "D1: 1N4007 Flyback"],
           header_fc="#991B1B", ec=C_PWR_RED, body_fs=6.0)

    ic_box(ax, 64.8, 120.5, 16.5, 14.7, "VM_MOTOR Bus",
           ["11.8 V Switched", "D2: SMBJ12A TVS", "C1,C2: 2x1000uF", "R2/R3: 100k/22k", "-> 2.13V GPIO34"],
           header_fc=C_PWR_RED, ec=C_PWR_RED, body_fs=5.9)

    # Safety interlock chain (middle row)
    ic_box(ax, 3.2, 106.5, 22.0, 11.2, "SW1: XB2-ES542 E-Stop",
           ["22mm Red Mushroom NC", "IEC 60204-1 Cat-0", "0 W Worm Hold (4 Axes)"],
           header_fc="#B91C1C", ec=C_PWR_RED, body_fs=5.9)

    ic_box(ax, 28.5, 106.5, 16.5, 11.2, "SW2: Reset PB",
           ["Momentary Green", "Manual Latch Ack", "No Auto-Restart"],
           header_fc="#15803D", ec="#15803D", body_fs=5.9)

    ic_box(ax, 48.2, 106.5, 33.1, 11.2, "Q1: IRLZ44N Watchdog MOSFET",
           ["Gate <- GPIO2 (SAFETY_WDT_EN)", "R1: 10kOhm PD -> Boot-Safe OFF!", "150 ms Deadman Timeout -> Relay Open"],
           header_fc="#991B1B", ec=C_PWR_RED, body_fs=5.9)

    # Always-on logic power (bottom row of Zone 1)
    ic_box(ax, 3.2, 96.3, 35.0, 8.2, "U21: LM2596 3A Buck (ALWAYS-ON PRE-RELAY)",
           ["+11.8V_FUSED -> +5V_LOGIC (Telemetry LIVE in E-Stop!)", "Feeds ESP32 VIN & Distal J2 5V Feeder ONLY"],
           header_fc=C_PWR_ORG, ec=C_PWR_ORG, body_fs=5.9, header_h=2.7)

    ic_box(ax, 41.5, 96.3, 39.8, 8.2, "U22: AMS1117-3.3 (+3V3_CAROUSEL RAIL)",
           ["ESP32 Onboard 3.3V -> 3xINA219, 3x74HC595, 4xTB6612 VCC,", "J1 AS5600 (~30 mA draw). ZERO 5V I2C or V_IH Contention!"],
           header_fc=C_PWR_AMB, ec=C_PWR_AMB, body_fs=5.9, header_h=2.7)

    # Zone 1 Arrows (zero overlap behind boxes)
    arrow(ax, 21.2, 130.0, 24.5, 130.0, C_PWR_RED, 2.0)
    arrow(ax, 36.5, 130.0, 40.5, 130.0, C_PWR_RED, 2.0)
    arrow(ax, 61.5, 128.8, 64.8, 128.8, C_PWR_RED, 2.2)
    arrow(ax, 25.2, 112.1, 28.5, 112.1, C_PWR_RED, 1.6)
    arrow(ax, 45.0, 112.1, 48.2, 112.1, C_PWR_RED, 1.6)
    arrow(ax, 54.0, 117.7, 54.0, 122.0, C_PWR_RED, 1.6)
    # Tap +11.8V_FUSED down to SW1 (NC E-Stop) cleanly along gap y=119.5
    wire(ax, [(30.5, 125.0), (30.5, 119.5), (14.2, 119.5)], C_PWR_RED, 1.5)
    arrow(ax, 14.2, 119.5, 14.2, 117.7, C_PWR_RED, 1.5)
    # Tap +11.8V_FUSED pre-relay through clear gap x=26.85 (between SW1 25.2 & SW2 28.5) to always-on LM2596
    wire(ax, [(26.85, 119.5), (26.85, 105.6), (20.7, 105.6)], C_PWR_ORG, 1.6)
    arrow(ax, 20.7, 105.6, 20.7, 104.5, C_PWR_ORG, 1.6)
    arrow(ax, 38.2, 100.4, 41.5, 100.4, C_PWR_ORG, 1.8)

    # =========================================================================
    # HARNESS BANNER 1: 7-WIRE J1 HOLLOW TURRET
    # =========================================================================
    rbox(ax, 1.5, 84.8, 81.5, 8.8, fc=C_HARN_BG, ec=C_PWR_AMB, lw=1.4, rad=0.6, zorder=2)
    ax.text(3.2, 91.6, "J1: 7-WIRE HOLLOW TURRET SPIRAL LOOP  (6061-T6 Al Ø15 OD / Ø11 ID, 2x 6002ZZ, 20.52 mm² = 21.6% < 35% Fill)",
            color="#92400E", fontsize=7.0, fontweight="bold", ha="left", va="center")
    ax.text(3.2, 87.6, "1: VM_MOTOR(16AWG)  |  2: +5V_LOGIC(20AWG)  |  3: GND(16AWG)  |  4: ESTOP_SENSE(24AWG)  |  5: WATCHDOG(24AWG)  |  6-7: J1_M+/M-(2x20AWG)",
            color=C_NAVY, fontsize=6.0, ha="left", va="center", family="DejaVu Sans Mono")

    # =========================================================================
    # ZONE 2 (BOTTOM LEFT): ESP32-WROOM-32 & 3x SN74HC595N SHIFT REGISTERS
    # =========================================================================
    rbox(ax, 1.5, 2.0, 81.5, 81.2, fc=C_MCU_BG, ec=C_I2C0, lw=1.4, rad=0.8, ls="--", zorder=1)
    ax.text(3.2, 81.2, "2. P6_CONTROLLER_CORE: ESP32-WROOM-32 & 3x 3.3V SN74HC595N (CAROUSEL REAR SADDLE)",
            color=C_I2C0, fontsize=8.2, fontweight="bold", ha="left", va="center")

    esp_lines = [
        ("--- 8x LEDC PWM OUTPUTS ---", C_PWM, "bold"),
        ("P15 GPIO13 -> PWM_J2  (TB1 A)", C_PWM, "normal"),
        ("P12 GPIO14 -> PWM_J3  (TB1 B)", C_PWM, "normal"),
        ("P27 GPIO16 -> PWM_J4A (TB2 A)", C_PWM, "normal"),
        ("P28 GPIO17 -> PWM_J4B (TB2 B)", C_PWM, "normal"),
        ("P30 GPIO18 -> PWM_TSA (TB3 A)", C_PWM, "normal"),
        ("P31 GPIO19 -> PWM_J6  (TB3 B)", C_PWM, "normal"),
        ("P37 GPIO23 -> PWM_J1  (TB4 A)", C_PWM, "normal"),
        ("P09 GPIO25 -> PWM_AUX (TB4 B)", C_PWM, "normal"),
        ("--- 4x 74HC595 SPI/LATCH ---", C_SR, "bold"),
        ("P10 GPIO26 -> SR_SER   (Data)", C_SR, "normal"),
        ("P11 GPIO27 -> SR_SRCLK (Clk)", C_SR, "normal"),
        ("P07 GPIO32 -> SR_RCLK  (Lat)", C_SR, "normal"),
        ("P08 GPIO33 -> SR_nOE  (10kPU)", C_SR, "normal"),
        ("--- 4x DUAL HW I2C (3.3V) ---", C_I2C0, "bold"),
        ("P33/36 GPIO21/22: I2C0 400kHz", C_I2C0, "normal"),
        ("P26/29 GPIO4/5  : I2C1 100kHz", C_I2C1, "normal"),
        ("--- 1x SAFETY WATCHDOG ---", C_PWR_RED, "bold"),
        ("P24 GPIO2  -> SAFETY_WDT_EN", C_PWR_RED, "bold"),
        ("--- 4x ADC1 INPUT-ONLY ---", C_ADC, "bold"),
        ("P05 GPIO34 <- ESTOP_SENSE", C_ADC, "normal"),
        ("P06 GPIO35 <- TSA_HALL (3.3V)", C_ADC, "normal"),
        ("P03 GPIO36 <- KDOCK_RID_ADC", C_ADC, "normal"),
        ("P04 GPIO39 <- KDOCK_MODE_ADC", C_ADC, "normal"),
    ]
    ic_box(ax, 3.2, 11.2, 40.2, 68.0, "U1: ESP32-WROOM-32 (38-Pin DevKit)",
           esp_lines, header_fc=C_I2C0, ec=C_I2C0, body_fs=5.95, header_h=3.4)

    rbox(ax, 3.2, 3.4, 40.2, 6.4, fc="#DBEAFE", ec=C_I2C0, lw=1.0, rad=0.4, zorder=3)
    ax.text(4.2, 7.8, "Pin Budget: 17/18 Safe Out + 4/4 ADC1 = 21 Used", color=C_NAVY, fontsize=6.4, fontweight="bold")
    ax.text(4.2, 5.1, "Spare: GPIO15 (P23) | ZERO Forbidden (0,1,3,6-11,12)", color="#1E40AF", fontsize=6.1, family="DejaVu Sans Mono")

    # 3x SN74HC595N
    ic_box(ax, 48.0, 56.8, 33.2, 22.4, "U2: SN74HC595N #1 (3.3V, TB1/TB2 Dir)",
           ["SER <- GPIO26 | SRCLK/RCLK/nOE",
            "Q0(15): J2_AIN1    Q1(1): J2_AIN2",
            "Q2(2) : J3_BIN1    Q3(3): J3_BIN2",
            "Q4(4) : J4A_AIN1   Q5(5): J4A_AIN2",
            "Q6(6) : J4B_BIN1   Q7(7): J4B_BIN2",
            "QH'(9) -----> U3 SER (Pin 14)"],
           header_fc=C_SR, ec=C_SR, body_fs=5.9, header_h=3.2)

    ic_box(ax, 48.0, 32.0, 33.2, 22.4, "U3: SN74HC595N #2 (3.3V, TB3/TB4 Dir)",
           ["SER <- U2 QH' | SRCLK/RCLK/nOE",
            "Q0(15): TSA_AIN1   Q1(1): TSA_AIN2",
            "Q2(2) : J6_BIN1    Q3(3): J6_BIN2",
            "Q4(4) : J1_AIN1    Q5(5): J1_AIN2",
            "Q6(6) : AUX_BIN1   Q7(7): AUX_BIN2",
            "QH'(9) -----> U4 SER (Pin 14)"],
           header_fc=C_SR, ec=C_SR, body_fs=5.9, header_h=3.2)

    ic_box(ax, 48.0, 3.4, 33.2, 26.2, "U4: SN74HC595N #3 (3.3V, System Enables)",
           ["SER <- U3 QH' | /OE 10kPU -> Hi-Z!",
            "Q0(15): TB_STBY        (10kOhm PD)",
            "Q1(1) : KDOCK_12V_EN   (10kOhm PD)",
            "Q2(2) : KDOCK_I2C_SEL  (10kOhm PD!)",
            "Q3(3) : T3_TOUCH_EN    (10kOhm PD)",
            "Q4(4) : LED_R (330R)   Q5(5): LED_G",
            "Q6(6) : AUX_EN         Q7(7): SPARE"],
           header_fc="#047857", ec=C_SR, body_fs=5.9, header_h=3.2)

    # Shift register shared bus rail (SER -> U2, SRCLK/RCLK/nOE -> U2, U3, U4)
    wire(ax, [(43.4, 43.0), (45.7, 43.0), (45.7, 68.0)], C_SR, 1.5)
    wire(ax, [(45.7, 43.0), (45.7, 16.5)], C_SR, 1.5)
    arrow(ax, 45.7, 68.0, 48.0, 68.0, C_SR, 1.5)
    arrow(ax, 45.7, 43.0, 48.0, 43.0, C_SR, 1.5)
    arrow(ax, 45.7, 16.5, 48.0, 16.5, C_SR, 1.5)
    arrow(ax, 64.6, 56.8, 64.6, 54.4, C_SR, 1.8)
    arrow(ax, 64.6, 32.0, 64.6, 29.6, C_SR, 1.8)

    # =========================================================================
    # ZONE 3 (CENTER): 3x HIGH-SIDE INA219 + 4x TB6612FNG + PTCs + MOTORS
    # =========================================================================
    rbox(ax, 85.0, 2.0, 72.5, 137.8, fc=C_DRV_BG, ec=C_PWM, lw=1.4, rad=0.8, ls="--", zorder=1)
    ax.text(86.8, 138.0, "3. HIGH-SIDE INA219 (I2C0 400kHz) + 4x TB6612FNG (3.3V VCC) + 1.1A PTCs",
            color=C_PWM, fontsize=8.2, fontweight="bold", ha="left", va="center")

    # VM_MOTOR vertical distribution bus bar inside Zone 3 (clean margin inside dashed box)
    wire(ax, [(81.3, 128.8), (88.4, 128.8), (88.4, 28.5)], C_PWR_RED, 2.4)
    pill(ax, 92.8, 134.0, "VM_MOTOR 11.8V", fc="#FEE2E2", ec=C_PWR_RED, tc=C_PWR_RED, fs=5.7)
    wire(ax, [(88.4, 128.8), (88.4, 132.5)], C_PWR_RED, 1.6)

    lanes = [
        # (y_bot, ina_title, ina_lines, tb_title, tb_lines, prot_txt, m_a, m_b, has_ina)
        (106.5, "U5: INA219 #1", ["I2C0: 0x40", "VCC = 3.3V", "0.1R Shunt", "VM_M -> VM1"],
         "U8: TB6612 #1", ["VM1 | VCC=3.3V", "PWMA: GPIO13", "PWMB: GPIO14", "Dir: SR1 Q0-3", "STBY: SR3 Q0"],
         "2x 1.1A PTC\n(F2, F3)", "M1: J2 Shoulder\nJGY-370 W23 23RPM\n(<=1.0A Clamp)", "M2: J3 Elbow\nJGY-370 W23 23RPM\n(<=1.0A Clamp)", True),
        (76.5, "U6: INA219 #2", ["I2C0: 0x41", "VCC = 3.3V", "0.1R Shunt", "VM_M -> VM2"],
         "U9: TB6612 #2", ["VM2 | VCC=3.3V", "PWMA: GPIO16", "PWMB: GPIO17", "Dir: SR1 Q4-7", "STBY: SR3 Q0"],
         "2x 1.1A PTC\n(F4, F5)", "M3: J4A Wrist\nJGY-370 W40 40RPM\n(<=1.0A Clamp)", "M4: J4B Wrist\nJGY-370 W40 40RPM\n(<=1.0A Clamp)", True),
        (46.5, "U7: INA219 #3", ["I2C0: 0x44", "VCC = 3.3V", "0.1R Shunt", "VM_M -> VM3"],
         "U10: TB6612 #3", ["VM3 | VCC=3.3V", "PWMA: GPIO18", "PWMB: GPIO19", "Dir: SR2 Q0-3", "STBY: SR3 Q0"],
         "FB1/FB2 +\n2x 100nF EMI", "M5: Forearm TSA\nN20 600RPM (10g)\n(Direct Force Read)", "M6: Local L3 J6\nN20 60RPM (10g)\n(0.0 N.m Bowden!)", True),
        (16.5, "F6: 1.1A PTC", ["VM4: NO SHUNT!", "Back-EMF Clamp", "|V-ke*w|<=0.8R", "VM_M -> VM4"],
         "U11: TB6612 #4", ["VM4 | VCC=3.3V", "PWMA: GPIO23", "PWMB: GPIO25", "Dir: SR2 Q4-7", "STBY: SR3 Q0"],
         "Turret Wire\n(2x 20AWG)", "M7: J1 Base Yaw\nMTR-QC6224 60RPM\n(In Pedestal)", "AUX: 7th-DOF\nOptional Humeral\nRoll Channel 8", False),
    ]

    for (yb, ititle, ilines, ttitle, tlines, ptxt, ma, mb, has_ina) in lanes:
        ym = yb + 12.0
        # Branch from VM_MOTOR bus
        arrow(ax, 88.4, ym, 90.8, ym, C_PWR_RED, 1.8)
        ic_box(ax, 90.8, yb + 3.5, 16.5, 17.0, ititle, ilines,
               header_fc=C_I2C0 if has_ina else "#B45309", ec=C_I2C0 if has_ina else "#B45309",
               body_fc="#EFF6FF" if has_ina else "#FEF3C7", body_fs=5.8, header_h=3.1)
        arrow(ax, 107.3, ym, 110.5, ym, C_PWR_RED, 1.8)
        ic_box(ax, 110.5, yb + 1.5, 19.2, 21.0, ttitle, tlines,
               header_fc=C_PWM, ec=C_PWM, body_fs=5.8, header_h=3.1)
        # Protection pill
        pill(ax, 134.8, ym, ptxt, fc="#FEF9C3", ec="#CA8A04", tc="#854D0E", fs=5.4)
        wire(ax, [(129.7, yb + 17.5), (134.8, yb + 17.5), (134.8, yb + 15.2)], C_SLATE, 1.2)
        wire(ax, [(129.7, yb + 6.5), (134.8, yb + 6.5), (134.8, yb + 8.8)], C_SLATE, 1.2)
        arrow(ax, 138.6, yb + 17.5, 141.0, yb + 17.5, C_SLATE, 1.3)
        arrow(ax, 138.6, yb + 6.5, 141.0, yb + 6.5, C_SLATE, 1.3)
        # Motor boxes
        rbox(ax, 141.0, yb + 12.8, 15.2, 10.0, fc="#FFFFFF", ec=C_SLATE, lw=1.0, rad=0.4, zorder=3)
        ax.text(148.6, yb + 17.8, ma, color=C_NAVY, fontsize=5.6, ha="center", va="center", fontweight="bold")
        rbox(ax, 141.0, yb + 1.2, 15.2, 10.0, fc="#FFFFFF", ec=C_SLATE, lw=1.0, rad=0.4, zorder=3)
        ax.text(148.6, yb + 6.2, mb, color=C_NAVY, fontsize=5.6, ha="center", va="center", fontweight="bold")

    # Base I2C0 Bus Footer & J1 AS5600
    rbox(ax, 86.8, 3.4, 69.4, 11.2, fc="#DBEAFE", ec=C_I2C0, lw=1.2, rad=0.5, zorder=3)
    ax.text(88.2, 12.2, "LOCAL BASE I2C0 BUS (GPIO21/22, 400 kHz, STRICTLY 3.3V — 3x10kOhm CJMCU-219 PU = 3.33 kOhm)",
            color="#1E3A8A", fontsize=6.4, fontweight="bold", ha="left", va="center")
    ax.text(88.2, 8.6, "Addresses:  INA219 #1 = 0x40 (VM1)  |  INA219 #2 = 0x41 (VM2)  |  INA219 #3 = 0x44 (VM3)  |  U12 J1 AS5600 = 0x36 (1:1 Paired-625ZZ)",
            color=C_NAVY, fontsize=5.9, ha="left", va="center", family="DejaVu Sans Mono")
    ax.text(88.2, 5.4, "Poll Time: ~325 us for all 4 base I2C0 devices -> 1 kHz Inner Loop + Back-EMF Per-Channel Observer (0 ADC1 Pins Consumed!)",
            color="#1D4ED8", fontsize=5.9, ha="left", va="center")

    # =========================================================================
    # ZONE 4 (RIGHT): DISTAL J3 JUNCTION BOARD, HARNESSES & K-DOCK DUAL-MODE BUS
    # =========================================================================
    rbox(ax, 159.5, 2.0, 79.0, 137.8, fc=C_DIST_BG, ec=C_I2C1, lw=1.4, rad=0.8, ls="--", zorder=1)
    ax.text(161.2, 138.0, "4. DISTAL J3 JUNCTION BOARD (I2C1 100kHz), 5x AS5600 & K-DOCK BUS",
            color="#0E7490", fontsize=8.2, fontweight="bold", ha="left", va="center")

    # Harness Banner 2 (J2 & L2 13-conductor flex looms)
    rbox(ax, 161.2, 127.8, 75.6, 8.6, fc=C_HARN_BG, ec=C_PWR_AMB, lw=1.2, rad=0.5, zorder=3)
    ax.text(162.5, 134.3, "J3 HARNESS: 13-COND J2 LOOM (Ø4.8mm) -> J3 BOARD -> 13-COND L2 FLEX HARNESS",
            color="#92400E", fontsize=6.7, fontweight="bold", ha="left", va="center")
    ax.text(162.5, 130.5, "J2(13): I2C1(2), 5V/GND(2), TSA(2), J6(2), 12V_SW(1), HALL(1), RID/MODE/SEL(3)  |  L2(13): 3xAS5600(6), 3V3/GND(2), J6(2), K-DOCK(3)",
            color=C_NAVY, fontsize=5.55, ha="left", va="center", family="DejaVu Sans Mono")

    # Local J3 LDO, I2C1 Pullups & Forearm A3144E Hall
    ic_box(ax, 161.2, 111.5, 24.0, 14.5, "U23: AMS1117-3.3 (J3)",
           ["IN <- +5V_LOGIC (J2)", "C5,C6: 2x 22uF Stab.", "OUT -> +3V3_DISTAL", "Powers PCA, 4053, 5xAS"],
           header_fc=C_PWR_AMB, ec=C_PWR_AMB, body_fs=5.8, header_h=3.0)

    ic_box(ax, 187.2, 111.5, 24.0, 14.5, "I2C1 Conditioning",
           ["GPIO4/5 (100 kHz Std)", "R9,R10: 2.2kOhm to 3V3", "R11,R12: 100R Damping", "C_bus=55pF (7.3x Margin)"],
           header_fc=C_I2C1, ec=C_I2C1, body_fs=5.8, header_h=3.0)

    ic_box(ax, 213.2, 111.5, 23.6, 14.5, "U20: A3144E Hall",
           ["Forearm TSA Revs", "VCC: +5V_LOGIC", "R13: 10k PU to 3.3V!", "OUT -> GPIO35 (Safe)"],
           header_fc=C_ADC, ec=C_ADC, body_fs=5.8, header_h=3.0)

    # PCA9548A + 5x Distal AS5600
    ic_box(ax, 161.2, 65.0, 32.5, 44.2, "U13: PCA9548A (I2C1 0x70)",
           ["VCC = +3V3_DISTAL | A0-A2 = GND",
            "SDA/SCL <- I2C1 (100 kHz, 100R)",
            "-------------------------------",
            "ch0 (SD0/SC0) -> J2 AS5600",
            "ch1 (SD1/SC1) -> J3 AS5600",
            "ch2 (SD2/SC2) -> J4A AS5600",
            "ch3 (SD3/SC3) -> J4B AS5600",
            "ch4 (SD4/SC4) -> J6 AS5600",
            "ch5 (SD5/SC5) -> 74HC4053 HIGH",
            "ch6 (SD6/SC6) -> Free (7th-DOF)",
            "ch7 (SD7/SC7) -> Spare"],
           header_fc=C_I2C1, ec=C_I2C1, body_fs=5.9, header_h=3.2)

    encoders = [
        (101.8, "U15: J2 AS5600 (0x36)", "ch0 | Solid Axle Direct"),
        (93.8,  "U16: J3 AS5600 (0x36)", "ch1 | Solid Axle Direct"),
        (85.8,  "U17: J4A AS5600 (0x36)", "ch2 | Paired-625ZZ Stub"),
        (77.8,  "U18: J4B AS5600 (0x36)", "ch3 | Paired-625ZZ Stub"),
        (69.8,  "U19: J6 AS5600 (0x36)", "ch4 | Paired-625ZZ 1:1"),
    ]
    for (ey, etitle, esub) in encoders:
        arrow(ax, 193.7, ey + 3.2, 199.5, ey + 3.2, C_I2C1, 1.4)
        rbox(ax, 199.5, ey, 37.3, 6.4, fc="#FFFFFF", ec=C_I2C1, lw=1.0, rad=0.4, zorder=3)
        ax.text(200.8, ey + 4.4, etitle, color="#0E7490", fontsize=6.1, fontweight="bold", va="center")
        ax.text(200.8, ey + 1.8, esub + " | 4,096 CPR (0.088 deg)", color=C_SLATE, fontsize=5.6, va="center", family="DejaVu Sans Mono")

    # Poll note under encoders
    pill(ax, 218.1, 66.8, "5x Distal AS5600 Poll < 2.6 ms -> 250 Hz Outer Loop", fc="#CFFAFE", ec=C_I2C1, tc="#155E75", fs=5.7)

    # K-DOCK Dual-Mode 74HC4053 Isolation & Cold-Switch 12V_SW (Bottom Right)
    ic_box(ax, 161.2, 29.8, 43.0, 32.5, "U14: 74HC4053 Triple SPDT Switch (3.3V!)",
           ["VCC=+3V3_DISTAL | VEE=GND | R_ON in [0,300] Ohm",
            "S1,S2 <- SR3 Q2 (Direct 3.3V Non-Inverting!)",
            "--- S = LOW (0V Boot Default: ADC1 Isolated) ---",
            "Pin3 -> GPIO36: R_ref=22k 1%, 24-Bin E24 R_id",
            "  [0.1675..2.3860V] <= 2.40V (Gap >= 24.94 mV)",
            "  + Q3: 2N7000 (SR3 Q3) T3 Cap-Touch GND",
            "Pin4 -> GPIO39: R_PU=100k 1% Mode-Sense",
            "  3.30V Open | <0.01V Passive | 1.65V Active",
            "--- S = HIGH (Active Tool: 100kHz I2C1 ch5) ---",
            "Pin3/4 -> PCA9548A ch5 (V_OL <= 0.54V << 0.99V)"],
           header_fc=C_ADC, ec=C_ADC, body_fs=5.7, header_h=3.1)

    ic_box(ax, 161.2, 3.4, 43.0, 23.8, "K-DOCK Cold-Switch 12V_SW & TVS Protection",
           ["Q2: IRF9540N High-Side P-MOSFET (VM_MOTOR -> P1)",
            "Q4: 2N2222 NPN Gate Driver <- SR3 Q1 (4.7k Base)",
            "R16(10k) + C7(100nF): 5 ms Soft-Start Gate Ramp",
            "D3: SMBJ15A Bidirectional TVS Clamp to GND",
            "Cold-Switch Rule: 0 V / 0 A during Dock & Undock!",
            "Asserted ONLY after Mode-Sense == 1.65V Active"],
           header_fc="#9A3412", ec="#C2410C", body_fs=5.8, header_h=3.1)

    # K-DOCK 4-Pin Gold Pogo Connector (Far Bottom Right)
    ic_box(ax, 208.5, 16.5, 28.3, 45.8, "J2: K-DOCK 4-Pin Pogo",
           ["4-Wire J6 Hollow Barrel",
            "6061-T6 Al Ø15 / Ø11 ID",
            "2x 6802ZZ Thin-Section",
            "Ø5 TSA Rod + 4 Wires:",
            "27.96/95.03 = 29.4% <35%",
            "------------------------",
            "Pin 1: 12V_SW (20AWG)",
            "  3A cont / 5A peak",
            "Pin 2: GND (20AWG)",
            "  +0.6mm FMLB Pin!",
            "Pin 3: R_id / T3 / SDA",
            "  (26AWG via 74HC4053)",
            "Pin 4: Mode-Sense / SCL",
            "  (26AWG via 74HC4053)"],
           header_fc=C_NAVY, ec=C_NAVY, body_fc="#FEFCE8", body_fs=5.65, header_h=3.2)

    rbox(ax, 208.5, 3.4, 28.3, 11.2, fc="#DCFCE7", ec="#15803D", lw=1.1, rad=0.45, zorder=3)
    ax.text(222.6, 12.1, "ZERO-DRIFT SPEC LOCK", color="#14532D", fontsize=6.4, fontweight="bold", ha="center")
    ax.text(222.6, 9.0, "Power: 3.2W Hold | 30.7W Nom", color=C_NAVY, fontsize=5.7, ha="center", family="DejaVu Sans Mono")
    ax.text(222.6, 6.2, "48.0W Peak < 60W SMPS", color=C_NAVY, fontsize=5.7, ha="center", family="DejaVu Sans Mono")

    # Arrows inside Zone 4 (strictly box-to-box)
    arrow(ax, 177.5, 65.0, 177.5, 62.3, C_I2C1, 1.6)    # PCA ch5 -> 74HC4053
    arrow(ax, 204.2, 46.0, 208.5, 46.0, C_ADC, 1.8)     # 74HC4053 -> K-DOCK P3/P4
    arrow(ax, 204.2, 22.0, 208.5, 22.0, C_PWR_RED, 2.0) # Cold-switch -> K-DOCK P1
    arrow(ax, 190.5, 111.5, 190.5, 109.2, C_I2C1, 1.6)  # I2C1 Conditioning -> PCA9548A
    arrow(ax, 173.2, 111.5, 173.2, 109.2, C_PWR_AMB, 1.5) # J3 3.3V LDO -> PCA9548A (+3V3_DISTAL)

    # Legend Strip at very bottom border (clean minimal key)
    legend_items = [
        (C_PWR_RED, "11.8V / VM_MOTOR / Cat-0 E-Stop"),
        (C_PWR_ORG, "5V_LOGIC Always-On"),
        (C_PWR_AMB, "3.3V Logic Rails / Harnesses"),
        (C_PWM,     "LEDC PWM (8 ch)"),
        (C_SR,      "74HC595 Shift Regs (24 out)"),
        (C_I2C0,    "I2C0 400 kHz Base"),
        (C_I2C1,    "I2C1 100 kHz Distal"),
        (C_ADC,     "ADC1 / 74HC4053 Analog"),
    ]
    lx = 3.0
    for col, lbl in legend_items:
        ax.plot([lx, lx + 2.8], [0.55, 0.55], color=col, linewidth=3.0, solid_capstyle="round")
        ax.text(lx + 3.4, 0.55, lbl, color=C_SLATE, fontsize=6.1, fontweight="bold", va="center", ha="left")
        lx += 29.6

    plt.subplots_adjust(left=0.005, right=0.995, top=0.995, bottom=0.005)
    fig.savefig(SVG_PATH, format="svg", facecolor=C_BG)
    fig.savefig(PNG_PATH, format="png", dpi=180, facecolor=C_BG)
    plt.close(fig)
    print(f"Generated:\n  SVG: {SVG_PATH} ({SVG_PATH.stat().st_size:,} bytes)\n  PNG: {PNG_PATH} ({PNG_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build_diagram()
