/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_USB_TRANSPORT_H_
#define HN_USB_TRANSPORT_H_

#include <stdbool.h>
#include <stdint.h>

#define HN_UART_PORTS 2u

/* UART line coding in protocol semantics (see UART_CFG): parity 0=none 1=even 2=odd */
typedef struct {
    uint32_t baud;
    uint8_t data_bits;
    uint8_t parity;
    uint8_t stop_bits;
    bool valid;
} hn_line_coding_t;

typedef struct {
    uint32_t crc_errors;
    uint32_t resyncs;
    uint32_t samples_dropped;
    uint32_t usb_overflows;
    uint16_t last_error;
} hn_counters_t;

typedef void (*hn_cdc_line_coding_cb_t)(uint8_t port, const hn_line_coding_t *coding);

/* Initialize rings/parsers and start the TinyUSB device stack. */
void hn_usb_init(void);

/* Pump TinyUSB events and pending IN transfers; call from the main loop. */
void hn_usb_task(void);

bool hn_usb_mounted(void);

/* Queue frames for transmission (non-blocking, returns false if the ring is full). */
bool hn_usb_send_response(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len);
bool hn_usb_send_event(uint8_t type, const uint8_t *payload, uint16_t len);
bool hn_usb_send_stream(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len);

void hn_usb_get_counters(hn_counters_t *out);
void hn_usb_add_dropped_samples(uint32_t n);
uint32_t hn_usb_samples_dropped_total(void);

/* RESET command: drop queues/partial frames and zero link counters. */
void hn_usb_reset_protocol_state(void);

/* CDC (UART0 / UART1 transparent bridge) */
uint32_t hn_usb_cdc_read(uint8_t port, void *buf, uint32_t len);
uint32_t hn_usb_cdc_read_available(uint8_t port);
uint32_t hn_usb_cdc_write(uint8_t port, const void *buf, uint32_t len);
uint32_t hn_usb_cdc_write_available(uint8_t port);
bool hn_usb_cdc_connected(uint8_t port);
bool hn_usb_cdc_get_line_coding(uint8_t port, hn_line_coding_t *out);
void hn_usb_cdc_set_line_coding(uint8_t port, const hn_line_coding_t *coding);
void hn_usb_cdc_set_line_coding_cb(hn_cdc_line_coding_cb_t cb);

#endif /* HN_USB_TRANSPORT_H_ */
