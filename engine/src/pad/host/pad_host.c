// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// pad on macOS (pad_port.h; ADR-0063): a scripted pad whose samples the tests and the host driver set
// (pad_host.h).

#include "pad/host/pad_host.h"

// The stick's rest position on the host: the centre of the axis range.
#define CENTRE 128u

static struct {
    us_pad_port_sample_t next;
    int32_t init_code;
    int32_t sample_code;
} s = {.next = {.buttons = 0, .lx = CENTRE, .ly = CENTRE}, .init_code = 0, .sample_code = 0};

void us_pad_host_reset(void) {
    s.next = (us_pad_port_sample_t){.buttons = 0, .lx = CENTRE, .ly = CENTRE};
    s.init_code = 0;
    s.sample_code = 0;
}

void us_pad_host_set(uint32_t buttons, uint8_t lx, uint8_t ly) {
    s.next = (us_pad_port_sample_t){.buttons = buttons, .lx = lx, .ly = ly};
}

void us_pad_host_fail(bool init, int32_t code) {
    if (init) {
        s.init_code = code;
    } else {
        s.sample_code = code;
    }
}

int32_t us_pad_port_init(void) {
    return s.init_code;
}

int32_t us_pad_port_sample(us_pad_port_sample_t *out) {
    if (s.sample_code < 0) {
        return s.sample_code;
    }
    *out = s.next;
    return 1; // one sample read, as the firmware counts
}
