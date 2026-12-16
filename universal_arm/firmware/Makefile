CC      := gcc
CFLAGS  := -std=c99 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS := -fsanitize=address,undefined -lm

TARGET  := test_firmware
SRCS    := tendobrick_ctrl.c test_firmware.c
HDRS    := tendobrick_ctrl.h

.PHONY: all test clean

all: $(TARGET)

$(TARGET): $(SRCS) $(HDRS)
	$(CC) $(CFLAGS) -o $@ $(SRCS) $(LDFLAGS)

test: $(TARGET)
	./$(TARGET)

clean:
	rm -f $(TARGET) *.o
