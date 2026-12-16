// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// pad's private seam between the logic both platforms share (pad.c) and the platform itself: implemented by
// pad/psp/pad_psp.c on the firmware and by pad/host/pad_host.c on macOS. A sample is in physical buttons, the
// bits below (the same positions as pad.h's, with circle and cross where Confirm and Cancel are), and the
// stick's raw axes; pad.c applies the confirm swap and the dead zone. Results are the firmware's raw codes
// (negative: an error). Not a public header: only pad and its host switches include it.

#ifndef US_PAD_PORT_H
#define US_PAD_PORT_H

#include "pad/pad.h"

// The physical circle and cross; every other bit is the pad.h button of the same position.
#define US_PAD_PORT_CIRCLE US_PAD_CONFIRM
#define US_PAD_PORT_CROSS  US_PAD_CANCEL

// A raw sample: physical buttons and the stick's axes, 0 .. runtime.pad.params.analog_axis_max each.
typedef struct us_pad_port_sample_t {
    uint32_t buttons; // physical bits as above
    uint8_t lx;       // the stick's x, left to right
    uint8_t ly;       // the stick's y, top to bottom
} us_pad_port_sample_t;

// Sets the firmware's sampling up (analog mode, the normal cycle); its result code.
US_THREADS(main)
int32_t us_pad_port_init(void);

// Reads the controller now into `*out`; its result code.
US_THREADS(main)
int32_t us_pad_port_sample(us_pad_port_sample_t *out);

#endif // US_PAD_PORT_H
