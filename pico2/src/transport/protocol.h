/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_PROTOCOL_H_
#define HN_PROTOCOL_H_

#include <stdint.h>

/* Protocol version (see docs/spec.md) */
#define HN_PROTO_VER        0x11u
#define HN_PROTO_VER_MAJOR  (HN_PROTO_VER >> 4)
#define HN_PROTO_VER_MINOR  (HN_PROTO_VER & 0x0Fu)

/* Firmware version: major << 16 | minor << 8 | patch */
#define HN_FW_VERSION_MAJOR 1u
#define HN_FW_VERSION_MINOR 0u
#define HN_FW_VERSION_PATCH 0u
#define HN_FW_VERSION       ((HN_FW_VERSION_MAJOR << 16) | \
                             (HN_FW_VERSION_MINOR << 8)  | \
                             (HN_FW_VERSION_PATCH))

/* Board ID */
#define HN_BOARD_ID_PICO2   0x0001u

/* Frame layout */
#define HN_MAGIC0           0xA5u
#define HN_MAGIC1           0x5Au
#define HN_FRAME_HDR_LEN    9u
#define HN_FRAME_CRC_LEN    2u
#define HN_FRAME_OVERHEAD   (HN_FRAME_HDR_LEN + HN_FRAME_CRC_LEN)
#define HN_MAX_PAYLOAD      512u
#define HN_MAX_FRAME_LEN    (HN_FRAME_OVERHEAD + HN_MAX_PAYLOAD)

/* Frame flags */
#define HN_FLAG_RESPONSE    0x01u
#define HN_FLAG_EVENT       0x02u

/* Vendor interface endpoints */
#define HN_EP_CMD_OUT       0x01u   /* host -> device: commands / config */
#define HN_EP_DATA_OUT      0x02u   /* host -> device: PIO output records */
#define HN_EP_RESP_IN       0x81u   /* device -> host: responses / events */
#define HN_EP_STREAM_IN     0x82u   /* device -> host: capture stream */
#define HN_EP_SIZE          64u     /* full-speed bulk max packet size */

/* Status codes */
typedef enum {
    HN_STATUS_OK           = 0,
    HN_STATUS_EINVAL       = 1,
    HN_STATUS_EBUSY        = 2,
    HN_STATUS_ENOTENABLED  = 3,
    HN_STATUS_EUNSUPPORTED = 4,
    HN_STATUS_EOVERFLOW    = 5,
    HN_STATUS_ETIMEDOUT    = 6,
    HN_STATUS_ECRC         = 7,
    HN_STATUS_EVER         = 8,
    HN_STATUS_EAGAIN       = 9,
    HN_STATUS_EIO          = 10,
    HN_STATUS_EPERM        = 11,
} hn_status_t;

/* Message types */
typedef enum {
    /* System */
    HN_MSG_HELLO        = 0x01,
    HN_MSG_GET_BOARD    = 0x02,
    HN_MSG_GET_STATUS   = 0x03,
    HN_MSG_RESET        = 0x04,
    HN_MSG_BOOTSEL      = 0x05, /* stop, reply OK, then reboot into ROM USB boot */
    HN_MSG_GET_COUNTERS = 0x09,
    /* Pin */
    HN_MSG_SET_PIN        = 0x10,
    HN_MSG_GET_PIN_STATE  = 0x11,
    HN_MSG_GPIO_WRITE     = 0x12,
    HN_MSG_OUT_ARM        = 0x13,
    /* PIO input */
    HN_MSG_PIO_IN_CFG   = 0x20,
    HN_MSG_PIO_IN_CTRL  = 0x21,
    /* PIO output */
    HN_MSG_PIO_OUT_CFG  = 0x22,
    HN_MSG_PIO_OUT_DATA = 0x23,
    HN_MSG_PIO_OUT_CTRL = 0x24,
    /* UART */
    HN_MSG_UART_CFG     = 0x30,
    HN_MSG_UART_CTRL    = 0x31,
    /* ADC */
    HN_MSG_ADC_READ     = 0x40,
    /* Streams (device -> host) */
    HN_MSG_STREAM_SAMPLE = 0x82,
    HN_MSG_STREAM_END    = 0x84,
    /* Events (device -> host) */
    HN_MSG_EVT_TRIGGER   = 0x91,
    HN_MSG_EVT_ERROR     = 0x92,
    HN_MSG_EVT_PLAY_DONE = 0x93,
} hn_msg_type_t;

/* Pin functions (SET_PIN.function) */
typedef enum {
    HN_FUNC_GPIO     = 0,
    HN_FUNC_PIO_IN   = 1,
    HN_FUNC_PIO_OUT  = 2,
    HN_FUNC_ADC      = 3,
    HN_FUNC_UART0_TX = 4,
    HN_FUNC_UART0_RX = 5,
    HN_FUNC_UART1_TX = 6,
    HN_FUNC_UART1_RX = 7,
} hn_pin_function_t;

/* Pin electrical modes (SET_PIN.mode) */
typedef enum {
    HN_MODE_IN_HIZ     = 0,
    HN_MODE_IN_PULLUP  = 1,
    HN_MODE_IN_PULLDN  = 2,
    HN_MODE_OUT_WEAK   = 3, /* push-pull 2 mA */
    HN_MODE_OUT_STRONG = 4, /* push-pull 12 mA */
    HN_MODE_OUT_OD     = 5, /* open-drain 12 mA */
    HN_MODE_ANALOG     = 6,
} hn_pin_mode_t;

/* Trigger types */
typedef enum {
    HN_TRIG_NONE    = 0,
    HN_TRIG_RISING  = 1,
    HN_TRIG_FALLING = 2,
    HN_TRIG_EDGE    = 3,
} hn_trigger_type_t;

/* Control actions */
typedef enum {
    HN_ACTION_STOP  = 0,
    HN_ACTION_START = 1,
} hn_action_t;

/* Little-endian helpers (wire format is always little-endian) */
static inline uint16_t hn_get_u16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static inline uint32_t hn_get_u32(const uint8_t *p) {
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static inline void hn_put_u16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

static inline void hn_put_u32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

#endif /* HN_PROTOCOL_H_ */
