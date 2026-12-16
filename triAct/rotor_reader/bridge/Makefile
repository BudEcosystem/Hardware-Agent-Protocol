.PHONY: native test
native: build/rotor-bridge-native
build/rotor-bridge-native: native.c bridge.c bridge.h
	@mkdir -p build
	@set -e; output=$@.$$$$; trap 'rm -f "$$output"' EXIT; \
	  $(CC) -O2 -std=c11 -Wall -Wextra -Werror native.c bridge.c -o "$$output"; \
	  mv "$$output" $@
test: native
	python3 -m unittest -v test_bridge.py
