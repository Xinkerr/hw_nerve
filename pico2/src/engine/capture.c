/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "engine/capture.h"

#include <stdbool.h>
#include <string.h>

#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/pio.h"
#include "pico/time.h"

#include "core/device_state.h"
#include "core/pin_mgr.h"
#include "sample_capture.pio.h"
#include "transport/usb_transport.h"

#define HN_CAP_RING_BYTES (256u * 1024u)
#define HN_CAP_RING_MASK  (HN_CAP_RING_BYTES - 1u)
#define HN_CAP_DMA_BYTES  32768u
#define HN_CAP_DMA_MASK   (HN_CAP_DMA_BYTES - 1u)
#define HN_CAP_DMA_RING_BITS 15u /* log2(HN_CAP_DMA_BYTES) */
#define HN_CAP_STREAM_PAYLOAD_MAX 512u
#define HN_CAP_MAX_PINS 32u

static uint8_t s_cap_ring[HN_CAP_RING_BYTES] __attribute__((aligned(4)));
static uint8_t s_dma_ring[HN_CAP_DMA_BYTES] __attribute__((aligned(HN_CAP_DMA_BYTES)));

typedef struct {
    bool configured;
    bool running;        /* session active (sampling and/or draining) */
    bool sampling;       /* SM + DMA running */
    bool streaming;      /* samples are being emitted to STREAM_SAMPLE */
    bool triggered;      /* trigger satisfied (always true for trigger_type=0) */
    bool stop_requested; /* manual stop: drain ring then STREAM_END */
    bool end_sent;

    /* configuration */
    uint8_t n_pins;
    uint8_t pins[HN_CAP_MAX_PINS];
    uint8_t base;
    uint8_t width;
    uint8_t bps;         /* bytes per sample: 1..4 */
    uint8_t trig_type;
    uint8_t trig_pin;
    uint8_t trig_byte_off;
    uint8_t trig_bit_mask;
    uint32_t pretrigger_us;
    uint32_t max_duration_us;
    uint32_t actual_rate;
    uint32_t pretrigger_samples;
    uint32_t post_samples;
    uint8_t loop_cycles; /* 2 (fast) or 3 (slow) */
    uint32_t clkdiv_q8;

    /* hardware */
    uint8_t sm;
    int dma_chan;
    bool hw_claimed;
    bool prog_loaded;
    uint8_t prog_offset;

    /* capture ring (byte FIFO, always sample-aligned) */
    uint32_t ring_head;
    uint32_t ring_count;
    uint32_t ring_first_sample; /* absolute index of sample at ring_head */

    /* session counters */
    uint32_t total_samples;
    uint32_t sent_samples;
    uint32_t dropped_samples;
    uint32_t dma_read_off;

    /* trigger detection */
    bool have_prev;
    uint8_t prev_level;

    /* stream sender */
    uint32_t stream_seq;
    uint32_t trigger_sample_index;
    uint32_t stream_end_index; /* absolute exclusive sample index; 0 = unbounded */
    uint32_t last_evt_ms;
    uint32_t last_frame_ms;
} hn_cap_state_t;

static hn_cap_state_t s_cap;

void hn_capture_init(void) {
    memset(&s_cap, 0, sizeof(s_cap));
    s_cap.dma_chan = -1;
}

static inline bool cap_bounded(void) {
    return s_cap.stream_end_index != 0;
}

static void cap_stop_sampling(void) {
    if (!s_cap.sampling) {
        return;
    }
    PIO pio = pio0;
    pio_sm_set_enabled(pio, s_cap.sm, false);
    if (s_cap.dma_chan >= 0) {
        dma_channel_abort((uint)s_cap.dma_chan);
    }
    s_cap.sampling = false;
}

static void cap_release_hw(void) {
    if (!s_cap.hw_claimed) {
        return;
    }
    cap_stop_sampling();
    PIO pio = pio0;
    if (s_cap.dma_chan >= 0) {
        dma_channel_abort((uint)s_cap.dma_chan);
        dma_channel_unclaim((uint)s_cap.dma_chan);
        s_cap.dma_chan = -1;
    }
    if (s_cap.prog_loaded) {
        if (s_cap.loop_cycles == 2) {
            pio_remove_program(pio, &sample_capture_fast_program, s_cap.prog_offset);
        } else {
            pio_remove_program(pio, &sample_capture_slow_program, s_cap.prog_offset);
        }
        s_cap.prog_loaded = false;
    }
    pio_sm_unclaim(pio, s_cap.sm);
    s_cap.hw_claimed = false;
}

/*
 * Append `n_samples` samples starting at DMA ring offset `dma_off` to the
 * capture ring. If the ring is full, evict oldest whole samples; returns the
 * number of evicted samples when `count_drops` is set (streaming mode).
 */
static uint32_t ring_append_from_dma(uint32_t dma_off, uint32_t n_samples, bool count_drops) {
    const uint32_t need = n_samples * s_cap.bps;
    if (need == 0) {
        return 0;
    }
    if (need > HN_CAP_RING_BYTES) {
        /* Defensive: cannot happen with the 32 KB DMA ring. */
        n_samples = HN_CAP_RING_BYTES / s_cap.bps;
    }
    const uint32_t need_bytes = n_samples * s_cap.bps;

    uint32_t dropped = 0;
    if (HN_CAP_RING_BYTES - s_cap.ring_count < need_bytes) {
        const uint32_t deficit = need_bytes - (HN_CAP_RING_BYTES - s_cap.ring_count);
        uint32_t evict_samples = (deficit + s_cap.bps - 1u) / s_cap.bps;
        if (evict_samples > s_cap.ring_count / s_cap.bps) {
            evict_samples = s_cap.ring_count / s_cap.bps;
        }
        const uint32_t evict_bytes = evict_samples * s_cap.bps;
        s_cap.ring_head = (s_cap.ring_head + evict_bytes) & HN_CAP_RING_MASK;
        s_cap.ring_count -= evict_bytes;
        s_cap.ring_first_sample += evict_samples;
        if (count_drops) {
            dropped = evict_samples;
        }
    }

    uint32_t d_off = dma_off;
    uint32_t w_off = (s_cap.ring_head + s_cap.ring_count) & HN_CAP_RING_MASK;
    uint32_t left = need_bytes;
    while (left > 0) {
        uint32_t d_seg = HN_CAP_DMA_BYTES - d_off;
        if (d_seg > left) {
            d_seg = left;
        }
        uint32_t w_seg = HN_CAP_RING_BYTES - w_off;
        if (w_seg > d_seg) {
            w_seg = d_seg;
        }
        memcpy(s_cap_ring + w_off, s_dma_ring + d_off, w_seg);
        d_off = (d_off + w_seg) & HN_CAP_DMA_MASK;
        w_off = (w_off + w_seg) & HN_CAP_RING_MASK;
        left -= w_seg;
    }
    s_cap.ring_count += need_bytes;
    s_cap.total_samples += n_samples;
    return dropped;
}

static inline bool edge_matches(uint8_t prev, uint8_t cur) {
    switch (s_cap.trig_type) {
        case HN_TRIG_RISING:
            return (!prev && cur);
        case HN_TRIG_FALLING:
            return (prev && !cur);
        case HN_TRIG_EDGE:
            return (prev != cur);
        default:
            return false;
    }
}

/* Fast trigger scan for 1-byte samples: 4 samples per 32-bit word (SWAR). */
static bool scan_trigger_u8(uint32_t dma_off, uint32_t n_samples, uint32_t *hit_index) {
    uint32_t idx = dma_off;
    uint32_t i = 0;
    const uint32_t bit = s_cap.trig_byte_off * 8u + (uint32_t)__builtin_ctz(s_cap.trig_bit_mask);
    const uint32_t one_bytes = 0x01010101u;

    /* Prefix until 32-bit aligned (DMA ring base is 4-byte aligned). */
    while (i < n_samples && (idx & 3u) != 0) {
        const uint8_t byte = s_dma_ring[idx & HN_CAP_DMA_MASK];
        const uint8_t level = (byte & s_cap.trig_bit_mask) ? 1u : 0u;
        if (s_cap.have_prev && edge_matches(s_cap.prev_level, level)) {
            s_cap.prev_level = level;
            *hit_index = i;
            return true;
        }
        s_cap.prev_level = level;
        s_cap.have_prev = true;
        idx = (idx + 1u) & HN_CAP_DMA_MASK;
        i++;
    }

    /* Aligned 32-bit words: the ring size is a multiple of 4 and idx is
     * 4-byte aligned, so a word never crosses the ring end. */
    while (i + 4u <= n_samples && (idx & 3u) == 0) {
        const uint32_t w = *(const uint32_t *)(const void *)(s_dma_ring + idx);
        const uint32_t b = (w >> bit) & one_bytes; /* sample k at bit 8k */
        const uint32_t shifted = (b << 8) | (uint32_t)(s_cap.prev_level & 1u);
        uint32_t diff = (b ^ shifted) & one_bytes;
        if (!s_cap.have_prev) {
            diff &= ~1u; /* no previous sample yet: ignore first-sample compare */
        }
        uint32_t base_i = i;
        while (diff != 0) {
            const uint32_t pos = (uint32_t)__builtin_ctz(diff); /* 0,8,16,24 */
            const uint32_t k = pos >> 3;
            const uint8_t cur = (uint8_t)((b >> pos) & 1u);
            const uint8_t prev = (k == 0) ? s_cap.prev_level : (uint8_t)((b >> (pos - 8)) & 1u);
            if (edge_matches(prev, cur)) {
                s_cap.prev_level = cur;
                s_cap.have_prev = true;
                *hit_index = base_i + k;
                return true;
            }
            diff &= diff - 1u;
        }
        s_cap.prev_level = (uint8_t)((b >> 24) & 1u);
        s_cap.have_prev = true;
        idx = (idx + 4u) & HN_CAP_DMA_MASK;
        i += 4u;
    }

    /* Tail / wrapped samples byte by byte. */
    for (; i < n_samples; i++) {
        const uint8_t byte = s_dma_ring[idx & HN_CAP_DMA_MASK];
        const uint8_t level = (byte & s_cap.trig_bit_mask) ? 1u : 0u;
        if (s_cap.have_prev && edge_matches(s_cap.prev_level, level)) {
            s_cap.prev_level = level;
            *hit_index = i;
            return true;
        }
        s_cap.prev_level = level;
        s_cap.have_prev = true;
        idx = (idx + 1u) & HN_CAP_DMA_MASK;
    }
    return false;
}

static bool scan_trigger(uint32_t dma_off, uint32_t avail_samples, uint32_t *hit_index) {
    if (s_cap.bps == 1) {
        return scan_trigger_u8(dma_off, avail_samples, hit_index);
    }

    uint32_t idx = dma_off + s_cap.trig_byte_off;
    for (uint32_t i = 0; i < avail_samples; i++) {
        const uint8_t byte = s_dma_ring[idx & HN_CAP_DMA_MASK];
        const uint8_t level = (byte & s_cap.trig_bit_mask) ? 1u : 0u;
        if (s_cap.have_prev && edge_matches(s_cap.prev_level, level)) {
            s_cap.prev_level = level;
            *hit_index = i;
            return true;
        }
        s_cap.prev_level = level;
        s_cap.have_prev = true;
        idx += s_cap.bps;
    }
    return false;
}

static void capture_emit_stream_end(uint32_t total_samples, uint32_t dropped_total) {
    uint8_t p[10];
    hn_put_u16(&p[0], (uint16_t)HN_STATUS_OK);
    hn_put_u32(&p[2], total_samples);
    hn_put_u32(&p[6], dropped_total);
    hn_usb_send_stream(HN_MSG_STREAM_END, (uint16_t)s_cap.stream_seq, p, (uint16_t)sizeof(p));
    s_cap.stream_seq++;
    s_cap.end_sent = true;
    s_cap.streaming = false;
    s_cap.running = false;
    g_hn_device.capture_running = false;
    cap_release_hw();
}

/*
 * Move whatever DMA has produced into the capture ring.
 * Returns number of dropped samples (only counted when streaming).
 */
static uint32_t capture_pump_rx(void) {
    if (!s_cap.sampling || s_cap.dma_chan < 0) {
        return 0;
    }
    const uint32_t wr_addr = (uint32_t)(uintptr_t)dma_channel_hw_addr((uint)s_cap.dma_chan)->write_addr;
    const uint32_t wr_off = (wr_addr - (uint32_t)(uintptr_t)s_dma_ring) & HN_CAP_DMA_MASK;
    const uint32_t avail_bytes = (wr_off - s_cap.dma_read_off) & HN_CAP_DMA_MASK;
    const uint32_t avail_samples = avail_bytes / s_cap.bps;
    if (avail_samples == 0) {
        return 0;
    }

    uint32_t hit_index = 0;
    bool trig_hit = false;
    if (s_cap.trig_type != HN_TRIG_NONE && !s_cap.triggered) {
        trig_hit = scan_trigger(s_cap.dma_read_off, avail_samples, &hit_index);
    }

    const uint32_t total_before = s_cap.total_samples;
    uint32_t copy_samples = avail_samples;
    uint32_t trigger_abs = 0;

    if (trig_hit) {
        trigger_abs = total_before + hit_index;
        if (s_cap.max_duration_us > 0) {
            const uint32_t end = trigger_abs + s_cap.post_samples;
            const uint32_t allowed = (end > total_before) ? (end - total_before) : 0;
            if (copy_samples > allowed) {
                copy_samples = allowed;
            }
        }
    } else if (s_cap.streaming && cap_bounded()) {
        const uint32_t allowed = (s_cap.stream_end_index > total_before)
                                         ? (s_cap.stream_end_index - total_before)
                                         : 0;
        if (copy_samples > allowed) {
            copy_samples = allowed;
        }
    }

    uint32_t dropped = 0;
    if (copy_samples > 0) {
        dropped = ring_append_from_dma(s_cap.dma_read_off, copy_samples, s_cap.streaming);
        s_cap.dma_read_off = (s_cap.dma_read_off + copy_samples * s_cap.bps) & HN_CAP_DMA_MASK;
    }

    if (trig_hit) {
        s_cap.triggered = true;
        s_cap.streaming = true;
        s_cap.stream_seq = 1;

        const uint32_t stored_samples = s_cap.ring_count / s_cap.bps;
        const uint32_t ring_first = s_cap.total_samples - stored_samples;
        const uint32_t P = s_cap.pretrigger_samples;
        uint32_t start = (trigger_abs > P) ? (trigger_abs - P) : 0;
        if (start < ring_first) {
            start = ring_first;
        }
        const uint32_t trim = start - ring_first;
        if (trim > 0) {
            s_cap.ring_head = (s_cap.ring_head + trim * s_cap.bps) & HN_CAP_RING_MASK;
            s_cap.ring_count -= trim * s_cap.bps;
            s_cap.ring_first_sample = start;
        } else {
            s_cap.ring_first_sample = ring_first;
        }
        s_cap.trigger_sample_index = trigger_abs - start;
        s_cap.stream_end_index = (s_cap.max_duration_us > 0)
                                         ? (trigger_abs + s_cap.post_samples)
                                         : 0;

        uint8_t evt[5];
        evt[0] = s_cap.trig_pin;
        hn_put_u32(&evt[1], s_cap.trigger_sample_index);
        hn_usb_send_event(HN_MSG_EVT_TRIGGER, evt, (uint16_t)sizeof(evt));
    }

    if (s_cap.sampling && s_cap.streaming && cap_bounded() &&
        s_cap.total_samples >= s_cap.stream_end_index) {
        cap_stop_sampling();
    }
    return dropped;
}

static void capture_send_stream_frames(void) {
    if (!s_cap.streaming || s_cap.end_sent) {
        return;
    }
    static uint8_t payload[HN_CAP_STREAM_PAYLOAD_MAX];
    const uint32_t max_samples = HN_CAP_STREAM_PAYLOAD_MAX / s_cap.bps;

    while (s_cap.ring_count >= s_cap.bps) {
        uint32_t avail = s_cap.ring_count / s_cap.bps;
        uint32_t n = (avail < max_samples) ? avail : max_samples;
        if (cap_bounded()) {
            if (s_cap.ring_first_sample >= s_cap.stream_end_index) {
                break;
            }
            const uint32_t rem = s_cap.stream_end_index - s_cap.ring_first_sample;
            if (n > rem) {
                n = rem;
            }
        }
        if (n == 0) {
            break;
        }

        /* Coalesce small chunks into full payload frames; flush partials
         * when acquisition stopped/stopping, or after a short timeout so
         * low-rate continuous streams still have bounded latency. */
        const uint32_t now_ms = to_ms_since_boot(get_absolute_time());
        const bool end_of_stream = !s_cap.sampling || s_cap.stop_requested ||
                                   (cap_bounded() &&
                                    s_cap.ring_first_sample + n >= s_cap.stream_end_index);
        if (!end_of_stream && n < max_samples) {
            if ((int32_t)(now_ms - s_cap.last_frame_ms) < 20) {
                break;
            }
        }

        const uint32_t bytes = n * s_cap.bps;
        const uint32_t first = (HN_CAP_RING_BYTES - s_cap.ring_head < bytes)
                                       ? (HN_CAP_RING_BYTES - s_cap.ring_head)
                                       : bytes;
        memcpy(payload, s_cap_ring + s_cap.ring_head, first);
        if (bytes > first) {
            memcpy(payload + first, s_cap_ring, bytes - first);
        }
        if (!hn_usb_send_stream(HN_MSG_STREAM_SAMPLE, (uint16_t)s_cap.stream_seq,
                                payload, (uint16_t)bytes)) {
            break; /* USB stream ring full; retry next task */
        }
        s_cap.ring_head = (s_cap.ring_head + bytes) & HN_CAP_RING_MASK;
        s_cap.ring_count -= bytes;
        s_cap.ring_first_sample += n;
        s_cap.sent_samples += n;
        s_cap.stream_seq++;
        s_cap.last_frame_ms = now_ms;
    }

    const bool drained = (s_cap.ring_count == 0);
    const bool bounded_done = cap_bounded() &&
                              (s_cap.ring_first_sample >= s_cap.stream_end_index);
    if (drained && (bounded_done || s_cap.stop_requested)) {
        capture_emit_stream_end(s_cap.sent_samples + s_cap.dropped_samples,
                                s_cap.dropped_samples);
    }
}

static void maybe_send_overflow_event(uint32_t dropped) {
    if (dropped == 0) {
        return;
    }
    s_cap.dropped_samples += dropped;
    hn_usb_add_dropped_samples(dropped);

    const uint32_t now_ms = to_ms_since_boot(get_absolute_time());
    if ((int32_t)(now_ms - s_cap.last_evt_ms) >= 20) {
        uint8_t evt[6];
        hn_put_u16(&evt[0], (uint16_t)HN_STATUS_EOVERFLOW);
        hn_put_u32(&evt[2], hn_usb_samples_dropped_total());
        hn_usb_send_event(HN_MSG_EVT_ERROR, evt, (uint16_t)sizeof(evt));
        s_cap.last_evt_ms = now_ms;
    }
}

hn_status_t hn_capture_cfg(const uint8_t *payload, uint16_t len, uint32_t *actual_rate) {
    if (payload == NULL || len < 16) {
        return HN_STATUS_EINVAL;
    }
    if (s_cap.running) {
        return HN_STATUS_EBUSY;
    }

    const uint8_t n = payload[0];
    if (n < 1 || n > HN_CAP_MAX_PINS) {
        return HN_STATUS_EINVAL;
    }
    if (len < (uint16_t)(15u + n)) {
        return HN_STATUS_EINVAL;
    }

    uint8_t pins[HN_CAP_MAX_PINS];
    for (uint8_t i = 0; i < n; i++) {
        pins[i] = payload[1 + i];
        if (pins[i] >= HN_PIN_COUNT) {
            return HN_STATUS_EINVAL;
        }
        if (i > 0 && pins[i] <= pins[i - 1]) {
            return HN_STATUS_EINVAL;
        }
    }

    const uint8_t trig_type = payload[1 + n];
    const uint8_t trig_pin = payload[2 + n];
    if (trig_type > HN_TRIG_EDGE) {
        return HN_STATUS_EINVAL;
    }
    if (trig_type != HN_TRIG_NONE) {
        bool found = false;
        for (uint8_t i = 0; i < n; i++) {
            if (pins[i] == trig_pin) {
                found = true;
                break;
            }
        }
        if (!found) {
            return HN_STATUS_EINVAL;
        }
    }

    const uint32_t pretrigger_us = hn_get_u32(&payload[3 + n]);
    const uint32_t max_duration_us = hn_get_u32(&payload[7 + n]);
    const uint32_t requested_rate = hn_get_u32(&payload[11 + n]);
    if (requested_rate == 0) {
        return HN_STATUS_EINVAL;
    }

    for (uint8_t i = 0; i < n; i++) {
        if (!hn_pin_is_claimed(pins[i], HN_FUNC_PIO_IN)) {
            return HN_STATUS_ENOTENABLED;
        }
    }

    /* Pick loop length (2 or 3 SM cycles) and 8.8 fixed-point clock divisor. */
    const uint32_t sys = clock_get_hz(clk_sys);
    bool found = false;
    uint8_t loop_cycles = 2;
    uint32_t q8 = 0;
    for (uint8_t c = 2; c <= 3; c++) {
        const uint64_t denom = (uint64_t)c * requested_rate;
        const uint64_t q = (((uint64_t)sys) << 8) / denom;
        if (q >= 256u && q <= 0xFFFFFFu) {
            loop_cycles = c;
            q8 = (uint32_t)q;
            found = true;
            break;
        }
        if (q < 256u) {
            break; /* too fast; slower loop would only be slower */
        }
    }
    if (!found) {
        return HN_STATUS_EINVAL;
    }
    const uint32_t actual = (uint32_t)((((uint64_t)sys) << 8) /
                                       ((uint64_t)loop_cycles * q8));
    if (actual == 0) {
        return HN_STATUS_EINVAL;
    }

    const uint8_t base = pins[0];
    const uint8_t width = (uint8_t)(pins[n - 1] - base + 1);
    const uint8_t bps = (uint8_t)((width + 7u) / 8u);

    const uint64_t pre64 = ((uint64_t)pretrigger_us * actual + 500000u) / 1000000u;
    uint32_t pre_samples = (uint32_t)pre64;
    const uint32_t max_ring_samples = HN_CAP_RING_BYTES / bps;
    if (pre_samples > max_ring_samples) {
        pre_samples = max_ring_samples;
    }
    uint32_t post_samples = 0;
    if (max_duration_us > 0) {
        post_samples = (uint32_t)(((uint64_t)max_duration_us * actual + 500000u) / 1000000u);
        if (post_samples == 0) {
            post_samples = 1;
        }
    }

    s_cap.n_pins = n;
    memcpy(s_cap.pins, pins, n);
    s_cap.base = base;
    s_cap.width = width;
    s_cap.bps = bps;
    s_cap.trig_type = trig_type;
    s_cap.trig_pin = trig_pin;
    const uint8_t trig_bit = (trig_type != HN_TRIG_NONE) ? (uint8_t)(trig_pin - base) : 0;
    s_cap.trig_byte_off = (uint8_t)(trig_bit >> 3);
    s_cap.trig_bit_mask = (uint8_t)(1u << (trig_bit & 7u));
    s_cap.pretrigger_us = pretrigger_us;
    s_cap.max_duration_us = max_duration_us;
    s_cap.actual_rate = actual;
    s_cap.pretrigger_samples = pre_samples;
    s_cap.post_samples = post_samples;
    s_cap.loop_cycles = loop_cycles;
    s_cap.clkdiv_q8 = q8;
    s_cap.configured = true;

    if (actual_rate != NULL) {
        *actual_rate = actual;
    }
    return HN_STATUS_OK;
}

static hn_status_t capture_start(void) {
    PIO pio = pio0;
    const pio_program_t *prog = (s_cap.loop_cycles == 2)
                                        ? &sample_capture_fast_program
                                        : &sample_capture_slow_program;

    int sm = pio_claim_unused_sm(pio, false);
    if (sm < 0) {
        return HN_STATUS_EBUSY;
    }
    if (!pio_can_add_program(pio, prog)) {
        pio_sm_unclaim(pio, (uint)sm);
        return HN_STATUS_EBUSY;
    }
    const uint offset = pio_add_program(pio, prog);
    /* Patch the first instruction (`in pins, 1`) to the window width. */
    pio->instr_mem[offset] = pio_encode_in(pio_pins, s_cap.width & 0x1Fu);

    pio_sm_config c = (s_cap.loop_cycles == 2)
                              ? sample_capture_fast_program_get_default_config(offset)
                              : sample_capture_slow_program_get_default_config(offset);
    sm_config_set_in_pins(&c, s_cap.base);
    sm_config_set_in_shift(&c, false /* shift left */, false, 32);
    sm_config_set_clkdiv_int_frac(&c, (uint16_t)(s_cap.clkdiv_q8 >> 8),
                                  (uint8_t)(s_cap.clkdiv_q8 & 0xFFu));
    sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_RX);
    pio_sm_init(pio, (uint)sm, offset, &c);
    pio_sm_clear_fifos(pio, (uint)sm);

    int chan = dma_claim_unused_channel(false);
    if (chan < 0) {
        pio_remove_program(pio, prog, offset);
        pio_sm_unclaim(pio, (uint)sm);
        return HN_STATUS_EBUSY;
    }

    dma_channel_config dc = dma_channel_get_default_config((uint)chan);
    switch (s_cap.bps) {
        case 1:
            channel_config_set_transfer_data_size(&dc, DMA_SIZE_8);
            break;
        case 2:
            channel_config_set_transfer_data_size(&dc, DMA_SIZE_16);
            break;
        default:
            channel_config_set_transfer_data_size(&dc, DMA_SIZE_32);
            break;
    }
    channel_config_set_read_increment(&dc, false);
    channel_config_set_write_increment(&dc, true);
    channel_config_set_dreq(&dc, pio_get_dreq(pio, (uint)sm, false));
    channel_config_set_ring(&dc, true, HN_CAP_DMA_RING_BITS);
    dma_channel_configure((uint)chan, &dc,
                          s_dma_ring,
                          &pio->rxf[sm],
                          0x0FFFFFFFu,
                          false);

    /* Reset session state (keep configuration fields). */
    s_cap.running = true;
    s_cap.sampling = false;
    s_cap.streaming = false;
    s_cap.triggered = (s_cap.trig_type == HN_TRIG_NONE);
    s_cap.stop_requested = false;
    s_cap.end_sent = false;
    s_cap.ring_head = 0;
    s_cap.ring_count = 0;
    s_cap.ring_first_sample = 0;
    s_cap.total_samples = 0;
    s_cap.sent_samples = 0;
    s_cap.dropped_samples = 0;
    s_cap.dma_read_off = 0;
    s_cap.have_prev = false;
    s_cap.prev_level = 0;
    s_cap.stream_seq = 0;
    s_cap.trigger_sample_index = 0;
    s_cap.stream_end_index = 0;
    s_cap.last_evt_ms = 0;
    s_cap.last_frame_ms = to_ms_since_boot(get_absolute_time());

    s_cap.sm = (uint8_t)sm;
    s_cap.dma_chan = chan;
    s_cap.prog_loaded = true;
    s_cap.prog_offset = (uint8_t)offset;
    s_cap.hw_claimed = true;

    if (s_cap.triggered) {
        /* No-trigger mode: stream starts immediately. */
        s_cap.streaming = true;
        s_cap.stream_seq = 1;
        s_cap.stream_end_index = (s_cap.max_duration_us > 0) ? s_cap.post_samples : 0;
    }

    s_cap.sampling = true;
    dma_channel_start((uint)chan);
    pio_sm_set_enabled(pio, (uint)sm, true);

    g_hn_device.capture_running = true;
    return HN_STATUS_OK;
}

static void capture_request_stop(void) {
    if (!s_cap.running) {
        return;
    }
    if (s_cap.sampling) {
        /* Pick up anything already produced by DMA before shutting down. */
        const uint32_t dropped = capture_pump_rx();
        maybe_send_overflow_event(dropped);
        cap_stop_sampling();
    }
    if (!s_cap.streaming) {
        /* Never triggered: no stream data was emitted. */
        s_cap.sent_samples = 0;
        s_cap.dropped_samples = 0;
        capture_emit_stream_end(0, 0);
        return;
    }
    s_cap.stop_requested = true;
    s_cap.stream_end_index = s_cap.ring_first_sample + (s_cap.ring_count / s_cap.bps);
}

hn_status_t hn_capture_ctrl(uint8_t action) {
    if (action == HN_ACTION_STOP) {
        if (s_cap.running) {
            capture_request_stop();
        }
        return HN_STATUS_OK;
    }
    if (action != HN_ACTION_START) {
        return HN_STATUS_EINVAL;
    }
    if (!s_cap.configured) {
        return HN_STATUS_EINVAL;
    }
    if (s_cap.running) {
        return HN_STATUS_EBUSY;
    }
    return capture_start();
}

void hn_capture_task(void) {
    if (!s_cap.running) {
        return;
    }
    if (s_cap.sampling) {
        const uint32_t dropped = capture_pump_rx();
        maybe_send_overflow_event(dropped);
    }
    capture_send_stream_frames();
}

uint32_t hn_capture_buffer_used(void) {
    if (!s_cap.running) {
        return 0;
    }
    return s_cap.ring_count;
}

void hn_capture_reset(void) {
    if (s_cap.running || s_cap.hw_claimed) {
        cap_stop_sampling();
        cap_release_hw();
    }
    memset(&s_cap, 0, sizeof(s_cap));
    s_cap.dma_chan = -1;
    g_hn_device.capture_running = false;
}
