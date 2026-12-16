// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches of pad's host implementation (pad/host/pad_host.c), for host tests and the host build's
// driver only: the scripted pad. Samples are in pad's physical bits (pad/pad_port.h: circle and cross where
// pad.h has Confirm and Cancel). Not part of pad.h: nothing on the PSP has them, and no module includes it.

#ifndef US_PAD_HOST_H
#define US_PAD_HOST_H

#include <stdint.h>

#include "pad/pad_port.h"

// Puts the pad back: nothing held, the stick centred, nothing fails.
void us_pad_host_reset(void);

// Sets what the next samples read: physical buttons and the stick's raw axes.
void us_pad_host_set(uint32_t buttons, uint8_t lx, uint8_t ly);

// Makes the sampling set-up (`init` true) or the sample fail with `code` (negative); 0 makes it succeed.
void us_pad_host_fail(bool init, int32_t code);

#endif // US_PAD_HOST_H
