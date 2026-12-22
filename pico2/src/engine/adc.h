/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_ENGINE_ADC_H_
#define HN_ENGINE_ADC_H_

#include <stdint.h>

#define HN_ADC_VREF_MV 3300u
#define HN_ADC_MAX_SAMPLES 64u

void hn_adc_init(void);

/* Read n samples (1..64) from channel ch (0..2 = GP26..28). */
void hn_adc_read(uint8_t ch, uint8_t n_samples, uint16_t interval_us, uint16_t *out);

#endif /* HN_ENGINE_ADC_H_ */
