/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include <stdio.h>

#include "pico/stdlib.h"

#include "core/device_state.h"
#include "core/pin_mgr.h"
#include "engine/adc.h"
#include "engine/capture.h"
#include "engine/pattern_gen.h"
#include "engine/uart_bridge.h"
#include "transport/dispatch.h"
#include "transport/protocol.h"
#include "transport/usb_descriptors.h"
#include "transport/usb_transport.h"

#ifndef HN_ENABLE_DEBUG_UART
#define HN_ENABLE_DEBUG_UART 0
#endif

int main(void) {
    /* All GPIOs (including GP0/GP1) start Hi-Z. */
    hn_device_init();

#if HN_ENABLE_DEBUG_UART
    /* Optional debug console on GP0/GP1 (UART0 stdio). When disabled,
     * GP0/GP1 stay Hi-Z and are available as normal probe pins. */
    stdio_init_all();
#endif

    hn_adc_init();
    hn_uart_init();
    hn_capture_init();
    hn_pio_out_init();
    hn_usb_descriptors_init();
    hn_dispatch_init();
    hn_usb_init();

#if HN_ENABLE_DEBUG_UART
    printf("HW Nerve boot (proto 0x%02X, fw 0x%06X)\n",
           (unsigned)HN_PROTO_VER, (unsigned)HN_FW_VERSION);
#endif

    while (true) {
        hn_usb_task();
        hn_capture_task();
        hn_pio_out_task();
        hn_uart_task();
        hn_dispatch_task();
    }
}
