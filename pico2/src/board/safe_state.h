/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_SAFE_STATE_H_
#define HN_SAFE_STATE_H_

#include <stdint.h>

/* Put every GPIO into Hi-Z input (output disabled, pulls off). */
void hn_safe_state_all_pins(void);

/* Put one GPIO into Hi-Z input. */
void hn_safe_state_pin(uint32_t pin);

#endif /* HN_SAFE_STATE_H_ */
