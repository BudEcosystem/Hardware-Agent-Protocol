cmake_minimum_required(VERSION 3.16)
project(bhms_compact C)

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(BHMS_SANITIZE "Build host targets with ASan+UBSan" ON)
option(BHMS_BUILD_TESTS "Build native tests" ON)

# The framing parser is reused unchanged from protocol/serial (not copied).
set(BHMS_FRAME_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../protocol/serial")

add_library(bhms STATIC
  src/bhms_codec.c src/bhms_tx.c src/bhms_endpoint.c src/bhms_epoch.c
  ${BHMS_FRAME_DIR}/frame.c)
target_include_directories(bhms PUBLIC include ${BHMS_FRAME_DIR})
target_compile_options(bhms PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Werror)
if(BHMS_SANITIZE)
  target_compile_options(bhms PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer
                                     -fno-sanitize-recover=undefined)
  target_link_options(bhms PUBLIC -fsanitize=address,undefined)
endif()

add_library(bhms_hal_host STATIC hal/host/bhms_hal_host.c)
target_link_libraries(bhms_hal_host PUBLIC bhms)
target_include_directories(bhms_hal_host PUBLIC hal/host)

if(BHMS_BUILD_TESTS)
  enable_testing()
  foreach(t test_codec test_endpoint test_p0_regressions test_compact_v3 test_epoch_ring test_io_kit)
    if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/tests/${t}.c)
      add_executable(${t} tests/${t}.c)
      target_link_libraries(${t} PRIVATE bhms_hal_host)
      target_include_directories(${t} PRIVATE tests)
      target_compile_options(${t} PRIVATE -Wall -Wextra)
      add_test(NAME ${t} COMMAND ${t})
    endif()
  endforeach()
endif()

# Host device simulator (native twin of examples/LedAnalog) and its pty tests.
add_library(bhms_hal_posix STATIC hal/host/bhms_hal_posix.c)
target_link_libraries(bhms_hal_posix PUBLIC bhms)
target_include_directories(bhms_hal_posix PUBLIC hal/host)
add_executable(sim_device tests/host/sim_device.c)
target_link_libraries(sim_device PRIVATE bhms_hal_posix)
target_include_directories(sim_device PRIVATE arduino/BHMS/examples/LedAnalog)
# A richer native endpoint (async, cancel, stop, fences, faults) for the Python gateway bridge tests.
add_executable(sim_bench tests/host/sim_bench.c)
target_link_libraries(sim_bench PRIVATE bhms_hal_posix)
target_include_directories(sim_bench PRIVATE tests/host)
add_executable(sim_filter tests/host/sim_filter.c)
target_link_libraries(sim_filter PRIVATE bhms_hal_posix)
target_compile_options(sim_filter PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Werror)

add_library(bhms_io_kit STATIC firmware/bhms-io-kit/bhms_io_kit.c)
target_link_libraries(bhms_io_kit PUBLIC bhms)
target_include_directories(bhms_io_kit PUBLIC firmware/bhms-io-kit)
target_compile_options(bhms_io_kit PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Werror)
if(TARGET test_io_kit)
  target_link_libraries(test_io_kit PRIVATE bhms_io_kit)
endif()

# BHMS-Universal (v2): 128-byte args/results for I2C/SPI/bytes TLV passthrough & host simulator.
add_library(bhms_universal_core STATIC
  src/bhms_codec.c src/bhms_tx.c src/bhms_endpoint.c src/bhms_epoch.c
  ${BHMS_FRAME_DIR}/frame.c
  firmware/bhms-io-kit/bhms_io_kit.c)
target_compile_definitions(bhms_universal_core PUBLIC BHMS_MAX_ARGS=128u BHMS_MAX_RESULT=128u)
target_include_directories(bhms_universal_core PUBLIC include ${BHMS_FRAME_DIR} firmware/bhms-io-kit)
target_compile_options(bhms_universal_core PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Werror)

add_library(bhms_universal_hal_host STATIC hal/host/bhms_hal_host.c)
target_link_libraries(bhms_universal_hal_host PUBLIC bhms_universal_core)
target_include_directories(bhms_universal_hal_host PUBLIC hal/host)

add_library(bhms_universal_hal_posix STATIC hal/host/bhms_hal_posix.c)
target_link_libraries(bhms_universal_hal_posix PUBLIC bhms_universal_core)
target_include_directories(bhms_universal_hal_posix PUBLIC hal/host)

add_executable(sim_universal_mcu firmware/bhms-io-kit/sim_universal_mcu.c)
target_link_libraries(sim_universal_mcu PRIVATE bhms_universal_hal_posix)
target_compile_options(sim_universal_mcu PRIVATE -Wall -Wextra)

if(BHMS_BUILD_TESTS)
  add_executable(test_universal_mcu tests/test_universal_mcu.c)
  target_link_libraries(test_universal_mcu PRIVATE bhms_universal_hal_host)
  target_include_directories(test_universal_mcu PRIVATE tests)
  target_compile_options(test_universal_mcu PRIVATE -Wall -Wextra)
  add_test(NAME test_universal_mcu COMMAND test_universal_mcu)
endif()
if(BHMS_BUILD_TESTS)
  find_package(Python3 COMPONENTS Interpreter)
  if(Python3_FOUND)
    add_test(NAME e2e_native_pty
             COMMAND ${CMAKE_COMMAND} -E env BHMS_SIM_DEVICE=$<TARGET_FILE:sim_device>
                     ${Python3_EXECUTABLE} -B ${CMAKE_CURRENT_SOURCE_DIR}/tests/host/test_e2e.py)
    add_test(NAME description_mirror
             COMMAND ${Python3_EXECUTABLE} -B ${CMAKE_CURRENT_SOURCE_DIR}/tests/host/test_description_mirror.py)
  endif()
  add_test(NAME arduino_library_in_sync
           COMMAND ${CMAKE_CURRENT_SOURCE_DIR}/scripts/sync_arduino.sh --check)
endif()

# BHMS Hard Real-Time POSIX C11 lock-free SPSC shared-memory ring & inner control loop.
if(UNIX)
  add_library(bhms_rt STATIC src/bhms_rt_ring.c src/bhms_rt_loop.c)
  set_target_properties(bhms_rt PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
  target_include_directories(bhms_rt PUBLIC include)
  target_link_libraries(bhms_rt PUBLIC m)
  target_compile_options(bhms_rt PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Werror)
  if(BHMS_SANITIZE)
    target_compile_options(bhms_rt PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer
                                          -fno-sanitize-recover=undefined)
    target_link_options(bhms_rt PUBLIC -fsanitize=address,undefined)
  endif()

  add_executable(bhms_rt_daemon tests/host/bhms_rt_daemon.c)
  set_target_properties(bhms_rt_daemon PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
  target_link_libraries(bhms_rt_daemon PRIVATE bhms_rt)
  target_compile_options(bhms_rt_daemon PRIVATE -Wall -Wextra -Wpedantic -Werror)

  if(BHMS_BUILD_TESTS)
    add_executable(test_rt_ring tests/test_rt_ring.c)
    set_target_properties(test_rt_ring PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
    target_link_libraries(test_rt_ring PRIVATE bhms_rt)
    target_compile_options(test_rt_ring PRIVATE -Wall -Wextra)
    add_test(NAME test_rt_ring COMMAND test_rt_ring)
  endif()
endif()
