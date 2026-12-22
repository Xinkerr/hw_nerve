/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "core/device_state.h"

#include <string.h>

#include "board/safe_state.h"
#include "core/pin_mgr.h"
#include "engine/capture.h"
#include "engine/pattern_gen.h"
#include "engine/uart_bridge.h"

hn_device_state_t g_hn_device;

void hn_device_init(void) {
    memset(&g_hn_device, 0, sizeof(g_hn_device));
    hn_pin_mgr_init();
    hn_safe_state_all_pins();
}

void hn_device_safe_stop(void) {
    /* Stop engines first, then release pins and force everything Hi-Z. */
    hn_capture_reset();
    hn_pio_out_reset();
    hn_uart_reset();

    g_hn_device.armed = false;
    g_hn_device.capture_running = false;
    g_hn_device.playback_running = false;
    g_hn_device.claimed_mask = 0;
    g_hn_device.sm_used = 0;
    g_hn_device.capture_buffer_used = 0;
    hn_pin_mgr_release_all();
    hn_safe_state_all_pins();
}

void hn_device_set_last_error(hn_status_t err) {
    g_hn_device.last_error = (uint16_t)err;
}

uint16_t hn_device_last_error(void) {
    return g_hn_device.last_error;
}

uint32_t hn_device_free_pio_sm(void) {
    if (g_hn_device.sm_used >= HN_TOTAL_PIO_SM) {
        return 0;
    }
    return (uint32_t)(HN_TOTAL_PIO_SM - g_hn_device.sm_used);
}

uint8_t hn_device_status_flags(void) {
    uint8_t flags = 0;
    if (g_hn_device.armed) {
        flags |= 0x01u;
    }
    if (g_hn_device.capture_running) {
        flags |= 0x02u;
    }
    if (g_hn_device.playback_running) {
        flags |= 0x04u;
    }
    return flags;
}
