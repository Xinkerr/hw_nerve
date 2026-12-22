/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "transport/frame.h"

#include <string.h>

uint16_t hn_crc16(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFu;
    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++) {
            if (crc & 0x8000u) {
                crc = (uint16_t)((crc << 1) ^ 0x1021u);
            } else {
                crc = (uint16_t)(crc << 1);
            }
        }
    }
    return crc;
}

uint16_t hn_frame_encode(uint8_t *out, size_t out_cap,
                         uint8_t flags, uint8_t type, uint16_t seq,
                         const uint8_t *payload, uint16_t len) {
    if (out == NULL || len > HN_MAX_PAYLOAD) {
        return 0;
    }
    const size_t total = (size_t)HN_FRAME_OVERHEAD + len;
    if (out_cap < total) {
        return 0;
    }

    out[0] = HN_MAGIC0;
    out[1] = HN_MAGIC1;
    out[2] = HN_PROTO_VER;
    out[3] = flags;
    out[4] = type;
    hn_put_u16(&out[5], seq);
    hn_put_u16(&out[7], len);
    if (len > 0 && payload != NULL) {
        memcpy(&out[HN_FRAME_HDR_LEN], payload, len);
    } else if (len > 0) {
        return 0;
    }

    const uint16_t crc = hn_crc16(&out[2], (size_t)(7u + len));
    hn_put_u16(&out[HN_FRAME_HDR_LEN + len], crc);
    return (uint16_t)total;
}

void hn_parser_init(hn_frame_parser_t *p, hn_frame_cb_t cb, void *ctx) {
    memset(p, 0, sizeof(*p));
    p->cb = cb;
    p->ctx = ctx;
}

void hn_parser_reset_rx(hn_frame_parser_t *p) {
    p->len = 0;
}

void hn_parser_reset_counters(hn_frame_parser_t *p) {
    p->len = 0;
    p->crc_errors = 0;
    p->resyncs = 0;
    p->frames_ok = 0;
}

static void parser_drop(hn_frame_parser_t *p, uint16_t n) {
    if (n >= p->len) {
        p->len = 0;
        return;
    }
    memmove(p->buf, p->buf + n, (size_t)(p->len - n));
    p->len = (uint16_t)(p->len - n);
}

static uint32_t parser_process(hn_frame_parser_t *p) {
    uint32_t crc_errors = 0;

    while (p->len > 0) {
        /* Hunt for the sync marker A5 5A */
        uint16_t i = 0;
        while ((uint16_t)(i + 1u) < p->len) {
            if (p->buf[i] == HN_MAGIC0 && p->buf[i + 1u] == HN_MAGIC1) {
                break;
            }
            i++;
        }

        if ((uint16_t)(i + 1u) >= p->len) {
            /* No marker in buffer. Keep a trailing A5 in case the next byte is 5A. */
            uint16_t keep = (p->buf[p->len - 1u] == HN_MAGIC0) ? 1u : 0u;
            uint16_t drop = (uint16_t)(p->len - keep);
            if (drop > 0) {
                parser_drop(p, drop);
                p->resyncs++;
            }
            break;
        }

        if (i > 0) {
            parser_drop(p, i);
            p->resyncs++;
        }

        /* Buffer now starts with A5 5A */
        if (p->len < HN_FRAME_HDR_LEN) {
            break; /* wait for header */
        }

        const uint16_t plen = hn_get_u16(&p->buf[7]);
        if (plen > HN_MAX_PAYLOAD) {
            p->resyncs++;
            parser_drop(p, 1);
            continue;
        }

        const uint16_t total = (uint16_t)(HN_FRAME_OVERHEAD + plen);
        if (p->len < total) {
            break; /* wait for rest of frame */
        }

        const uint16_t crc_rx = hn_get_u16(&p->buf[HN_FRAME_HDR_LEN + plen]);
        const uint16_t crc_calc = hn_crc16(&p->buf[2], (size_t)(7u + plen));
        if (crc_rx != crc_calc) {
            p->crc_errors++;
            crc_errors++;
            p->resyncs++;
            parser_drop(p, 1);
            continue;
        }

        hn_frame_t frame;
        frame.ver = p->buf[2];
        frame.flags = p->buf[3];
        frame.type = p->buf[4];
        frame.seq = hn_get_u16(&p->buf[5]);
        frame.len = plen;
        frame.payload = &p->buf[HN_FRAME_HDR_LEN];

        p->frames_ok++;
        if (p->cb != NULL) {
            p->cb(&frame, p->ctx);
        }

        /* Note: callback may have reset the parser (e.g. RESET command). */
        if (p->len >= total) {
            parser_drop(p, total);
        } else {
            p->len = 0;
        }
    }

    return crc_errors;
}

uint32_t hn_parser_feed(hn_frame_parser_t *p, const uint8_t *data, size_t len) {
    uint32_t crc_errors = 0;

    while (len > 0) {
        if (p->len >= sizeof(p->buf)) {
            /* Should not happen with a valid header, drop a byte to make progress */
            parser_drop(p, 1);
            p->resyncs++;
        }
        const size_t space = sizeof(p->buf) - p->len;
        const size_t chunk = (len < space) ? len : space;
        memcpy(&p->buf[p->len], data, chunk);
        p->len = (uint16_t)(p->len + chunk);
        data += chunk;
        len -= chunk;

        crc_errors += parser_process(p);
    }

    return crc_errors;
}
