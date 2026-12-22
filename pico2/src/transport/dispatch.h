/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_DISPATCH_H_
#define HN_DISPATCH_H_

#include <stdint.h>

#include "transport/frame.h"

void hn_dispatch_init(void);

/* Handle one received request frame. `source_ep` is the vendor OUT endpoint
 * the frame arrived on (HN_EP_CMD_OUT or HN_EP_DATA_OUT). */
void hn_dispatch_frame(const hn_frame_t *frame, uint8_t source_ep);

/* Main-loop housekeeping (e.g. deferred reset reboot). */
void hn_dispatch_task(void);

#endif /* HN_DISPATCH_H_ */
