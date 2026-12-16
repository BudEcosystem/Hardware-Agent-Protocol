CC ?= cc
CFLAGS ?= -O2
WARNINGS = -std=c11 -Wall -Wextra -Werror -pedantic
BUILD ?= build
.PHONY: all test
all: $(BUILD)/uvc-burst
$(BUILD)/uvc-burst: uvc_burst.c uvc_io.h
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) uvc_burst.c -o $@
$(BUILD)/uvc-test-double: uvc_burst.c uvc_io.h tests/uvc_fake.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -DTRIACT_UVC_TEST uvc_burst.c tests/uvc_fake.c -o $@
PYTHON ?= python3
test: $(BUILD)/uvc-burst $(BUILD)/uvc-test-double
	cd ../.. && TRIACT_UVC_TEST_BIN='$(abspath $(BUILD))' $(PYTHON) -m triAct.distal_reader.test_uvc
