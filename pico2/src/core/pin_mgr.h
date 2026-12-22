/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_PIN_MGR_H_
#define HN_PIN_MGR_H_

#include <stdbool.h>
#include <stdint.h>

#include "transport/protocol.h"

#define HN_PIN_COUNT    30u
#define HN_PIN_MASK_ALL ((1u << HN_PIN_COUNT) - 1u)

typedef struct {
    bool claimed;
    uint8_t function;
    uint8_t mode;
    /* Logical output level: push-pull level (0/1) or open-drain release (1) / drive low (0) */
    bool out_level;
} hn_pin_cfg_t;

void hn_pin_mgr_init(void);

/* SET_PIN: claim/release pins with function & electrical mode. */
hn_status_t hn_pin_set(uint32_t pin_mask, bool enable, uint8_t function, uint8_t mode);

/* Re-apply pad configuration for a pin according to its stored config. */
void hn_pin_reapply(uint32_t pin);

/* OUT_ARM state change: re-apply GPIO output pins (drive or Hi-Z). */
void hn_pin_set_armed(bool armed);

/* GPIO_WRITE: validate + apply values to GPIO output pins (requires armed). */
hn_status_t hn_pin_gpio_write(uint32_t pin_mask, uint32_t values, bool armed);

/* Read all pin levels and the claimed mask. */
void hn_pin_get_state(uint32_t *levels, uint32_t *claimed_mask);

/* Check whether a pin is claimed with the given function. */
bool hn_pin_is_claimed(uint32_t pin, uint8_t function);

/* Returns the electrical mode of a claimed pin (0 if unclaimed/out of range). */
uint8_t hn_pin_get_mode(uint32_t pin);

/* Whether any pin is claimed with functions belonging to the given UART port. */
bool hn_pin_has_uart(uint8_t port);

/* Release all pins and set every GPIO to Hi-Z (disconnect / RESET). */
void hn_pin_mgr_release_all(void);

/* Low-level helpers shared with engines */
void hn_pin_config_output_pad(uint32_t pin, uint8_t mode, bool level);
void hn_pin_set_hiz(uint32_t pin);

#endif /* HN_PIN_MGR_H_ */
