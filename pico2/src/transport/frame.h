/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_FRAME_H_
#define HN_FRAME_H_

#include <stddef.h>
#include <stdint.h>

#include "transport/protocol.h"

typedef struct {
    uint8_t ver;
    uint8_t flags;
    uint8_t type;
    uint16_t seq;
    uint16_t len;
    const uint8_t *payload; /* valid only during the callback */
} hn_frame_t;

typedef void (*hn_frame_cb_t)(const hn_frame_t *frame, void *ctx);

/* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF */
uint16_t hn_crc16(const uint8_t *data, size_t len);

/*
 * Encode a complete frame into `out`.
 * Returns the number of bytes written, or 0 on error (bad length / buffer too small).
 * CRC covers VER..PAYLOAD (i.e. everything after the 2-byte magic).
 */
uint16_t hn_frame_encode(uint8_t *out, size_t out_cap,
                         uint8_t flags, uint8_t type, uint16_t seq,
                         const uint8_t *payload, uint16_t len);

typedef struct {
    hn_frame_cb_t cb;
    void *ctx;

    uint8_t buf[HN_MAX_FRAME_LEN];
    uint16_t len;

    /* Link counters, accumulated until reset by the caller */
    uint32_t crc_errors;
    uint32_t resyncs;
    uint32_t frames_ok;
} hn_frame_parser_t;

void hn_parser_init(hn_frame_parser_t *p, hn_frame_cb_t cb, void *ctx);

/* Drop any partial frame; counters are kept */
void hn_parser_reset_rx(hn_frame_parser_t *p);

/* Reset counters and partial frame */
void hn_parser_reset_counters(hn_frame_parser_t *p);

/*
 * Feed received bytes into the parser. Complete valid frames are delivered via cb.
 * Returns the number of CRC errors detected while processing this chunk.
 */
uint32_t hn_parser_feed(hn_frame_parser_t *p, const uint8_t *data, size_t len);

#endif /* HN_FRAME_H_ */
