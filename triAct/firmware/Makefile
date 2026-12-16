CC ?= cc
CFLAGS ?= -O2 -g -std=c11 -pedantic -Wall -Wextra -Wconversion -Werror
BUILD ?= build

.PHONY: all check
all: $(BUILD)/pod-emulator $(BUILD)/hub-emulator

$(BUILD):
	mkdir -p $@

$(BUILD)/pod-emulator: pod.c wire.c emulator.c load_plant.c load_plant.h pod.h clutch.h | $(BUILD)
	$(CC) $(CFLAGS) pod.c wire.c emulator.c load_plant.c -o $@.$$$$ && mv $@.$$$$ $@

$(BUILD)/hub-emulator: hub/hub.c hub/hub.h hub/native.c pod.h ../loader/loader.h | $(BUILD)
	$(CC) $(CFLAGS) -DTRIACT_NATIVE_XY_DOCK -I. hub/hub.c hub/native.c -o $@.$$$$ && mv $@.$$$$ $@

$(BUILD)/test-pod: pod.c wire.c test_pod.c pod.h clutch.h | $(BUILD)
	$(CC) $(CFLAGS) pod.c wire.c test_pod.c -o $@.$$$$ && mv $@.$$$$ $@

$(BUILD)/test-hub-stop: hub/hub.c hub/test_stop.c hub/hub.h ../loader/loader.h pod.h | $(BUILD)
	$(CC) $(CFLAGS) -I. hub/hub.c hub/test_stop.c -o $@.$$$$ && mv $@.$$$$ $@

check: $(BUILD)/test-pod $(BUILD)/pod-emulator $(BUILD)/test-hub-stop
	$(BUILD)/test-hub-stop
	$(BUILD)/test-pod
	TRIACT_EMULATOR=$(abspath $(BUILD)/pod-emulator) python3 -m unittest -v test_link
	cd ../.. && python3 -m unittest -v triAct.firmware.hub.test_hub triAct.firmware.hub.test_load_topology triAct.firmware.hub.test_probe triAct.firmware.test_clutch
