#!/bin/sh
# Rebuild three active images into a fresh directory. Never opens a device.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
top=$(CDPATH= cd -- "$here/../../.." && pwd)
: "${PICO_SDK_PATH:?use pico-sdk 2.1.1 complete with its pinned submodules}"
: "${PICO_TOOLCHAIN_PATH:?use the Arm GNU 13.2.Rel1 installation directory}"
export PATH="$PICO_TOOLCHAIN_PATH/bin:$PATH" SOURCE_DATE_EPOCH=1740000000
build=${1:?supply an empty build directory}
mkdir -p "$build"
build=$(CDPATH= cd -- "$build" && pwd)
[ -z "$(ls -A "$build")" ] || { echo "Expected an empty directory" >&2; exit 1; }
cd "$top"
fw=triAct/firmware
arm="$PICO_TOOLCHAIN_PATH/bin/arm-none-eabi-"
make -s -C "$fw/stm32" CLUTCH=1 OUT="$build/stm" VENDOR="${ST_VENDOR:-$build/stm/vendor}" PREFIX="$arm" verify
cmp "$build/stm/TriAct-G031K8-clutch.bin" "$fw/stm32/review/rotor-recovery/TriAct-G031K8-clutch.bin"
for sub in A B; do
  cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -S "$fw/hub" -B "$build/hub$sub"
  cmake --build "$build/hub$sub" --parallel 4
  cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -S triAct/rotor_reader/bridge -B "$build/reader$sub"
  # The original reader's Pico binary-info contains the 21 Nov 2026 date.
  SOURCE_DATE_EPOCH=1795219200 cmake --build "$build/reader$sub" --parallel 4
done
python3 "$fw/hub/verify.py" "$build/hubA" --compare "$build/hubB" --sdk "$PICO_SDK_PATH" --prefix "$arm" --release-dir "$build/checked-hub"
cmp "$build/checked-hub/TriAct-Pico-hub.uf2" "$fw/hub/review/rotor-recovery/TriAct-Pico-hub.uf2"
cmp "$build/readerA/triact_rotor_reader.bin" "$build/readerB/triact_rotor_reader.bin"
cmp "$build/readerA/triact_rotor_reader.bin" triAct/rotor_reader/bridge/review/rotor-bridge-rp2040.bin
echo 'All three active targets match the sealed flash payloads. Seven previously released Rev D images stay pinned by hash.'
