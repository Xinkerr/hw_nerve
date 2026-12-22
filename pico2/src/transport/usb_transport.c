/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "transport/usb_transport.h"

#include <string.h>

#include "device/usbd_pvt.h"
#include "tusb.h"

#include "core/device_state.h"
#include "transport/dispatch.h"
#include "transport/frame.h"
#include "transport/protocol.h"

#define HN_USB_RHPORT 0

/*--------------------------------------------------------------------+
 * Byte ring buffer
 *--------------------------------------------------------------------*/
typedef struct {
    uint8_t *data;
    uint16_t size;
    uint16_t head;
    uint16_t count;
} hn_ring_t;

static void ring_init(hn_ring_t *r, uint8_t *buf, uint16_t size) {
    r->data = buf;
    r->size = size;
    r->head = 0;
    r->count = 0;
}

static void ring_clear(hn_ring_t *r) {
    r->head = 0;
    r->count = 0;
}

static uint16_t ring_free(const hn_ring_t *r) {
    return (uint16_t)(r->size - r->count);
}

static uint16_t ring_write(hn_ring_t *r, const uint8_t *src, uint16_t n) {
    if (n > ring_free(r)) {
        n = ring_free(r);
    }
    if (n == 0) {
        return 0;
    }
    uint16_t tail = (uint16_t)((r->head + r->count) % r->size);
    uint16_t first = (uint16_t)(r->size - tail);
    if (first > n) {
        first = n;
    }
    memcpy(r->data + tail, src, first);
    if (n > first) {
        memcpy(r->data, src + first, (size_t)(n - first));
    }
    r->count = (uint16_t)(r->count + n);
    return n;
}

static uint16_t ring_read(hn_ring_t *r, uint8_t *dst, uint16_t n) {
    if (n > r->count) {
        n = r->count;
    }
    if (n == 0) {
        return 0;
    }
    uint16_t first = (uint16_t)(r->size - r->head);
    if (first > n) {
        first = n;
    }
    memcpy(dst, r->data + r->head, first);
    if (n > first) {
        memcpy(dst + first, r->data, (size_t)(n - first));
    }
    r->head = (uint16_t)((r->head + n) % r->size);
    r->count = (uint16_t)(r->count - n);
    return n;
}

/*--------------------------------------------------------------------+
 * Transport state
 *--------------------------------------------------------------------*/
#define HN_RESP_RING_SIZE   4096u
#define HN_STREAM_RING_SIZE 8192u
/* Payload bytes per IN submission; TinyUSB/RP2040 DCD splits it into
 * multiple 64-byte full-speed packets so high-rate streams keep up. */
#define HN_TX_CHUNK_SIZE    1024u

static uint8_t s_resp_ring_buf[HN_RESP_RING_SIZE] CFG_TUSB_MEM_ALIGN;
static uint8_t s_stream_ring_buf[HN_STREAM_RING_SIZE] CFG_TUSB_MEM_ALIGN;
static hn_ring_t s_resp_ring;
static hn_ring_t s_stream_ring;

/* Scratch buffer for encoding a frame before copying it into a ring */
static uint8_t s_tx_scratch[HN_MAX_FRAME_LEN] CFG_TUSB_MEM_ALIGN;

static uint8_t s_rx_cmd_buf[HN_EP_SIZE] CFG_TUSB_MEM_ALIGN;
static uint8_t s_rx_data_buf[HN_EP_SIZE] CFG_TUSB_MEM_ALIGN;

static hn_frame_parser_t s_parser_cmd;
static hn_frame_parser_t s_parser_data;

static uint32_t s_samples_dropped;
static uint32_t s_usb_overflows;

typedef struct {
    uint8_t ep;
    uint8_t buf[HN_TX_CHUNK_SIZE] CFG_TUSB_MEM_ALIGN;
    uint16_t len;
    bool busy;
} hn_tx_ep_t;

static hn_tx_ep_t s_tx_resp = { .ep = HN_EP_RESP_IN };
static hn_tx_ep_t s_tx_stream = { .ep = HN_EP_STREAM_IN };

static struct {
    bool open;
    uint8_t ep_cmd_out;
    uint8_t ep_data_out;
    uint8_t ep_resp_in;
    uint8_t ep_stream_in;
} s_usb;

/*--------------------------------------------------------------------+
 * IN transfer pump
 *--------------------------------------------------------------------*/
static void tx_pump(hn_tx_ep_t *tx, hn_ring_t *ring) {
    if (!s_usb.open || tx->busy) {
        return;
    }
    if (tx->len == 0) {
        if (ring->count == 0) {
            return;
        }
        tx->len = ring_read(ring, tx->buf, HN_TX_CHUNK_SIZE);
    }
    if (!usbd_edpt_ready(HN_USB_RHPORT, tx->ep)) {
        return;
    }
    if (usbd_edpt_xfer(HN_USB_RHPORT, tx->ep, tx->buf, tx->len)) {
        tx->busy = true;
    }
}

/*--------------------------------------------------------------------+
 * Frame encode + queue
 *--------------------------------------------------------------------*/
static bool enqueue_frame(hn_ring_t *ring, uint8_t flags, uint8_t type,
                          uint16_t seq, const uint8_t *payload, uint16_t len,
                          bool count_overflow) {
    if (len > HN_MAX_PAYLOAD) {
        return false;
    }
    const uint32_t total = (uint32_t)HN_FRAME_OVERHEAD + len;
    if (ring_free(ring) < total) {
        if (count_overflow) {
            s_usb_overflows++;
        }
        return false;
    }
    const uint16_t n = hn_frame_encode(s_tx_scratch, sizeof(s_tx_scratch),
                                       flags, type, seq, payload, len);
    if (n == 0) {
        if (count_overflow) {
            s_usb_overflows++;
        }
        return false;
    }
    ring_write(ring, s_tx_scratch, n);
    return true;
}

bool hn_usb_send_response(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len) {
    const bool ok = enqueue_frame(&s_resp_ring, HN_FLAG_RESPONSE, type, seq, payload, len, true);
    tx_pump(&s_tx_resp, &s_resp_ring);
    return ok;
}

bool hn_usb_send_event(uint8_t type, const uint8_t *payload, uint16_t len) {
    const bool ok = enqueue_frame(&s_resp_ring, HN_FLAG_EVENT, type, 0, payload, len, true);
    tx_pump(&s_tx_resp, &s_resp_ring);
    return ok;
}

bool hn_usb_send_stream(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len) {
    /* A full stream ring is backpressure, not data loss: the capture engine
     * retries the same frame on the next task. */
    const bool ok = enqueue_frame(&s_stream_ring, 0x00, type, seq, payload, len, false);
    tx_pump(&s_tx_stream, &s_stream_ring);
    return ok;
}

/*--------------------------------------------------------------------+
 * RX frame callbacks
 *--------------------------------------------------------------------*/
static void on_cmd_frame(const hn_frame_t *frame, void *ctx) {
    (void)ctx;
    hn_dispatch_frame(frame, HN_EP_CMD_OUT);
}

static void on_data_frame(const hn_frame_t *frame, void *ctx) {
    (void)ctx;
    hn_dispatch_frame(frame, HN_EP_DATA_OUT);
}

/*--------------------------------------------------------------------+
 * Vendor application class driver (interface 0, 4 bulk endpoints)
 *--------------------------------------------------------------------*/
static void vendor_init(void) {
    memset(&s_usb, 0, sizeof(s_usb));
    s_tx_resp.busy = false;
    s_tx_resp.len = 0;
    s_tx_stream.busy = false;
    s_tx_stream.len = 0;
}

static bool vendor_deinit(void) {
    return true;
}

static void vendor_reset(uint8_t rhport) {
    (void)rhport;
    memset(&s_usb, 0, sizeof(s_usb));
    s_tx_resp.busy = false;
    s_tx_resp.len = 0;
    s_tx_stream.busy = false;
    s_tx_stream.len = 0;
    hn_parser_reset_rx(&s_parser_cmd);
    hn_parser_reset_rx(&s_parser_data);
    ring_clear(&s_resp_ring);
    ring_clear(&s_stream_ring);
}

static uint16_t vendor_open(uint8_t rhport, tusb_desc_interface_t const *desc_itf, uint16_t max_len) {
    if (desc_itf->bInterfaceClass != TUSB_CLASS_VENDOR_SPECIFIC) {
        return 0;
    }
    if (desc_itf->bInterfaceNumber != 0) {
        return 0;
    }
    if (max_len < sizeof(tusb_desc_interface_t)) {
        return 0;
    }

    const uint8_t n_eps = desc_itf->bNumEndpoints;
    const uint8_t *p = (const uint8_t *)desc_itf + sizeof(tusb_desc_interface_t);
    const uint8_t *end = (const uint8_t *)desc_itf + max_len;
    uint16_t consumed = sizeof(tusb_desc_interface_t);
    uint8_t seen = 0;

    /* First pass: validate endpoint descriptors */
    const uint8_t *scan = p;
    for (uint8_t i = 0; i < n_eps; i++) {
        if ((size_t)(end - scan) < sizeof(tusb_desc_endpoint_t)) {
            return 0;
        }
        if (scan[1] != TUSB_DESC_ENDPOINT || scan[0] < sizeof(tusb_desc_endpoint_t)) {
            return 0;
        }
        const tusb_desc_endpoint_t *ep = (const tusb_desc_endpoint_t *)scan;
        switch (ep->bEndpointAddress) {
            case HN_EP_CMD_OUT:  seen |= 0x01u; break;
            case HN_EP_DATA_OUT: seen |= 0x02u; break;
            case HN_EP_RESP_IN:  seen |= 0x04u; break;
            case HN_EP_STREAM_IN:seen |= 0x08u; break;
            default: return 0;
        }
        consumed = (uint16_t)(consumed + scan[0]);
        scan += scan[0];
    }
    if (seen != 0x0Fu) {
        return 0;
    }

    /* Second pass: open endpoints */
    p = (const uint8_t *)desc_itf + sizeof(tusb_desc_interface_t);
    for (uint8_t i = 0; i < n_eps; i++) {
        const tusb_desc_endpoint_t *ep = (const tusb_desc_endpoint_t *)p;
        if (!usbd_edpt_open(rhport, ep)) {
            return 0;
        }
        switch (ep->bEndpointAddress) {
            case HN_EP_CMD_OUT:  s_usb.ep_cmd_out = ep->bEndpointAddress; break;
            case HN_EP_DATA_OUT: s_usb.ep_data_out = ep->bEndpointAddress; break;
            case HN_EP_RESP_IN:  s_usb.ep_resp_in = ep->bEndpointAddress; break;
            case HN_EP_STREAM_IN:s_usb.ep_stream_in = ep->bEndpointAddress; break;
            default: return 0;
        }
        p += p[0];
    }

    hn_parser_reset_rx(&s_parser_cmd);
    hn_parser_reset_rx(&s_parser_data);

    s_usb.open = true;

    /* Arm OUT endpoints */
    usbd_edpt_xfer(rhport, s_usb.ep_cmd_out, s_rx_cmd_buf, HN_EP_SIZE);
    usbd_edpt_xfer(rhport, s_usb.ep_data_out, s_rx_data_buf, HN_EP_SIZE);

    /* Kick pending IN data */
    tx_pump(&s_tx_resp, &s_resp_ring);
    tx_pump(&s_tx_stream, &s_stream_ring);

    return consumed;
}

static bool vendor_control_xfer_cb(uint8_t rhport, uint8_t stage,
                                   tusb_control_request_t const *request) {
    /* Standard interface requests (GET_INTERFACE/SET_INTERFACE) are handled
     * by usbd fallback when we return false. Vendor requests are routed to
     * tud_vendor_control_xfer_cb() directly by TinyUSB. */
    (void)rhport;
    (void)stage;
    (void)request;
    return false;
}

static bool vendor_xfer_cb(uint8_t rhport, uint8_t ep_addr, xfer_result_t result,
                           uint32_t xferred_bytes) {
    if (ep_addr == s_usb.ep_cmd_out) {
        if (result == XFER_RESULT_SUCCESS && xferred_bytes > 0) {
            if (hn_parser_feed(&s_parser_cmd, s_rx_cmd_buf, xferred_bytes) > 0) {
                hn_device_set_last_error(HN_STATUS_ECRC);
            }
        }
        if (s_usb.open) {
            usbd_edpt_xfer(rhport, ep_addr, s_rx_cmd_buf, HN_EP_SIZE);
        }
    } else if (ep_addr == s_usb.ep_data_out) {
        if (result == XFER_RESULT_SUCCESS && xferred_bytes > 0) {
            if (hn_parser_feed(&s_parser_data, s_rx_data_buf, xferred_bytes) > 0) {
                hn_device_set_last_error(HN_STATUS_ECRC);
            }
        }
        if (s_usb.open) {
            usbd_edpt_xfer(rhport, ep_addr, s_rx_data_buf, HN_EP_SIZE);
        }
    } else if (ep_addr == s_usb.ep_resp_in) {
        s_tx_resp.busy = false;
        s_tx_resp.len = 0;
        tx_pump(&s_tx_resp, &s_resp_ring);
    } else if (ep_addr == s_usb.ep_stream_in) {
        s_tx_stream.busy = false;
        s_tx_stream.len = 0;
        tx_pump(&s_tx_stream, &s_stream_ring);
    }
    return true;
}

static usbd_class_driver_t const s_vendor_driver = {
    .name = "HN_VENDOR",
    .init = vendor_init,
    .deinit = vendor_deinit,
    .reset = vendor_reset,
    .open = vendor_open,
    .control_xfer_cb = vendor_control_xfer_cb,
    .xfer_cb = vendor_xfer_cb,
    .sof = NULL,
};

usbd_class_driver_t const *usbd_app_driver_get_cb(uint8_t *driver_count) {
    *driver_count = 1;
    return &s_vendor_driver;
}

/*--------------------------------------------------------------------+
 * Public API
 *--------------------------------------------------------------------*/
static void cdc_init_defaults(void);

void hn_usb_init(void) {
    ring_init(&s_resp_ring, s_resp_ring_buf, (uint16_t)sizeof(s_resp_ring_buf));
    ring_init(&s_stream_ring, s_stream_ring_buf, (uint16_t)sizeof(s_stream_ring_buf));
    hn_parser_init(&s_parser_cmd, on_cmd_frame, NULL);
    hn_parser_init(&s_parser_data, on_data_frame, NULL);
    s_samples_dropped = 0;
    s_usb_overflows = 0;
    cdc_init_defaults();

    tusb_rhport_init_t dev_init = {
        .role = TUSB_ROLE_DEVICE,
        .speed = TUSB_SPEED_FULL,
    };
    tusb_init(HN_USB_RHPORT, &dev_init);
}

void hn_usb_task(void) {
    tud_task();
    tx_pump(&s_tx_resp, &s_resp_ring);
    tx_pump(&s_tx_stream, &s_stream_ring);
}

bool hn_usb_mounted(void) {
    return tud_mounted() && s_usb.open;
}

void hn_usb_get_counters(hn_counters_t *out) {
    if (out == NULL) {
        return;
    }
    out->crc_errors = s_parser_cmd.crc_errors + s_parser_data.crc_errors;
    out->resyncs = s_parser_cmd.resyncs + s_parser_data.resyncs;
    out->samples_dropped = s_samples_dropped;
    out->usb_overflows = s_usb_overflows;
    out->last_error = hn_device_last_error();
}

void hn_usb_add_dropped_samples(uint32_t n) {
    s_samples_dropped += n;
}

uint32_t hn_usb_samples_dropped_total(void) {
    return s_samples_dropped;
}

void hn_usb_reset_protocol_state(void) {
    ring_clear(&s_resp_ring);
    ring_clear(&s_stream_ring);
    hn_parser_reset_counters(&s_parser_cmd);
    hn_parser_reset_counters(&s_parser_data);
    s_samples_dropped = 0;
    s_usb_overflows = 0;
}

/*--------------------------------------------------------------------+
 * TinyUSB device callbacks
 *--------------------------------------------------------------------*/
static void transport_clear_queues(void) {
    ring_clear(&s_resp_ring);
    ring_clear(&s_stream_ring);
    hn_parser_reset_rx(&s_parser_cmd);
    hn_parser_reset_rx(&s_parser_data);
    s_tx_resp.busy = false;
    s_tx_resp.len = 0;
    s_tx_stream.busy = false;
    s_tx_stream.len = 0;
    s_usb.open = false;
}

void tud_mount_cb(void) {
    /* Host configured the device. Nothing to do; host re-runs HELLO. */
}

void tud_umount_cb(void) {
    /* USB disconnected (or unconfigured): release everything. */
    transport_clear_queues();
    hn_device_safe_stop();
}

void tud_suspend_cb(bool remote_wakeup_en) {
    (void)remote_wakeup_en;
}

void tud_resume_cb(void) {
}

/*--------------------------------------------------------------------+
 * CDC (UART0/UART1 transparent bridge)
 *--------------------------------------------------------------------*/
static hn_line_coding_t s_line_coding[HN_UART_PORTS];
static hn_cdc_line_coding_cb_t s_line_coding_cb;

static void cdc_init_defaults(void) {
    for (uint8_t i = 0; i < HN_UART_PORTS; i++) {
        s_line_coding[i].baud = 115200;
        s_line_coding[i].data_bits = 8;
        s_line_coding[i].parity = 0; /* none */
        s_line_coding[i].stop_bits = 1;
        s_line_coding[i].valid = true;
    }
}

void tud_cdc_line_coding_cb(uint8_t itf, cdc_line_coding_t const *p_line_coding) {
    if (itf >= HN_UART_PORTS || p_line_coding == NULL) {
        return;
    }
    hn_line_coding_t c;
    c.baud = p_line_coding->bit_rate;
    c.data_bits = p_line_coding->data_bits;
    /* CDC: 0=none 1=odd 2=even ... -> protocol: 0=none 1=even 2=odd */
    if (p_line_coding->parity == 1) {
        c.parity = 2;
    } else if (p_line_coding->parity == 2) {
        c.parity = 1;
    } else {
        c.parity = 0;
    }
    /* CDC stop_bits: 0=1 stop, 1=1.5, 2=2 stop */
    c.stop_bits = (p_line_coding->stop_bits == 2) ? 2 : 1;
    c.valid = true;

    s_line_coding[itf] = c;
    if (s_line_coding_cb != NULL) {
        s_line_coding_cb(itf, &c);
    }
}

uint32_t hn_usb_cdc_read(uint8_t port, void *buf, uint32_t len) {
    if (port >= HN_UART_PORTS || buf == NULL || len == 0) {
        return 0;
    }
    return tud_cdc_n_read(port, buf, len);
}

uint32_t hn_usb_cdc_read_available(uint8_t port) {
    if (port >= HN_UART_PORTS) {
        return 0;
    }
    return tud_cdc_n_available(port);
}

uint32_t hn_usb_cdc_write(uint8_t port, const void *buf, uint32_t len) {
    if (port >= HN_UART_PORTS || buf == NULL || len == 0) {
        return 0;
    }
    const uint32_t written = tud_cdc_n_write(port, buf, len);
    if (written > 0) {
        tud_cdc_n_write_flush(port);
    }
    return written;
}

uint32_t hn_usb_cdc_write_available(uint8_t port) {
    if (port >= HN_UART_PORTS) {
        return 0;
    }
    return tud_cdc_n_write_available(port);
}

bool hn_usb_cdc_connected(uint8_t port) {
    if (port >= HN_UART_PORTS) {
        return false;
    }
    return tud_cdc_n_ready(port);
}

bool hn_usb_cdc_get_line_coding(uint8_t port, hn_line_coding_t *out) {
    if (port >= HN_UART_PORTS || out == NULL) {
        return false;
    }
    *out = s_line_coding[port];
    return out->valid;
}

void hn_usb_cdc_set_line_coding(uint8_t port, const hn_line_coding_t *coding) {
    if (port >= HN_UART_PORTS || coding == NULL) {
        return;
    }
    s_line_coding[port] = *coding;
}

void hn_usb_cdc_set_line_coding_cb(hn_cdc_line_coding_cb_t cb) {
    s_line_coding_cb = cb;
}
