#ifndef TRIACT_STM32_BOARD_H
#define TRIACT_STM32_BOARD_H

#include <stdbool.h>
#include <stdint.h>
#include "stm32g031xx.h"

#define HSI_HZ 16000000u
#define ARM_PIN (1u << 0) /* PB0, reset pull-down */
#define DE_PIN  (1u << 1) /* PB1, high for transmit */
#define BRIDGE_PIN (1u << 2) /* PB2, low disables winding current */
#define REV_PIN (1u << 9) /* PB9, bonded to RTN on the phase board */
#define DIR_PIN (1u << 7) /* PA7 */
#define FAULT_PIN (1u << 5) /* PA5, high for fault/asleep */
#define RX_RING_SIZE 128u
#define EPOCH_BASE 0x0800e000u

uint32_t board_new_epoch(void);
#endif
