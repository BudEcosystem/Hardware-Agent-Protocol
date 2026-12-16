BUILD ?= build
CC ?= cc
CFLAGS ?= -O2
WARN = -std=c11 -Wall -Wextra -Werror -pedantic
SOURCE = ../distal_reader/uvc_burst.c ../distal_reader/uvc_io.h ../distal_reader/tests/uvc_fake.c build_transport.py
all: $(BUILD)/stage-uvc-15
$(BUILD)/.sources: $(SOURCE)
	python3 build_transport.py $(BUILD)
	touch $@
$(BUILD)/stage-uvc-15: $(BUILD)/.sources
	$(CC) $(CFLAGS) $(WARN) $(BUILD)/stage_uvc.c -o $@
$(BUILD)/stage-uvc-15-double: $(BUILD)/.sources
	$(CC) $(CFLAGS) $(WARN) -DTRIACT_UVC_TEST $(BUILD)/stage_uvc.c $(BUILD)/stage_double.c -o $@
.PHONY: all
