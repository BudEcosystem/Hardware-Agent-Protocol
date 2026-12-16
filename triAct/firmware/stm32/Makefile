# Arm GNU Toolchain 13.2.Rel1. Point PREFIX at its absolute bin/arm-none-eabi- if needed.
PREFIX ?= arm-none-eabi-
CC := $(PREFIX)gcc
OBJCOPY := $(PREFIX)objcopy
SIZE := $(PREFIX)size
OUT ?= build
VENDOR ?= $(OUT)/vendor
EPOCH := ../../../hardware/actuator/firmware/core
FLAGS := -mcpu=cortex-m0plus -mthumb -Os -ffreestanding -ffunction-sections -fdata-sections \
         -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-ident -DSTM32G031xx \
         -I$(VENDOR) -I.. -I$(EPOCH)
APP := $(OUT)/TriAct-G031K8
ifeq ($(CLUTCH),1)
FLAGS += -DTRIACT_CLUTCH
APP := $(OUT)/TriAct-G031K8-clutch
endif
SRC := main.c epoch.c ../pod.c ../wire.c $(EPOCH)/epoch_flash.c
.PHONY: all verify clean
all: $(APP).bin
$(VENDOR)/.verified: fetch.py sources.json
	python3 fetch.py $(VENDOR)
	touch $@
$(OUT)/startup.o: $(VENDOR)/.verified
	mkdir -p $(OUT)
	$(CC) -mcpu=cortex-m0plus -mthumb -c $(VENDOR)/startup_stm32g031xx.s -o $@
$(APP).elf: $(SRC) $(OUT)/startup.o sensors.h board.h ../clutch.h ../pod.h $(EPOCH)/epoch_flash.h g031.ld $(VENDOR)/.verified
	mkdir -p $(OUT)
	$(CC) $(FLAGS) -std=c11 -Wall -Wextra -Werror $(SRC) $(OUT)/startup.o \
	    $(VENDOR)/system_stm32g0xx.c -nostartfiles --specs=nano.specs --specs=nosys.specs \
	    -Wl,--gc-sections,--build-id=none,-Map=$(APP).map -Tg031.ld -o $@
	$(SIZE) $@
$(APP).bin: $(APP).elf
	$(OBJCOPY) -O binary $< $@
HOSTCC ?= cc
verify: all
	$(HOSTCC) -std=c11 -Wall -Wextra -Werror test_sensors.c -o $(OUT)/test_sensors
	$(OUT)/test_sensors
	$(HOSTCC) -std=c11 -I../../../sdk/c/tests -I$(EPOCH) $(EPOCH)/../tests/test_epoch.c \
	    $(EPOCH)/epoch_flash.c $(EPOCH)/cal_store.c $(EPOCH)/arm_params.c -lm -o $(OUT)/test_epoch
	$(OUT)/test_epoch
	python3 verify_image.py $(APP) $(PREFIX)
clean:
	rm -f $(APP).bin $(APP).elf $(APP).map
