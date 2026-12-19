# Generated Cmake Pico project file

cmake_minimum_required(VERSION 3.13)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Initialise pico_sdk from installed location
# (note this can come from environment, CMake cache etc)

# == DO NOT EDIT THE FOLLOWING LINES for the Raspberry Pi Pico VS Code Extension to work ==
if(WIN32)
    set(USERHOME $ENV{USERPROFILE})
else()
    set(USERHOME $ENV{HOME})
endif()
set(sdkVersion 2.3.1)
set(toolchainVersion 15_2_Rel1)
set(picotoolVersion 2.3.1)
set(picoVscode ${USERHOME}/.pico-sdk/cmake/pico-vscode.cmake)
if (EXISTS ${picoVscode})
    include(${picoVscode})
endif()
# ====================================================================================
set(PICO_BOARD pico2 CACHE STRING "Board type")

# Pull in Raspberry Pi Pico SDK (must be before project)
include(pico_sdk_import.cmake)

project(hw_nerve C CXX ASM)

# Initialise the Raspberry Pi Pico SDK
pico_sdk_init()

# Add executable. Default name is the project name, version 0.1

add_executable(hw_nerve
        src/main.c
        src/board/safe_state.c
        src/core/device_state.c
        src/core/pin_mgr.c
        src/engine/adc.c
        src/engine/uart_bridge.c
        src/engine/capture.c
        src/engine/pattern_gen.c
        src/transport/frame.c
        src/transport/usb_descriptors.c
        src/transport/usb_transport.c
        src/transport/dispatch.c
        )

pico_set_program_name(hw_nerve "hw_nerve")
pico_set_program_version(hw_nerve "0.1")

# PIO programs
pico_generate_pio_header(hw_nerve ${CMAKE_CURRENT_LIST_DIR}/src/pio/sample_capture.pio)
pico_generate_pio_header(hw_nerve ${CMAKE_CURRENT_LIST_DIR}/src/pio/wave_gen.pio)

# Debug console on GP0/GP1 (stdio UART0), disabled by default so GP0/GP1 are
# free for probe use; enable with -DHN_DEBUG_UART=ON.
option(HN_DEBUG_UART "Enable debug stdio UART on GP0/GP1" OFF)
if(HN_DEBUG_UART)
    pico_enable_stdio_uart(hw_nerve 1)
    target_compile_definitions(hw_nerve PRIVATE HN_ENABLE_DEBUG_UART=1)
else()
    pico_enable_stdio_uart(hw_nerve 0)
    target_compile_definitions(hw_nerve PRIVATE HN_ENABLE_DEBUG_UART=0)
endif()
# USB is owned by the HW Nerve composite device
pico_enable_stdio_usb(hw_nerve 0)

# Include directories:
#   src            -> "transport/...", "core/...", "board/..."
#   src/transport  -> "tusb_config.h" (required by TinyUSB)
target_include_directories(hw_nerve PRIVATE
        ${CMAKE_CURRENT_LIST_DIR}
        ${CMAKE_CURRENT_LIST_DIR}/src
        ${CMAKE_CURRENT_LIST_DIR}/src/transport
)

# Add the standard library to the build
target_link_libraries(hw_nerve
        pico_bootrom
        pico_stdlib
        pico_unique_id
        tinyusb_device
)

# Add any user requested libraries
target_link_libraries(hw_nerve
        hardware_adc
        hardware_dma
        hardware_gpio
        hardware_pio
        hardware_timer
        hardware_uart
        hardware_watchdog
        hardware_clocks
)

pico_add_extra_outputs(hw_nerve)
