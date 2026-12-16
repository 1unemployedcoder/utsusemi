// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module pad (its shared logic, pad.c, over the scripted host pad, pad/host/pad_host.h):
// the confirm swap from the system setting (ADR-0055), the stick's dead zone (ui.md section 1), the button
// bits, and firmware failures kept for the log.

#include "gen/us_budget.h"
#include "pad/host/pad_host.h"
#include "pad/pad.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

#define CENTRE ((US_BUDGET_PAD_ANALOG_AXIS_MAX + 1u) / 2u)
#define ZONE   US_BUDGET_PAD_ANALOG_DEAD_ZONE

static us_pad_t sample(uint32_t buttons, uint32_t lx, uint32_t ly) {
    us_pad_host_set(buttons, (uint8_t)lx, (uint8_t)ly);
    return us_pad_sample();
}

// A Japanese PSP confirms with the circle, a western one with the cross: pad's Confirm and Cancel follow the
// system setting, and the glyph question answers with it.
static void test_confirm_swap(void) {
    us_sys_host_reset();
    us_pad_host_reset();
    US_TEST_CHECK(us_pad_init() && !us_pad_cross_confirms());
    US_TEST_CHECK(sample(US_PAD_PORT_CIRCLE, CENTRE, CENTRE).held == US_PAD_CONFIRM);
    US_TEST_CHECK(sample(US_PAD_PORT_CROSS, CENTRE, CENTRE).held == US_PAD_CANCEL);
    us_sys_host_set_confirm(1);
    US_TEST_CHECK(us_pad_init() && us_pad_cross_confirms());
    US_TEST_CHECK(sample(US_PAD_PORT_CROSS, CENTRE, CENTRE).held == US_PAD_CONFIRM);
    US_TEST_CHECK(sample(US_PAD_PORT_CIRCLE, CENTRE, CENTRE).held == US_PAD_CANCEL);
    US_TEST_CHECK(sample(US_PAD_PORT_CIRCLE | US_PAD_PORT_CROSS | US_PAD_START, CENTRE, CENTRE).held ==
                  (US_PAD_CONFIRM | US_PAD_CANCEL | US_PAD_START));
    US_TEST_CHECK(sample(US_PAD_TRIANGLE | US_PAD_L | US_PAD_DOWN, CENTRE, CENTRE).held ==
                  (US_PAD_TRIANGLE | US_PAD_L | US_PAD_DOWN)); // the other buttons never move
    us_sys_host_reset();
}

// Every bit pad names passes, nothing else does.
static void test_bits(void) {
    us_sys_host_reset();
    us_pad_host_reset();
    US_TEST_CHECK(us_pad_init());
    const uint32_t all = US_PAD_CONFIRM | US_PAD_CANCEL | US_PAD_TRIANGLE | US_PAD_SQUARE | US_PAD_L | US_PAD_R |
                         US_PAD_START | US_PAD_SELECT | US_PAD_UP | US_PAD_DOWN | US_PAD_LEFT | US_PAD_RIGHT;
    US_TEST_CHECK(sample(0xFFFFFFFFu, CENTRE, CENTRE).held == all);
    US_TEST_CHECK(sample(0, CENTRE, CENTRE).held == 0u);
}

// The dead zone: nothing within it of the centre, then the offset beyond its edge, both ways on both axes.
static void test_stick(void) {
    us_sys_host_reset();
    us_pad_host_reset();
    US_TEST_CHECK(us_pad_init());
    us_pad_t p = sample(0, CENTRE, CENTRE);
    US_TEST_CHECK(p.stick_x == 0 && p.stick_y == 0);
    p = sample(0, CENTRE + ZONE, CENTRE - ZONE);
    US_TEST_CHECK(p.stick_x == 0 && p.stick_y == 0);
    p = sample(0, CENTRE + ZONE + 1u, CENTRE - ZONE - 1u);
    US_TEST_CHECK(p.stick_x == 1 && p.stick_y == -1);
    p = sample(0, US_BUDGET_PAD_ANALOG_AXIS_MAX, 0);
    US_TEST_CHECK(p.stick_x == (int32_t)(US_BUDGET_PAD_ANALOG_AXIS_MAX - CENTRE - ZONE));
    US_TEST_CHECK(p.stick_y == -(int32_t)(CENTRE - ZONE));
}

// A refused set-up or sample keeps the raw code; a failed sample holds nothing and centres the stick.
static void test_failures(void) {
    us_sys_host_reset();
    us_pad_host_reset();
    us_pad_host_fail(true, -0x31);
    US_TEST_CHECK(!us_pad_init() && us_pad_last_firmware_code() == -0x31);
    us_pad_host_fail(true, 0);
    us_pad_host_fail(false, -0x32);
    const us_pad_t p = sample(US_PAD_PORT_CIRCLE, 0, 0);
    US_TEST_CHECK(p.held == 0u && p.stick_x == 0 && p.stick_y == 0 && us_pad_last_firmware_code() == -0x32);
    us_pad_host_reset();
}

int main(void) {
    test_confirm_swap();
    test_bits();
    test_stick();
    test_failures();
    return us_test_result("test_pad");
}
