/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "board/safe_state.h"

#include "hardware/gpio.h"
#include "pico/platform.h"

/* GPIOs 0..29 are the bank 0 pads on RP2350A; NUM_BANK0_GPIOS covers it. */
void hn_safe_state_pin(uint32_t pin) {
    if (pin >= NUM_BANK0_GPIOS) {
        return;
    }
    /* SIO function, input direction (output enable off), output latch low, no pulls */
    gpio_set_function(pin, GPIO_FUNC_SIO);
    gpio_set_dir(pin, GPIO_IN);
    gpio_put(pin, 0);
    gpio_set_pulls(pin, false, false);
    gpio_set_input_enabled(pin, true);
}

void hn_safe_state_all_pins(void) {
    for (uint32_t pin = 0; pin < NUM_BANK0_GPIOS; pin++) {
        hn_safe_state_pin(pin);
    }
}
