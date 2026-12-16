// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The logic of pad.h both platforms share: the confirm swap from the system setting (ADR-0055), the stick's
// dead zone (ui.md section 1), firmware results kept for the log. The platform calls are pad_port.h's.

#include "pad/pad.h"

#include "gen/us_budget.h"
#include "pad/pad_port.h"
#include "sys/sys.h"

// Every button bit of a sample.
#define BUTTONS ((US_PAD_RIGHT << 1u) - 1u)

static struct {
    bool cross_confirms;
    int32_t last_code;
} s;

// Keeps a failing firmware result for the log.
static void keep(int32_t code) {
    if (code < 0) {
        s.last_code = code;
    }
}

bool us_pad_init(void) {
    s.cross_confirms = us_sys_confirm_button() == US_SYS_CONFIRM_CROSS;
    const int32_t rc = us_pad_port_init();
    keep(rc);
    return rc >= 0;
}

// An axis's offset from the centre of its range beyond the dead zone, 0 inside it.
static int32_t axis(uint8_t raw) {
    const int32_t centre = (int32_t)((US_BUDGET_PAD_ANALOG_AXIS_MAX + 1u) / 2u);
    const int32_t zone = (int32_t)US_BUDGET_PAD_ANALOG_DEAD_ZONE;
    const int32_t v = (int32_t)raw - centre;
    if (v > zone) {
        return v - zone;
    }
    if (v < -zone) {
        return v + zone;
    }
    return 0;
}

us_pad_t us_pad_sample(void) {
    us_pad_port_sample_t raw = {.buttons = 0, .lx = 0, .ly = 0};
    const int32_t rc = us_pad_port_sample(&raw);
    if (rc < 0) {
        keep(rc);
        return (us_pad_t){.held = 0, .stick_x = 0, .stick_y = 0};
    }
    uint32_t held = raw.buttons & BUTTONS;
    if (s.cross_confirms) {
        // the physical cross is Confirm and the circle Cancel: the two bits trade places
        const uint32_t circle = held & US_PAD_PORT_CIRCLE;
        const uint32_t cross = held & US_PAD_PORT_CROSS;
        held = (held & ~(US_PAD_PORT_CIRCLE | US_PAD_PORT_CROSS)) | (cross != 0u ? US_PAD_CONFIRM : 0u) |
               (circle != 0u ? US_PAD_CANCEL : 0u);
    }
    return (us_pad_t){.held = held, .stick_x = axis(raw.lx), .stick_y = axis(raw.ly)};
}

bool us_pad_cross_confirms(void) {
    return s.cross_confirms;
}

int32_t us_pad_last_firmware_code(void) {
    return s.last_code;
}
