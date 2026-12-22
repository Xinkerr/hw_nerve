/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "core/pin_mgr.h"

#include <string.h>

#include "hardware/gpio.h"
#include "hardware/uart.h"

#include "board/safe_state.h"
#include "core/device_state.h"

static hn_pin_cfg_t s_pins[HN_PIN_COUNT];

static bool pin_in_range(uint32_t pin) {
    return pin < HN_PIN_COUNT;
}

static bool is_output_mode(uint8_t mode) {
    return mode == HN_MODE_OUT_WEAK || mode == HN_MODE_OUT_STRONG || mode == HN_MODE_OUT_OD;
}

static bool pin_supports_uart(uint32_t pin, uint8_t function) {
    switch (function) {
        case HN_FUNC_UART0_TX:
            return pin == 0 || pin == 2 || pin == 12 || pin == 14 ||
                   pin == 16 || pin == 18 || pin == 28;
        case HN_FUNC_UART0_RX:
            return pin == 1 || pin == 3 || pin == 13 || pin == 15 ||
                   pin == 17 || pin == 19 || pin == 29;
        case HN_FUNC_UART1_TX:
            return pin == 4 || pin == 6 || pin == 8 || pin == 10 ||
                   pin == 20 || pin == 22 || pin == 24 || pin == 26;
        case HN_FUNC_UART1_RX:
            return pin == 5 || pin == 7 || pin == 9 || pin == 11 ||
                   pin == 21 || pin == 23 || pin == 25 || pin == 27;
        default:
            return false;
    }
}

void hn_pin_set_hiz(uint32_t pin) {
    if (!pin_in_range(pin)) {
        return;
    }
    gpio_set_function(pin, GPIO_FUNC_SIO);
    gpio_set_dir(pin, GPIO_IN);
    gpio_put(pin, 0);
    gpio_set_pulls(pin, false, false);
    gpio_set_input_enabled(pin, true);
}

void hn_pin_config_output_pad(uint32_t pin, uint8_t mode, bool level) {
    if (!pin_in_range(pin)) {
        return;
    }
    gpio_set_function(pin, GPIO_FUNC_SIO);
    gpio_set_pulls(pin, false, false);
    gpio_set_input_enabled(pin, true);
    gpio_set_drive_strength(pin, (mode == HN_MODE_OUT_WEAK)
                                      ? GPIO_DRIVE_STRENGTH_2MA
                                      : GPIO_DRIVE_STRENGTH_12MA);
    if (mode == HN_MODE_OUT_OD) {
        gpio_put(pin, 0); /* open-drain latch is always 0; direction switches release/drive */
        gpio_set_dir(pin, level ? GPIO_IN : GPIO_OUT);
    } else {
        gpio_put(pin, level ? 1 : 0);
        gpio_set_dir(pin, GPIO_OUT);
    }
}

static void pin_apply_mode_input(uint32_t pin, uint8_t mode) {
    gpio_set_function(pin, GPIO_FUNC_SIO);
    gpio_set_dir(pin, GPIO_IN);
    gpio_put(pin, 0);
    switch (mode) {
        case HN_MODE_IN_PULLUP:
            gpio_set_pulls(pin, true, false);
            gpio_set_input_enabled(pin, true);
            break;
        case HN_MODE_IN_PULLDN:
            gpio_set_pulls(pin, false, true);
            gpio_set_input_enabled(pin, true);
            break;
        case HN_MODE_ANALOG:
            gpio_set_pulls(pin, false, false);
            gpio_set_input_enabled(pin, false);
            break;
        case HN_MODE_IN_HIZ:
        default:
            gpio_set_pulls(pin, false, false);
            gpio_set_input_enabled(pin, true);
            break;
    }
}

static void pin_apply_uart(uint32_t pin, uint8_t function) {
    uart_inst_t *uart = (function == HN_FUNC_UART1_TX || function == HN_FUNC_UART1_RX)
                                ? uart1
                                : uart0;
    bool is_tx = (function == HN_FUNC_UART0_TX || function == HN_FUNC_UART1_TX);
    gpio_set_function(pin, UART_FUNCSEL_NUM(uart, pin));
    gpio_set_pulls(pin, false, false);
    gpio_set_input_enabled(pin, true);
    gpio_set_drive_strength(pin, GPIO_DRIVE_STRENGTH_4MA);
    if (!is_tx) {
        gpio_set_dir(pin, GPIO_IN);
    }
}

static void pin_apply_adc(uint32_t pin) {
    gpio_set_function(pin, GPIO_FUNC_SIO);
    gpio_set_dir(pin, GPIO_IN);
    gpio_put(pin, 0);
    gpio_set_pulls(pin, false, false);
    gpio_set_input_enabled(pin, false);
}

void hn_pin_reapply(uint32_t pin) {
    if (!pin_in_range(pin)) {
        return;
    }
    const hn_pin_cfg_t *cfg = &s_pins[pin];
    if (!cfg->claimed) {
        hn_pin_set_hiz(pin);
        return;
    }

    switch (cfg->function) {
        case HN_FUNC_UART0_TX:
        case HN_FUNC_UART0_RX:
        case HN_FUNC_UART1_TX:
        case HN_FUNC_UART1_RX:
            pin_apply_uart(pin, cfg->function);
            break;
        case HN_FUNC_ADC:
            pin_apply_adc(pin);
            break;
        case HN_FUNC_GPIO:
        case HN_FUNC_PIO_IN:
        case HN_FUNC_PIO_OUT:
        default:
            if (is_output_mode(cfg->mode)) {
                if (cfg->function == HN_FUNC_GPIO && g_hn_device.armed) {
                    gpio_set_drive_strength(pin, (cfg->mode == HN_MODE_OUT_WEAK)
                                                      ? GPIO_DRIVE_STRENGTH_2MA
                                                      : GPIO_DRIVE_STRENGTH_12MA);
                    hn_pin_config_output_pad(pin, cfg->mode, cfg->out_level);
                } else {
                    /* Disarmed or PIO-owned: keep pad Hi-Z until the engine drives it. */
                    hn_pin_set_hiz(pin);
                    if (cfg->mode == HN_MODE_OUT_STRONG || cfg->mode == HN_MODE_OUT_OD) {
                        gpio_set_drive_strength(pin, GPIO_DRIVE_STRENGTH_12MA);
                    } else if (cfg->mode == HN_MODE_OUT_WEAK) {
                        gpio_set_drive_strength(pin, GPIO_DRIVE_STRENGTH_2MA);
                    }
                }
            } else {
                pin_apply_mode_input(pin, cfg->mode);
            }
            break;
    }
}

void hn_pin_mgr_init(void) {
    memset(s_pins, 0, sizeof(s_pins));
}

hn_status_t hn_pin_set(uint32_t pin_mask, bool enable, uint8_t function, uint8_t mode) {
    if (pin_mask == 0 || (pin_mask & ~HN_PIN_MASK_ALL) != 0) {
        return HN_STATUS_EINVAL;
    }

    if (!enable) {
        for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
            if ((pin_mask & (1u << pin)) == 0) {
                continue;
            }
            s_pins[pin].claimed = false;
            s_pins[pin].function = 0;
            s_pins[pin].mode = 0;
            s_pins[pin].out_level = false;
            hn_pin_set_hiz(pin);
        }
        return HN_STATUS_OK;
    }

    if (function > HN_FUNC_UART1_RX) {
        return HN_STATUS_EINVAL;
    }
    const bool mode_relevant = (function == HN_FUNC_GPIO || function == HN_FUNC_PIO_IN ||
                                function == HN_FUNC_PIO_OUT);
    if (mode_relevant && mode > HN_MODE_ANALOG) {
        return HN_STATUS_EINVAL;
    }

    /* Validate the whole batch before changing anything. */
    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if ((pin_mask & (1u << pin)) == 0) {
            continue;
        }
        if (s_pins[pin].claimed) {
            return HN_STATUS_EBUSY;
        }
        if (function == HN_FUNC_ADC && (pin < 26 || pin > 28)) {
            return HN_STATUS_EINVAL;
        }
        if (function >= HN_FUNC_UART0_TX && !pin_supports_uart(pin, function)) {
            return HN_STATUS_EINVAL;
        }
    }

    const uint8_t effective_mode = mode_relevant ? mode : HN_MODE_ANALOG;

    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if ((pin_mask & (1u << pin)) == 0) {
            continue;
        }
        s_pins[pin].claimed = true;
        s_pins[pin].function = function;
        s_pins[pin].mode = effective_mode;
        /* Open-drain starts released (logical 1); push-pull starts low (0). */
        s_pins[pin].out_level = (effective_mode == HN_MODE_OUT_OD);
        hn_pin_reapply(pin);
    }
    return HN_STATUS_OK;
}

void hn_pin_set_armed(bool armed) {
    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if (s_pins[pin].claimed && s_pins[pin].function == HN_FUNC_GPIO &&
            is_output_mode(s_pins[pin].mode)) {
            hn_pin_reapply(pin);
        }
    }
    (void)armed;
}

hn_status_t hn_pin_gpio_write(uint32_t pin_mask, uint32_t values, bool armed) {
    if (!armed) {
        return HN_STATUS_EPERM;
    }
    if (pin_mask == 0 || (pin_mask & ~HN_PIN_MASK_ALL) != 0) {
        return HN_STATUS_EINVAL;
    }

    /* Validate all pins first (atomic command, no partial updates). */
    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if ((pin_mask & (1u << pin)) == 0) {
            continue;
        }
        if (!s_pins[pin].claimed) {
            return HN_STATUS_ENOTENABLED;
        }
        if (s_pins[pin].function != HN_FUNC_GPIO || !is_output_mode(s_pins[pin].mode)) {
            return HN_STATUS_EINVAL;
        }
    }

    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if ((pin_mask & (1u << pin)) == 0) {
            continue;
        }
        s_pins[pin].out_level = ((values >> pin) & 1u) != 0;
        hn_pin_reapply(pin);
    }
    return HN_STATUS_OK;
}

void hn_pin_get_state(uint32_t *levels, uint32_t *claimed_mask) {
    if (levels != NULL) {
        *levels = gpio_get_all() & HN_PIN_MASK_ALL;
    }
    if (claimed_mask != NULL) {
        uint32_t mask = 0;
        for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
            if (s_pins[pin].claimed) {
                mask |= (1u << pin);
            }
        }
        *claimed_mask = mask;
    }
}

bool hn_pin_is_claimed(uint32_t pin, uint8_t function) {
    if (!pin_in_range(pin)) {
        return false;
    }
    return s_pins[pin].claimed && s_pins[pin].function == function;
}

uint8_t hn_pin_get_mode(uint32_t pin) {
    if (!pin_in_range(pin) || !s_pins[pin].claimed) {
        return 0;
    }
    return s_pins[pin].mode;
}

bool hn_pin_has_uart(uint8_t port) {
    const uint8_t tx_fn = (port == 0) ? HN_FUNC_UART0_TX : HN_FUNC_UART1_TX;
    const uint8_t rx_fn = (port == 0) ? HN_FUNC_UART0_RX : HN_FUNC_UART1_RX;
    for (uint32_t pin = 0; pin < HN_PIN_COUNT; pin++) {
        if (s_pins[pin].claimed && (s_pins[pin].function == tx_fn || s_pins[pin].function == rx_fn)) {
            return true;
        }
    }
    return false;
}

void hn_pin_mgr_release_all(void) {
    memset(s_pins, 0, sizeof(s_pins));
    hn_safe_state_all_pins();
}
