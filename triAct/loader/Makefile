CC ?= cc
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Werror -Wconversion -Wshadow
.PHONY: all native retained-native test
all: native
native: build/loader-emulator
retained-native: build/loader-retained-emulator
build/loader-retained-emulator: loader.c loader.h retained_sequence.h native.c dock_fixture.h ../firmware/pod.h
	mkdir -p build
	$(CC) $(CFLAGS) -DTRIACT_RETAINED_CASSETTE=1 native.c loader.c -o $@
build/loader-emulator: loader.c loader.h native.c dock_fixture.h ../firmware/pod.h
	mkdir -p build
	$(CC) $(CFLAGS) native.c loader.c -o $@
build/index-gpio-test: test_index_gpio.c loader.c loader.h rp2040/motion_io.h ../firmware/pod.h
	mkdir -p build
	$(CC) $(CFLAGS) test_index_gpio.c loader.c -o $@
build/split-gpio-test: test_index_gpio.c loader.c loader.h rp2040/motion_io.h ../firmware/pod.h
	mkdir -p build
	$(CC) $(CFLAGS) -DTRIACT_SPLIT_SUPPLY=1 test_index_gpio.c loader.c -o $@
build/retained-dwell-test: test_retained_dwell.c loader.c loader.h retained_sequence.h rp2040/retained_pwm.h rp2040/retained-bench-pulses.h ../firmware/pod.h
	mkdir -p build
	$(CC) $(CFLAGS) -DTRIACT_RETAINED_CASSETTE=1 test_retained_dwell.c loader.c -o $@
test: native build/index-gpio-test build/split-gpio-test build/retained-dwell-test
	./build/retained-dwell-test
	./build/split-gpio-test >/dev/null
	$(MAKE) -C ../firmware all
	python3 -m unittest -v test_loader.py
