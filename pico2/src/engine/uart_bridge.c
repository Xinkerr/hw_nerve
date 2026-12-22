/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "engine/uart_bridge.h"

#include <string.h>

#include "hardware/clocks.h"
#include "hardware/uart.h"

#include "core/pin_mgr.h"
#include "transport/usb_transport.h"

#define HN_UART_BUF_SIZE   512u
#define HN_UART_CHUNK_SIZE 64u

typedef struct {
    uint8_t data[HN_UART_BUF_SIZE];
    uint16_t head;
    uint16_t count;
} uart_ring_t;

typedef struct {
    bool enabled;
    hn_line_coding_t coding;
    uart_inst_t *hw;
    uart_ring_t rx; /* UART RX -> CDC IN */
    uart_ring_t tx; /* CDC OUT -> UART TX */
} uart_port_t;

static uart_port_t s_uarts[HN_UART_PORTS];

static void ring_reset(uart_ring_t *r) {
    r->head = 0;
    r->count = 0;
}

static uint16_t ring_free(const uart_ring_t *r) {
    return (uint16_t)(HN_UART_BUF_SIZE - r->count);
}

static void ring_push(uart_ring_t *r, uint8_t b) {
    if (r->count >= HN_UART_BUF_SIZE) {
        return;
    }
    uint16_t tail = (uint16_t)((r->head + r->count) % HN_UART_BUF_SIZE);
    r->data[tail] = b;
    r->count++;
}

static void ring_write(uart_ring_t *r, const uint8_t *src, uint16_t n) {
    for (uint16_t i = 0; i < n; i++) {
        ring_push(r, src[i]);
    }
}

/* Copy up to n bytes from the front without consuming. */
static uint16_t ring_peek(const uart_ring_t *r, uint8_t *dst, uint16_t n) {
    if (n > r->count) {
        n = r->count;
    }
    uint16_t first = (uint16_t)(HN_UART_BUF_SIZE - r->head);
    if (first > n) {
        first = n;
    }
    memcpy(dst, r->data + r->head, first);
    if (n > first) {
        memcpy(dst + first, r->data, (size_t)(n - first));
    }
    return n;
}

static void ring_consume(uart_ring_t *r, uint16_t n) {
    if (n >= r->count) {
        r->head = 0;
        r->count = 0;
        return;
    }
    r->head = (uint16_t)((r->head + n) % HN_UART_BUF_SIZE);
    r->count = (uint16_t)(r->count - n);
}

static uint8_t ring_pop(uart_ring_t *r) {
    uint8_t b = r->data[r->head];
    r->head = (uint16_t)((r->head + 1u) % HN_UART_BUF_SIZE);
    r->count--;
    return b;
}

static void uart_coding_default(hn_line_coding_t *c) {
    c->baud = 115200;
    c->data_bits = 8;
    c->parity = 0; /* none */
    c->stop_bits = 1;
    c->valid = true;
}

static uart_parity_t to_hw_parity(uint8_t parity) {
    switch (parity) {
        case 1:
            return UART_PARITY_EVEN;
        case 2:
            return UART_PARITY_ODD;
        default:
            return UART_PARITY_NONE;
    }
}

static uint32_t uart_calc_actual_baud(uint32_t baud) {
    const uint32_t clk = clock_get_hz(clk_peri);
    /* Mirror hardware_uart's uart_set_baudrate() divisor computation. */
    const uint32_t div = (8u * clk / baud) + 1u;
    uint32_t ibrd = div >> 7;
    uint32_t fbrd;
    if (ibrd == 0) {
        ibrd = 1;
        fbrd = 0;
    } else if (ibrd >= 65535) {
        ibrd = 65535;
        fbrd = 0;
    } else {
        fbrd = (div & 0x7Fu) >> 1;
    }
    const uint64_t denom = (uint64_t)ibrd * 64u + fbrd;
    if (denom == 0) {
        return 0;
    }
    /* baud = clk / (16 * (ibrd + fbrd/64)) */
    return (uint32_t)(((uint64_t)clk * 4u + denom / 2u) / denom);
}

static void uart_apply_coding(uint8_t port) {
    uart_port_t *p = &s_uarts[port];
    uart_set_baudrate(p->hw, p->coding.baud);
    uart_set_format(p->hw, p->coding.data_bits, p->coding.stop_bits,
                    to_hw_parity(p->coding.parity));
    uart_set_fifo_enabled(p->hw, true);
}

/* CDC SET_LINE_CODING callback (last writer wins). */
static void on_cdc_line_coding(uint8_t port, const hn_line_coding_t *coding) {
    if (port >= HN_UART_PORTS) {
        return;
    }
    s_uarts[port].coding = *coding;
    if (s_uarts[port].enabled) {
        uart_apply_coding(port);
    }
}

void hn_uart_init(void) {
    s_uarts[0].hw = uart0;
    s_uarts[1].hw = uart1;
    for (uint8_t i = 0; i < HN_UART_PORTS; i++) {
        s_uarts[i].enabled = false;
        uart_coding_default(&s_uarts[i].coding);
        ring_reset(&s_uarts[i].rx);
        ring_reset(&s_uarts[i].tx);
        hn_usb_cdc_set_line_coding(i, &s_uarts[i].coding);
    }
    hn_usb_cdc_set_line_coding_cb(on_cdc_line_coding);
}

hn_status_t hn_uart_cfg(uint8_t port, uint8_t data_bits, uint8_t parity,
                        uint8_t stop_bits, uint32_t baud, uint32_t *actual_baud) {
    if (port >= HN_UART_PORTS) {
        return HN_STATUS_EINVAL;
    }
    /* PL011 supports 5..8 data bits; 9 is not representable in LCR_H.WLEN. */
    if (data_bits < 5 || data_bits > 8) {
        return HN_STATUS_EINVAL;
    }
    if (parity > 2 || (stop_bits != 1 && stop_bits != 2)) {
        return HN_STATUS_EINVAL;
    }
    if (baud == 0 || baud > 3000000u) {
        return HN_STATUS_EINVAL;
    }

    hn_line_coding_t c;
    c.baud = baud;
    c.data_bits = data_bits;
    c.parity = parity;
    c.stop_bits = stop_bits;
    c.valid = true;

    s_uarts[port].coding = c;
    /* Keep CDC line coding store in sync (last writer wins). */
    hn_usb_cdc_set_line_coding(port, &c);
    if (s_uarts[port].enabled) {
        uart_apply_coding(port);
    }
    if (actual_baud != NULL) {
        *actual_baud = uart_calc_actual_baud(baud);
    }
    return HN_STATUS_OK;
}

hn_status_t hn_uart_ctrl(uint8_t port, bool enable) {
    if (port >= HN_UART_PORTS) {
        return HN_STATUS_EINVAL;
    }
    uart_port_t *p = &s_uarts[port];
    if (enable) {
        if (!hn_pin_has_uart(port)) {
            return HN_STATUS_ENOTENABLED;
        }
        uart_init(p->hw, p->coding.baud);
        uart_set_format(p->hw, p->coding.data_bits, p->coding.stop_bits,
                        to_hw_parity(p->coding.parity));
        uart_set_fifo_enabled(p->hw, true);
        ring_reset(&p->rx);
        ring_reset(&p->tx);
        p->enabled = true;
    } else {
        if (p->enabled) {
            uart_deinit(p->hw);
        }
        ring_reset(&p->rx);
        ring_reset(&p->tx);
        p->enabled = false;
    }
    return HN_STATUS_OK;
}

void hn_uart_task(void) {
    for (uint8_t port = 0; port < HN_UART_PORTS; port++) {
        uart_port_t *p = &s_uarts[port];
        if (!p->enabled) {
            continue;
        }
        uart_inst_t *u = p->hw;

        /* 1. Drain UART RX FIFO into the RX buffer first (avoid overrun). */
        while (uart_is_readable(u) && ring_free(&p->rx) > 0) {
            ring_push(&p->rx, (uint8_t)uart_getc(u));
        }

        /* 2. UART RX buffer -> CDC IN (chunked). */
        uint8_t chunk[HN_UART_CHUNK_SIZE];
        while (p->rx.count > 0) {
            uint32_t cdc_space = hn_usb_cdc_write_available(port);
            if (cdc_space == 0) {
                break;
            }
            uint16_t n = ring_peek(&p->rx, chunk, HN_UART_CHUNK_SIZE);
            if (cdc_space < n) {
                n = (uint16_t)cdc_space;
            }
            if (n == 0) {
                break;
            }
            uint32_t written = hn_usb_cdc_write(port, chunk, n);
            if (written == 0) {
                break;
            }
            ring_consume(&p->rx, (uint16_t)written);
        }

        /* 3. CDC OUT -> TX buffer (chunked). */
        while (ring_free(&p->tx) > 0) {
            uint32_t cdc_avail = hn_usb_cdc_read_available(port);
            if (cdc_avail == 0) {
                break;
            }
            uint16_t n = (uint16_t)(cdc_avail < ring_free(&p->tx)
                                            ? cdc_avail : ring_free(&p->tx));
            if (n > HN_UART_CHUNK_SIZE) {
                n = HN_UART_CHUNK_SIZE;
            }
            uint32_t got = hn_usb_cdc_read(port, chunk, n);
            if (got == 0) {
                break;
            }
            ring_write(&p->tx, chunk, (uint16_t)got);
            if (got < n) {
                break;
            }
        }

        /* 4. TX buffer -> UART TX FIFO. */
        while (p->tx.count > 0 && uart_is_writable(u)) {
            uart_putc_raw(u, (char)ring_pop(&p->tx));
        }
    }
}

void hn_uart_reset(void) {
    for (uint8_t port = 0; port < HN_UART_PORTS; port++) {
        if (s_uarts[port].enabled) {
            uart_deinit(s_uarts[port].hw);
        }
        s_uarts[port].enabled = false;
        ring_reset(&s_uarts[port].rx);
        ring_reset(&s_uarts[port].tx);
        uart_coding_default(&s_uarts[port].coding);
        hn_usb_cdc_set_line_coding(port, &s_uarts[port].coding);
    }
}
