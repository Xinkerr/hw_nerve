/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "transport/dispatch.h"

#include <stdbool.h>

#include "hardware/watchdog.h"
#include "pico/bootrom.h"
#include "pico/time.h"

#include "core/device_state.h"
#include "core/pin_mgr.h"
#include "engine/adc.h"
#include "engine/capture.h"
#include "engine/pattern_gen.h"
#include "engine/uart_bridge.h"
#include "transport/protocol.h"
#include "transport/usb_transport.h"

#define HN_RESET_REBOOT_DELAY_MS 100u

static bool s_reboot_pending;
static bool s_reboot_bootsel;
static uint32_t s_reboot_at_ms;

void hn_dispatch_init(void) {
    s_reboot_pending = false;
    s_reboot_bootsel = false;
    s_reboot_at_ms = 0;
}

/*---- Response helpers ---------------------------------------------*/

static void reply_status(uint8_t type, uint16_t seq, hn_status_t st) {
    uint8_t payload[2];
    hn_put_u16(payload, (uint16_t)st);
    if (st != HN_STATUS_OK) {
        hn_device_set_last_error(st);
    }
    hn_usb_send_response(type, seq, payload, (uint16_t)sizeof(payload));
}

static void reply_status_u32(uint8_t type, uint16_t seq, hn_status_t st, uint32_t value) {
    uint8_t payload[6];
    hn_put_u16(&payload[0], (uint16_t)st);
    hn_put_u32(&payload[2], value);
    if (st != HN_STATUS_OK) {
        hn_device_set_last_error(st);
    }
    hn_usb_send_response(type, seq, payload, (uint16_t)sizeof(payload));
}

/*---- System commands ----------------------------------------------*/

static void handle_hello(const hn_frame_t *f) {
    uint8_t payload[7];
    hn_status_t st = HN_STATUS_OK;

    if (f->len < 1) {
        st = HN_STATUS_EINVAL;
    } else {
        const uint8_t host_ver = f->payload[0];
        if (host_ver != 0 && (host_ver >> 4) != HN_PROTO_VER_MAJOR) {
            st = HN_STATUS_EVER;
        }
    }

    hn_put_u16(&payload[0], (uint16_t)st);
    payload[2] = HN_PROTO_VER;
    hn_put_u32(&payload[3], HN_MAX_PAYLOAD);
    if (st != HN_STATUS_OK) {
        hn_device_set_last_error(st);
    }
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)sizeof(payload));
}

static void handle_get_board(const hn_frame_t *f) {
    uint8_t payload[8];
    hn_put_u16(&payload[0], HN_STATUS_OK);
    hn_put_u16(&payload[2], HN_BOARD_ID_PICO2);
    hn_put_u32(&payload[4], HN_FW_VERSION);
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)sizeof(payload));
}

static void handle_get_status(const hn_frame_t *f) {
    uint8_t payload[11];
    hn_put_u16(&payload[0], HN_STATUS_OK);
    payload[2] = hn_device_status_flags();
    hn_put_u32(&payload[3], hn_device_free_pio_sm());
    hn_put_u32(&payload[7], hn_capture_buffer_used());
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)sizeof(payload));
}

static void handle_reset(const hn_frame_t *f) {
    /* Stop all sessions, unarm, release pins to Hi-Z, clear buffers/counters */
    hn_device_safe_stop();
    g_hn_device.last_error = 0;
    hn_usb_reset_protocol_state();

    /* Queue response, then reboot shortly after so it can reach the host. */
    reply_status(f->type, f->seq, HN_STATUS_OK);
    s_reboot_pending = true;
    s_reboot_bootsel = false;
    s_reboot_at_ms = to_ms_since_boot(get_absolute_time()) + HN_RESET_REBOOT_DELAY_MS;
}

/* Enter ROM USB bootloader (BOOTSEL: USB MSD + PICOBOOT) for flashing/debug. */
static void handle_bootsel(const hn_frame_t *f) {
    hn_device_safe_stop();
    g_hn_device.last_error = 0;
    hn_usb_reset_protocol_state();

    reply_status(f->type, f->seq, HN_STATUS_OK);
    s_reboot_pending = true;
    s_reboot_bootsel = true;
    s_reboot_at_ms = to_ms_since_boot(get_absolute_time()) + HN_RESET_REBOOT_DELAY_MS;
}

static void handle_get_counters(const hn_frame_t *f) {
    hn_counters_t c;
    hn_usb_get_counters(&c);

    uint8_t payload[20];
    hn_put_u16(&payload[0], HN_STATUS_OK);
    hn_put_u32(&payload[2], c.crc_errors);
    hn_put_u32(&payload[6], c.resyncs);
    hn_put_u32(&payload[10], c.samples_dropped);
    hn_put_u32(&payload[14], c.usb_overflows);
    hn_put_u16(&payload[18], c.last_error);
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)sizeof(payload));
}

/*---- Pin commands -------------------------------------------------*/

static void handle_set_pin(const hn_frame_t *f) {
    if (f->len < 7) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint32_t pin_mask = hn_get_u32(&f->payload[0]);
    const uint8_t enable = f->payload[4];
    const uint8_t function = f->payload[5];
    const uint8_t mode = f->payload[6];
    if (enable > 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const hn_status_t st = hn_pin_set(pin_mask, enable != 0, function, mode);
    reply_status(f->type, f->seq, st);
}

static void handle_get_pin_state(const hn_frame_t *f) {
    uint32_t levels = 0;
    uint32_t claimed = 0;
    hn_pin_get_state(&levels, &claimed);

    uint8_t payload[10];
    hn_put_u16(&payload[0], HN_STATUS_OK);
    hn_put_u32(&payload[2], levels);
    hn_put_u32(&payload[6], claimed);
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)sizeof(payload));
}

static void handle_gpio_write(const hn_frame_t *f) {
    if (f->len < 8) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint32_t pin_mask = hn_get_u32(&f->payload[0]);
    const uint32_t values = hn_get_u32(&f->payload[4]);
    const hn_status_t st = hn_pin_gpio_write(pin_mask, values, g_hn_device.armed);
    reply_status(f->type, f->seq, st);
}

static void handle_out_arm(const hn_frame_t *f) {
    if (f->len < 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint8_t enable = f->payload[0];
    if (enable > 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    if (enable == 0) {
        hn_pio_out_disarm();
        g_hn_device.armed = false;
        hn_pin_set_armed(false);
    } else {
        g_hn_device.armed = true;
        hn_pin_set_armed(true);
    }
    reply_status(f->type, f->seq, HN_STATUS_OK);
}

/*---- PIO input ----------------------------------------------------*/

static void handle_pio_in_cfg(const hn_frame_t *f) {
    uint32_t actual_rate = 0;
    const hn_status_t st = hn_capture_cfg(f->payload, f->len, &actual_rate);
    reply_status_u32(f->type, f->seq, st, actual_rate);
}

static void handle_pio_in_ctrl(const hn_frame_t *f) {
    if (f->len < 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const hn_status_t st = hn_capture_ctrl(f->payload[0]);
    reply_status(f->type, f->seq, st);
}

/*---- PIO output ---------------------------------------------------*/

static void handle_pio_out_cfg(const hn_frame_t *f) {
    const hn_status_t st = hn_pio_out_cfg(f->payload, f->len);
    reply_status(f->type, f->seq, st);
}

static void handle_pio_out_data(const hn_frame_t *f) {
    const hn_status_t st = hn_pio_out_data(f->payload, f->len);
    reply_status(f->type, f->seq, st);
}

static void handle_pio_out_ctrl(const hn_frame_t *f) {
    if (f->len < 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const hn_status_t st = hn_pio_out_ctrl(f->payload[0]);
    reply_status(f->type, f->seq, st);
}

/*---- UART ---------------------------------------------------------*/

static void handle_uart_cfg(const hn_frame_t *f) {
    if (f->len < 8) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint8_t port = f->payload[0];
    const uint8_t data_bits = f->payload[1];
    const uint8_t parity = f->payload[2];
    const uint8_t stop_bits = f->payload[3];
    const uint32_t baud = hn_get_u32(&f->payload[4]);
    uint32_t actual_baud = 0;
    const hn_status_t st = hn_uart_cfg(port, data_bits, parity, stop_bits, baud, &actual_baud);
    reply_status_u32(f->type, f->seq, st, actual_baud);
}

static void handle_uart_ctrl(const hn_frame_t *f) {
    if (f->len < 2) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint8_t port = f->payload[0];
    const uint8_t enable = f->payload[1];
    if (enable > 1) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const hn_status_t st = hn_uart_ctrl(port, enable != 0);
    reply_status(f->type, f->seq, st);
}

/*---- ADC ----------------------------------------------------------*/

static void handle_adc_read(const hn_frame_t *f) {
    if (f->len < 4) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    const uint8_t ch = f->payload[0];
    const uint8_t n_samples = f->payload[1];
    const uint16_t interval_us = hn_get_u16(&f->payload[2]);

    if (ch > 2 || n_samples < 1 || n_samples > HN_ADC_MAX_SAMPLES) {
        reply_status(f->type, f->seq, HN_STATUS_EINVAL);
        return;
    }
    if (!hn_pin_is_claimed((uint32_t)(26u + ch), HN_FUNC_ADC)) {
        reply_status(f->type, f->seq, HN_STATUS_ENOTENABLED);
        return;
    }

    uint16_t samples[HN_ADC_MAX_SAMPLES];
    hn_adc_read(ch, n_samples, interval_us, samples);

    uint8_t payload[5 + 2 * HN_ADC_MAX_SAMPLES];
    hn_put_u16(&payload[0], HN_STATUS_OK);
    hn_put_u16(&payload[2], (uint16_t)HN_ADC_VREF_MV);
    payload[4] = n_samples;
    for (uint8_t i = 0; i < n_samples; i++) {
        hn_put_u16(&payload[5 + 2u * i], samples[i]);
    }
    hn_usb_send_response(f->type, f->seq, payload, (uint16_t)(5u + 2u * n_samples));
}

/*---- Entry points -------------------------------------------------*/

void hn_dispatch_frame(const hn_frame_t *frame, uint8_t source_ep) {
    if (frame == NULL) {
        return;
    }

    /* Host-to-device traffic is always request frames (FLAGS = 0). */
    if (frame->flags != 0) {
        reply_status(frame->type, frame->seq, HN_STATUS_EINVAL);
        return;
    }

    if ((frame->ver >> 4) != HN_PROTO_VER_MAJOR) {
        reply_status(frame->type, frame->seq, HN_STATUS_EVER);
        return;
    }

    /* PIO_OUT_DATA must use endpoint 0x02; every other command uses 0x01. */
    if (source_ep == HN_EP_DATA_OUT) {
        if (frame->type != HN_MSG_PIO_OUT_DATA) {
            reply_status(frame->type, frame->seq, HN_STATUS_EINVAL);
            return;
        }
    } else if (frame->type == HN_MSG_PIO_OUT_DATA) {
        reply_status(frame->type, frame->seq, HN_STATUS_EINVAL);
        return;
    }

    switch (frame->type) {
        case HN_MSG_HELLO:
            handle_hello(frame);
            break;
        case HN_MSG_GET_BOARD:
            handle_get_board(frame);
            break;
        case HN_MSG_GET_STATUS:
            handle_get_status(frame);
            break;
        case HN_MSG_RESET:
            handle_reset(frame);
            break;
        case HN_MSG_BOOTSEL:
            handle_bootsel(frame);
            break;
        case HN_MSG_GET_COUNTERS:
            handle_get_counters(frame);
            break;

        case HN_MSG_SET_PIN:
            handle_set_pin(frame);
            break;
        case HN_MSG_GET_PIN_STATE:
            handle_get_pin_state(frame);
            break;
        case HN_MSG_GPIO_WRITE:
            handle_gpio_write(frame);
            break;
        case HN_MSG_OUT_ARM:
            handle_out_arm(frame);
            break;

        case HN_MSG_PIO_IN_CFG:
            handle_pio_in_cfg(frame);
            break;
        case HN_MSG_PIO_IN_CTRL:
            handle_pio_in_ctrl(frame);
            break;

        case HN_MSG_PIO_OUT_CFG:
            handle_pio_out_cfg(frame);
            break;
        case HN_MSG_PIO_OUT_DATA:
            handle_pio_out_data(frame);
            break;
        case HN_MSG_PIO_OUT_CTRL:
            handle_pio_out_ctrl(frame);
            break;

        case HN_MSG_UART_CFG:
            handle_uart_cfg(frame);
            break;
        case HN_MSG_UART_CTRL:
            handle_uart_ctrl(frame);
            break;

        case HN_MSG_ADC_READ:
            handle_adc_read(frame);
            break;

        default:
            reply_status(frame->type, frame->seq, HN_STATUS_EUNSUPPORTED);
            break;
    }
}

void hn_dispatch_task(void) {
    if (!s_reboot_pending) {
        return;
    }
    const uint32_t now_ms = to_ms_since_boot(get_absolute_time());
    if ((int32_t)(now_ms - s_reboot_at_ms) >= 0) {
        s_reboot_pending = false;
        if (s_reboot_bootsel) {
            s_reboot_bootsel = false;
            reset_usb_boot(0, 0); /* never returns */
        }
        watchdog_reboot(0, 0, 10);
    }
}
