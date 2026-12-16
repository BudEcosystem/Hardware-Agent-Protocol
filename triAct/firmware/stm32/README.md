# Rotary pod firmware for STM32G031K8T6

The guarded Rev D cartridge uses a separate image and a two-strap board identity. [Clutch pin map, firmware image, commissioning and checkout](CLUTCH.md)

The target combines the shared TriAct motion and wire protocol with the Rev C independent-bridge G031 board. It builds a freestanding Cortex-M0+ image for direct reset from internal flash. The checked image is 6,512 bytes, with 260 bytes of static RAM. Its BIN and ELF reproduced byte-for-byte in two independent build directories. No board was flashed or moved during verification. [ELF](review/TriAct-G031K8.elf) · [BIN](review/TriAct-G031K8.bin) · [Image and source hashes](review/TriAct-G031K8.json)

## Build and inspect

Use Python 3, Make, a native C compiler and Arm GNU Toolchain **13.2.Rel1**. The official Linux x86-64 archive used for this build has SHA-256 `6cd1bbc1d9ae57312bcd169ae283153a9572bd6a8e4eeae2fedfbc33b115fdbb`. The toolchain includes newlib-nano and the Arm GCC runtime. [Arm binary archive](https://armkeil.blob.core.windows.net/developer/Files/downloads/gnu/13.2.rel1/binrel/arm-gnu-toolchain-13.2.rel1-x86_64-arm-none-eabi.tar.xz) · [Arm archive checksum](https://armkeil.blob.core.windows.net/developer/Files/downloads/gnu/13.2.rel1/binrel/arm-gnu-toolchain-13.2.rel1-x86_64-arm-none-eabi.tar.xz.sha256asc)

From this directory, put the toolchain on PATH and run the following.

```sh
make verify
```

Alternatively pass the prefix explicitly.

```sh
make verify PREFIX=/absolute/path/to/bin/arm-none-eabi-
```

The first build obtains the STM32G0 device headers, official G031 vector/startup assembly and Cortex-M0+ core headers from fixed upstream revisions. Each file is content-checked. Existing cached files allow offline rebuilds. The application links the same portable core, CRC wire decoder, reply encoder and persistent counter used by the native tests. The Makefile only builds and inspects files. [Dependency hashes](sources.json) · [ST device revision](https://github.com/STMicroelectronics/cmsis-device-g0/tree/35e1201d4db3dbbd364b7decca957902f60bc5da) · [Arm CMSIS revision](https://github.com/ARM-software/CMSIS_5/tree/2b7495b8535bdcb306dac29b9ded4cfb679d7e5c)

## Pins and timing

| MCU pins | Connection | Target behavior |
| --- | --- | --- |
| PA0, PA1 | ENC_A, ENC_B | Rising and falling EXTI. A valid single Gray transition increments or decrements the signed count. Ambiguous, coalesced, inconsistent or overflowing transitions increment the invalid-edge counter. Reference direction is selected in the shared core. |
| PA2, PA3 | UART_TX, UART_RX | USART2 alternate 1, HSI16, 115200 nominal, 8 data bits, no parity, one stop. BRR 139 gives roughly 115108 baud before HSI tolerance. |
| PB1 | TX_EN | Low in receive. The reply raises DE 2 µs before transmission and releases DE only after USART TC reports the last stop bit complete. |
| PA4 | VM_ADC | ADC_IN4 through 100 kΩ/22 kΩ and the board filter. The ADC also samples internal VREFINT using its factory calibration at 3.0 V. Out-of-sequence, timed-out, saturated or implausible readings report zero VM. |
| PA5 | FAULT_H | High tracks the fault output, including expected high during driver sleep. After the 30 ms wake interval, the controller requires high throughout phase preparation. It requires low 2 ms after enabling a healthy bridge. |
| PA6 | STEP_MCU | TIM3_CH1 alternate 1, 1 MHz counter, one-pulse PWM2. A scheduled pulse rises at 8 µs and falls at 20 µs, then hardware stops. Software never queues a free-running train. |
| PA7 | DIR_MCU | Direction is committed before enabling the one-shot. The 8 µs delay is the minimum scheduled setup at the MCU output. The core enforces at least 2 ms between motion steps and 1 ms between disabled-bridge phase-preparation steps. |
| PB0 | ARM_H | Reset pull-down inhibits the physical nSLEEP gate. The target preloads ARM low before switching the pin to output. STOP, trip and expiry deassert ARM and reset the step timer. |
| PB2 | BRIDGE_EN_H | Reset/low inhibits winding current. During wake the core clocks 0–31 forward STEP edges with current off, raises PB2 and waits for a healthy FAULT_H. |
| PB9 | RTN revision strap | Sampled against the internal pull-up at startup. An open pin latches a hardware revision fault and inhibits motion. |
| PA13, PA14, PF2 | SWDIO, SWCLK, NRST | Programming and debug pads, reserved for commissioning. The MCU uses its internal 16 MHz oscillator. |

The outputs reach the driver's pins through the board buffers and pull-ups. Compare rise times at the driver against the 12 µs firmware pulse. The independent VM supervisor retains its hardware veto. The shared software threshold is 9,300 mV. The nominal hardware release threshold is approximately 9.11 V with the proposed 20 ms power-good delay. The driver wake interval is 30 ms. [Pod pin/net list](../../electronics/pod-phase/connections.csv) · [Shared core limits](../pod.h) · [STM32 G031 datasheet](https://www.st.com/resource/en/datasheet/stm32g031k8.pdf)

SysTick calls the motion core once per millisecond. TIM2 supplies elapsed time so missed updates cannot create a burst of catch-up steps. The target applies every true tick return to one hardware pulse. Commands and ticks serialize updates to the same motion state. Core output changes take effect before encoding or transmitting a reply. The receive ISR buffers data during CRC work and foreground transmission. A framing error or receive overflow discards the partial input. The independent watchdog runs from LSI with a nominal timeout around 251 ms. Its foreground refresh requires the tick counter to advance. HardFault and NMI remove ARM and wait for the watchdog.

## Boot identity

The linker reserves `0x0800E000–0x0800FFFF` for the epoch journal. Pages 28/29 form one 4 KiB logical sector and 30/31 the other. Each boot appends a 256-byte record slot. The target programs only non-erased aligned 64-bit words, verifies the slot, and re-reads the newest CRC-valid record before passing the boot count to the core. A failed append, exhausted counter or nonblank journal with no valid history starts a storage-tripped pod. Startup keeps ARM low and interrupts masked during journal access. Two maximum-duration 2 KiB erases fit inside the nominal watchdog interval. [Shared journal implementation](../../../hardware/actuator/firmware/core/epoch_flash.c) · [STM32 flash specification, tables 44–45](https://www.st.com/resource/en/datasheet/stm32g031k8.pdf#page=66)

A normal application update must preserve the journal pages. Factory mass erase removes their history and requires host recommissioning against the chip UID before reconnecting any saved session. Claim, lease and persistent boot tokens are session-integrity controls on the dedicated local link. The host must establish mechanical identity and a measured travel window before authorizing motion.

## Verification boundary

`make verify` checks all 16 quadrature transitions, arithmetic for the rail divider and invalid input handling. The shared native journal suite exercises wear rotation, torn writes, interrupted sector erase and readback. It passed 12,339 assertions. The ELF inspection compares loadable bytes with the BIN, asserts the journal and RAM boundaries, checks 15 board pin labels against the netlist, and verifies that reset, emergency, timing, UART and EXTI vectors resolve to the intended Thumb handlers. The linked image leaves 7,944 bytes above static RAM for stack and runtime. [Image verifier](verify_image.py) · [Shared power-cut tests](../../../hardware/actuator/firmware/tests/test_epoch.c)

Physical validation still requires scope captures of ARM, first STEP, pulse fall, DIR and RS-485 turnaround, calibrated VM measurements, measured encoder bandwidth, forced driver/limit faults, watchdog reset and repeated power cuts during journal rollover. Verify these initially with the drivetrain unloaded. The records here describe host tests and cross-compilation on the reviewed board netlist.

The ST startup and device headers are copyright STMicroelectronics. CMSIS core headers are copyright Arm Limited. Both upstream packages distribute these components under Apache License 2.0. Compiler runtime and newlib notices ship with the pinned Arm distribution. [Apache License 2.0](Apache-2.0.txt)
