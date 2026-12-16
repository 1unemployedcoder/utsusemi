// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The controller (ADR-0055, ui.md section 1): one sample per frame, the system's confirm button applied
// (Confirm is the circle on a Japanese PSP and the cross on a western one, as the system setting says), and
// the analog stick with its dead zone. Edge detection, key repeat and what each button does are ui's. Two
// implementations behind this header: pad/psp/ (the firmware) and pad/host/ (macOS: a scripted pad,
// pad/host/pad_host.h); the logic both share is pad.c. While HOLD is on the firmware reports no buttons.

#ifndef US_PAD_H
#define US_PAD_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"

// The buttons of a sample, after the confirm swap: one bit each.
// Confirm: the system's confirm button (advance, select).
#define US_PAD_CONFIRM (1u << 0u)
// Cancel: the other of circle and cross (the in-game menu, back).
#define US_PAD_CANCEL (1u << 1u)
// The triangle.
#define US_PAD_TRIANGLE (1u << 2u)
// The square.
#define US_PAD_SQUARE (1u << 3u)
// The left shoulder button.
#define US_PAD_L (1u << 4u)
// The right shoulder button.
#define US_PAD_R (1u << 5u)
// START.
#define US_PAD_START (1u << 6u)
// SELECT.
#define US_PAD_SELECT (1u << 7u)
// The directional pad's up.
#define US_PAD_UP (1u << 8u)
// The directional pad's down.
#define US_PAD_DOWN (1u << 9u)
// The directional pad's left.
#define US_PAD_LEFT (1u << 10u)
// The directional pad's right.
#define US_PAD_RIGHT (1u << 11u)

// One sample of the controller.
typedef struct us_pad_t {
    uint32_t held; // the US_PAD_* buttons held at the sample
    // The stick's offset from its centre beyond the dead zone (spec/modules.toml
    // runtime.pad.params.analog_dead_zone): 0 inside it, growing from 1 past its edge; right and down are
    // positive. It only scrolls (ui.md section 1).
    int32_t stick_x;
    int32_t stick_y; // as stick_x, down positive
} us_pad_t;

// Starts sampling with the stick (the firmware's analog mode, at the PSPSDK's normal sampling cycle) and
// reads the system's confirm button once (it cannot change while the game runs). True when the firmware accepted the
// set-up; false keeps the raw code (us_pad_last_firmware_code) and samples may then lack the stick. Boot,
// main.
US_THREADS(main)
bool us_pad_init(void);

// Samples the controller now (frame phase 1: architecture.md section 6). A failed read is a sample with
// nothing held and the stick centred, the raw code kept. Main.
US_THREADS(main)
us_pad_t us_pad_sample(void);

// Whether the cross confirms (a western PSP) rather than the circle: the glyph `{confirm}` stands for in a
// message (ADR-0055). Main, after us_pad_init.
US_THREADS(main)
bool us_pad_cross_confirms(void);

// The raw result of the last firmware call pad judged a failure (0 when none), for the log. Main.
US_THREADS(main)
int32_t us_pad_last_firmware_code(void);

#endif // US_PAD_H
