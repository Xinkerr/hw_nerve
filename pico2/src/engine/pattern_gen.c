/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "engine/pattern_gen.h"

#include <stdbool.h>
#include <string.h>

#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/gpio.h"
#include "hardware/pio.h"

#include "core/device_state.h"
#include "core/pin_mgr.h"
#include "transport/usb_transport.h"
#include "wave_gen.pio.h"

#define HN_OUT_MAX_RECORDS 8192u /* 8192 * 12 = 96 KB */
#define HN_OUT_MAX_BLOCK   63u
#define HN_OUT_WORDS_PER_RECORD 3u

/*
 * Fixed cycle overhead between consecutive output updates:
 *   out pins -> pull(pindirs) + out pindirs + pull(duration) + mov +
 *   jmp x-- loop fall-through + pull(next levels) + out pins(next)
 * = 6 instructions + 1 loop fall-through = 7 ticks.
 * Calibrated against PIO capture at 75 MS/s (see tools/).
 */
#define HN_WAVE_OVERHEAD 7u

typedef struct {
    uint32_t levels;   /* push-pull output latches (open-drain bits always 0) */
    uint32_t pindirs;  /* output enable per pin within the window */
    uint32_t duration; /* pre-adjusted hold count loaded into X */
} hn_out_record_t;

static hn_out_record_t s_records[HN_OUT_MAX_RECORDS];
static uint8_t s_uploaded[HN_OUT_MAX_RECORDS / 8u];

typedef struct {
    bool configured;
    bool playing;
    bool active_seen;

    uint8_t n_pins;
    uint8_t pins[16];
    uint8_t base;
    uint8_t width;
    uint32_t selected_mask;  /* bit k = pin (base + k) is selected */
    uint32_t pp_mask;        /* selected push-pull pins (relative to base) */
    uint32_t od_mask;        /* selected open-drain pins (relative to base) */
    uint32_t abs_pin_mask;   /* absolute GPIO bitmask of selected pins */
    uint32_t n_records;
    uint32_t uploaded_count;

    bool hw_claimed;
    uint8_t sm;
    int dma_chan;
    bool prog_loaded;
    uint8_t prog_offset;
} hn_out_state_t;

static hn_out_state_t s_out;

void hn_pio_out_init(void) {
    memset(&s_out, 0, sizeof(s_out));
    s_out.sm = 0;
    s_out.dma_chan = -1;
    memset(s_uploaded, 0, sizeof(s_uploaded));
}

static inline bool bitmap_test(const uint8_t *bm, uint32_t idx) {
    return (bm[idx >> 3] & (1u << (idx & 7u))) != 0;
}

static inline void bitmap_set(uint8_t *bm, uint32_t idx) {
    bm[idx >> 3] |= (uint8_t)(1u << (idx & 7u));
}

static bool is_pio_output_mode(uint8_t mode) {
    return mode == HN_MODE_OUT_WEAK || mode == HN_MODE_OUT_STRONG || mode == HN_MODE_OUT_OD;
}

static void out_stop_hw(void) {
    if (!s_out.hw_claimed) {
        return;
    }
    PIO pio = pio1;
    pio_sm_set_enabled(pio, s_out.sm, false);
    if (s_out.dma_chan >= 0) {
        dma_channel_abort((uint)s_out.dma_chan);
        dma_channel_unclaim((uint)s_out.dma_chan);
        s_out.dma_chan = -1;
    }
    if (s_out.prog_loaded) {
        pio_remove_program(pio, &wave_gen_program, s_out.prog_offset);
        s_out.prog_loaded = false;
    }
    pio_sm_unclaim(pio, s_out.sm);
    s_out.hw_claimed = false;

    for (uint8_t i = 0; i < s_out.n_pins; i++) {
        hn_pin_reapply(s_out.pins[i]);
    }
}

hn_status_t hn_pio_out_cfg(const uint8_t *payload, uint16_t len) {
    if (payload == NULL || len < 1) {
        return HN_STATUS_EINVAL;
    }
    if (s_out.playing) {
        return HN_STATUS_EBUSY;
    }

    const uint8_t n = payload[0];
    if (n < 1 || n > 16) {
        return HN_STATUS_EINVAL;
    }
    if (len < (uint16_t)(1u + n + 4u)) {
        return HN_STATUS_EINVAL;
    }

    uint8_t pins[16];
    for (uint8_t i = 0; i < n; i++) {
        pins[i] = payload[1 + i];
        if (pins[i] >= HN_PIN_COUNT) {
            return HN_STATUS_EINVAL;
        }
        if (i > 0 && pins[i] <= pins[i - 1]) {
            return HN_STATUS_EINVAL; /* must be strictly ascending */
        }
    }

    const uint32_t n_records = hn_get_u32(&payload[1 + n]);
    if (n_records == 0 || n_records > HN_OUT_MAX_RECORDS) {
        return HN_STATUS_EINVAL;
    }

    const uint8_t base = pins[0];
    const uint8_t width = (uint8_t)(pins[n - 1] - base + 1);
    if (width > 32) {
        return HN_STATUS_EINVAL;
    }

    uint32_t selected_mask = 0;
    uint32_t pp_mask = 0;
    uint32_t od_mask = 0;
    uint32_t abs_mask = 0;
    for (uint8_t i = 0; i < n; i++) {
        if (!hn_pin_is_claimed(pins[i], HN_FUNC_PIO_OUT)) {
            return HN_STATUS_ENOTENABLED;
        }
        const uint8_t mode = hn_pin_get_mode(pins[i]);
        if (!is_pio_output_mode(mode)) {
            return HN_STATUS_EINVAL;
        }
        const uint32_t bit = 1u << (pins[i] - base);
        selected_mask |= bit;
        if (mode == HN_MODE_OUT_OD) {
            od_mask |= bit;
        } else {
            pp_mask |= bit;
        }
        abs_mask |= (1u << pins[i]);
    }

    /* Gap pins inside the window must not belong to the output PIO group. */
    for (uint8_t k = 0; k < width; k++) {
        if ((selected_mask & (1u << k)) != 0) {
            continue;
        }
        const uint8_t gap_pin = (uint8_t)(base + k);
        if (hn_pin_is_claimed(gap_pin, HN_FUNC_PIO_OUT)) {
            return HN_STATUS_EINVAL;
        }
    }

    s_out.n_pins = n;
    memcpy(s_out.pins, pins, n);
    s_out.base = base;
    s_out.width = width;
    s_out.selected_mask = selected_mask;
    s_out.pp_mask = pp_mask;
    s_out.od_mask = od_mask;
    s_out.abs_pin_mask = abs_mask;
    s_out.n_records = n_records;
    s_out.uploaded_count = 0;
    memset(s_uploaded, 0, sizeof(s_uploaded));
    s_out.configured = true;
    return HN_STATUS_OK;
}

hn_status_t hn_pio_out_data(const uint8_t *payload, uint16_t len) {
    if (payload == NULL || len < 6) {
        return HN_STATUS_EINVAL;
    }
    if (!s_out.configured) {
        return HN_STATUS_EINVAL;
    }
    if (s_out.playing) {
        return HN_STATUS_EBUSY;
    }

    const uint32_t offset = hn_get_u32(&payload[0]);
    const uint16_t n_records = hn_get_u16(&payload[4]);
    if (n_records == 0 || n_records > HN_OUT_MAX_BLOCK) {
        return HN_STATUS_EINVAL;
    }
    if (len < (uint16_t)(6u + 8u * n_records)) {
        return HN_STATUS_EINVAL;
    }
    if (offset > s_out.n_records || n_records > s_out.n_records - offset) {
        return HN_STATUS_EINVAL;
    }

    /* Validate the entire block first (atomic). */
    for (uint16_t i = 0; i < n_records; i++) {
        const uint8_t *rec = &payload[6u + 8u * i];
        const uint32_t levels = hn_get_u32(&rec[0]);
        const uint32_t duration = hn_get_u32(&rec[4]);
        if (duration < 1) {
            return HN_STATUS_EINVAL;
        }
        if ((levels & ~s_out.selected_mask) != 0) {
            return HN_STATUS_EINVAL;
        }
    }

    for (uint16_t i = 0; i < n_records; i++) {
        const uint8_t *rec = &payload[6u + 8u * i];
        const uint32_t levels = hn_get_u32(&rec[0]);
        const uint32_t duration = hn_get_u32(&rec[4]);
        const uint32_t idx = offset + i;

        /* Push-pull pins: latch = level, always driven.
         * Open-drain pins: latch stays 0; drive low when level=0, release when level=1. */
        s_records[idx].levels = levels & s_out.pp_mask;
        s_records[idx].pindirs = (s_out.pp_mask | ((~levels) & s_out.od_mask)) & s_out.selected_mask;
        /* Keep X >= 1 so the JMP X-- loop is always well-defined. */
        s_records[idx].duration = (duration > HN_WAVE_OVERHEAD)
                                          ? (duration - HN_WAVE_OVERHEAD)
                                          : 1u;
        if (!bitmap_test(s_uploaded, idx)) {
            bitmap_set(s_uploaded, idx);
            s_out.uploaded_count++;
        }
    }
    return HN_STATUS_OK;
}

static hn_status_t out_start(void) {
    if (!s_out.configured) {
        return HN_STATUS_EINVAL;
    }
    if (s_out.playing) {
        return HN_STATUS_EBUSY;
    }
    if (!g_hn_device.armed) {
        return HN_STATUS_EPERM;
    }
    if (s_out.uploaded_count < s_out.n_records) {
        return HN_STATUS_EAGAIN;
    }

    PIO pio = pio1;
    int sm = pio_claim_unused_sm(pio, false);
    if (sm < 0) {
        return HN_STATUS_EBUSY;
    }
    if (!pio_can_add_program(pio, &wave_gen_program)) {
        pio_sm_unclaim(pio, (uint)sm);
        return HN_STATUS_EBUSY;
    }
    const uint offset = pio_add_program(pio, &wave_gen_program);
    /* Patch `out pins, 1` (instr 1) and `out pindirs, 1` (instr 3) to width. */
    const uint out_count = s_out.width & 0x1Fu;
    pio->instr_mem[offset + 1u] = pio_encode_out(pio_pins, out_count);
    pio->instr_mem[offset + 3u] = pio_encode_out(pio_pindirs_out, out_count);

    pio_sm_config c = wave_gen_program_get_default_config(offset);
    sm_config_set_out_pins(&c, s_out.base, s_out.width);
    sm_config_set_out_shift(&c, true /* shift right: bits in low positions */, false, 32);
    sm_config_set_clkdiv_int_frac(&c, 1, 0); /* 1 SM cycle = 1 tick = 1/150 MHz */
    sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_TX);
    pio_sm_init(pio, (uint)sm, offset, &c);
    pio_sm_clear_fifos(pio, (uint)sm);

    /* Clear the PIO output latch and direction BEFORE routing the pads to
     * PIO1. The SM's pindirs/latch can retain state from a previous playback
     * session; if the pads were already muxed to PIO, that stale state would
     * glitch the output pins for a few cycles at playback start. */
    pio_sm_set_pins_with_mask(pio, (uint)sm, 0, s_out.abs_pin_mask);
    pio_sm_set_pindirs_with_mask(pio, (uint)sm, 0, s_out.abs_pin_mask);

    /* Route selected output pins to PIO1; respect weak/strong drive strength. */
    for (uint8_t i = 0; i < s_out.n_pins; i++) {
        const uint pin = s_out.pins[i];
        pio_gpio_init(pio, pin);
        gpio_set_drive_strength(pin, (hn_pin_get_mode(pin) == HN_MODE_OUT_WEAK)
                                         ? GPIO_DRIVE_STRENGTH_2MA
                                         : GPIO_DRIVE_STRENGTH_12MA);
        gpio_set_input_enabled(pin, true);
        gpio_set_pulls(pin, false, false);
    }

    int chan = dma_claim_unused_channel(false);
    if (chan < 0) {
        pio_remove_program(pio, &wave_gen_program, offset);
        pio_sm_unclaim(pio, (uint)sm);
        return HN_STATUS_EBUSY;
    }

    dma_channel_config dc = dma_channel_get_default_config((uint)chan);
    channel_config_set_transfer_data_size(&dc, DMA_SIZE_32);
    channel_config_set_read_increment(&dc, true);
    channel_config_set_write_increment(&dc, false);
    channel_config_set_dreq(&dc, pio_get_dreq(pio, (uint)sm, true));
    dma_channel_configure((uint)chan, &dc,
                          &pio->txf[sm],
                          s_records,
                          s_out.n_records * HN_OUT_WORDS_PER_RECORD,
                          false);

    s_out.hw_claimed = true;
    s_out.sm = (uint8_t)sm;
    s_out.dma_chan = chan;
    s_out.prog_loaded = true;
    s_out.prog_offset = (uint8_t)offset;
    s_out.playing = true;
    s_out.active_seen = false;

    /* Enable the SM first (stalls on pull), then let DMA feed the FIFO. */
    pio_sm_set_enabled(pio, (uint)sm, true);
    dma_channel_start((uint)chan);

    g_hn_device.playback_running = true;
    return HN_STATUS_OK;
}

hn_status_t hn_pio_out_ctrl(uint8_t action) {
    if (action == HN_ACTION_STOP) {
        if (s_out.playing) {
            out_stop_hw();
            s_out.playing = false;
            s_out.active_seen = false;
            g_hn_device.playback_running = false;
        }
        return HN_STATUS_OK;
    }
    if (action == HN_ACTION_START) {
        return out_start();
    }
    return HN_STATUS_EINVAL;
}

void hn_pio_out_task(void) {
    if (!s_out.playing) {
        return;
    }
    PIO pio = pio1;
    const uint sm = s_out.sm;
    const bool dma_busy = dma_channel_is_busy((uint)s_out.dma_chan);
    const bool tx_empty = pio_sm_is_tx_fifo_empty(pio, sm);
    const uint8_t pc = pio_sm_get_pc(pio, sm);

    if (!s_out.active_seen) {
        if (dma_busy || !tx_empty || pc != s_out.prog_offset) {
            s_out.active_seen = true;
        } else {
            return;
        }
    }

    /* Natural end: all records consumed, FIFO drained, SM stalled at the
     * initial `pull` after completing the last hold interval. */
    if (!dma_busy && tx_empty && pc == s_out.prog_offset) {
        out_stop_hw();
        s_out.playing = false;
        s_out.active_seen = false;
        g_hn_device.playback_running = false;
        hn_usb_send_event(HN_MSG_EVT_PLAY_DONE, NULL, 0);
    }
}

void hn_pio_out_disarm(void) {
    if (s_out.playing) {
        out_stop_hw();
        s_out.playing = false;
        s_out.active_seen = false;
        g_hn_device.playback_running = false;
    }
}

void hn_pio_out_reset(void) {
    if (s_out.playing) {
        out_stop_hw();
    }
    memset(&s_out, 0, sizeof(s_out));
    s_out.sm = 0;
    s_out.dma_chan = -1;
    memset(s_uploaded, 0, sizeof(s_uploaded));
}
