/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_BOARD_PIN_MAP_H_
#define HN_BOARD_PIN_MAP_H_

/*
 * HW Nerve board pin allocation policy (Pico 2 / RP2350A).
 *
 * Priority rules:
 *   1. GP26, GP27, GP28 are reserved for ADC (ADC0..ADC2) first.
 *      Only if pin budget runs out may they be reassigned to other
 *      peripherals. (GP29/ADC3 exists on the die but is not on the
 *      Pico 2 header.)
 *   2. GP18, GP19, GP20, GP21 are reserved for UART first.
 *      Only if pin budget runs out may they be reassigned.
 *        GP18 = UART0_TX
 *        GP19 = UART0_RX
 *        GP20 = UART1_TX
 *        GP21 = UART1_RX
 *      (GP29 is UART0_RX alternate / ADC3 on the die, but the Pico 2
 *       40-pin header does not bring it out, so it is not usable here.)
 *   3. Remaining pins are available for PIO / GPIO / other peripherals:
 *        GP2..GP17, GP22
 *      GP0/GP1 are the debug console (stdio UART0); note they share the
 *      UART0 PL011 instance with the target UART0 pins.
 */

/* ADC-priority pins */
#define HN_PIN_ADC0 26u
#define HN_PIN_ADC1 27u
#define HN_PIN_ADC2 28u

/* UART-priority pins */
#define HN_PIN_UART0_TX 18u
#define HN_PIN_UART0_RX 19u
#define HN_PIN_UART0_RX_ALT 29u /* not brought out on Pico 2 header */
#define HN_PIN_UART1_TX 20u
#define HN_PIN_UART1_RX 21u

/* Debug console (stdio UART0) */
#define HN_PIN_DEBUG_TX 0u
#define HN_PIN_DEBUG_RX 1u

/* Recommended 8-channel PIO loopback test allocation (1 byte/sample) */
#define HN_TEST_PIO_OUT_FIRST 10u /* GP10..GP17 -> outputs */
#define HN_TEST_PIO_OUT_LAST  17u
#define HN_TEST_PIO_IN_FIRST  2u  /* GP2..GP9   -> inputs  */
#define HN_TEST_PIO_IN_LAST   9u

#endif /* HN_BOARD_PIN_MAP_H_ */
