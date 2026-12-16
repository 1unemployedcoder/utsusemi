// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: the PSPSDK header pspctrl.h (BSD) and its sample samples/controller/basic (the sampling
// set-up: cycle 0, analog mode); written from them, no code copied.
// pad on the firmware (pad_port.h): the sampling set-up and a sample in pad's physical bits.

#include <pspctrl.h>

#include "pad/pad_port.h"

// A firmware button and pad's physical bit for it.
typedef struct map_t {
    uint32_t psp;
    uint32_t ours;
} map_t;

static const map_t MAP[] = {
    {PSP_CTRL_CIRCLE, US_PAD_PORT_CIRCLE}, {PSP_CTRL_CROSS, US_PAD_PORT_CROSS}, {PSP_CTRL_TRIANGLE, US_PAD_TRIANGLE},
    {PSP_CTRL_SQUARE, US_PAD_SQUARE},      {PSP_CTRL_LTRIGGER, US_PAD_L},       {PSP_CTRL_RTRIGGER, US_PAD_R},
    {PSP_CTRL_START, US_PAD_START},        {PSP_CTRL_SELECT, US_PAD_SELECT},    {PSP_CTRL_UP, US_PAD_UP},
    {PSP_CTRL_DOWN, US_PAD_DOWN},          {PSP_CTRL_LEFT, US_PAD_LEFT},        {PSP_CTRL_RIGHT, US_PAD_RIGHT},
};

int32_t us_pad_port_init(void) {
    // both return the previous setting, or a negative code
    const int cycle = sceCtrlSetSamplingCycle(0);
    const int mode = sceCtrlSetSamplingMode(PSP_CTRL_MODE_ANALOG);
    if (cycle < 0) {
        return cycle;
    }
    return mode < 0 ? mode : 0;
}

int32_t us_pad_port_sample(us_pad_port_sample_t *out) {
    SceCtrlData d = {0};
    const int rc = sceCtrlPeekBufferPositive(&d, 1);
    if (rc < 0) {
        return rc;
    }
    uint32_t b = 0;
    for (uint32_t i = 0; i < sizeof MAP / sizeof MAP[0]; i++) {
        if ((d.Buttons & MAP[i].psp) != 0u) {
            b |= MAP[i].ours;
        }
    }
    *out = (us_pad_port_sample_t){.buttons = b, .lx = d.Lx, .ly = d.Ly};
    return rc;
}
