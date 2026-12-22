/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "engine/adc.h"

#include "hardware/adc.h"
#include "pico/stdlib.h"

void hn_adc_init(void) {
    adc_init();
}

void hn_adc_read(uint8_t ch, uint8_t n_samples, uint16_t interval_us, uint16_t *out) {
    adc_select_input(ch);
    for (uint8_t i = 0; i < n_samples; i++) {
        out[i] = adc_read();
        if (i + 1u < n_samples && interval_us > 0) {
            sleep_us(interval_us);
        }
    }
}
