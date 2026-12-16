// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The utility's thread priorities a start gave, as dlg's host implementation keeps them (dlg/host/dlg_host.h),
// against the two sets of spec/modules.toml runtime.dlg.params (architecture.md section 5), shared by test_dlg.c,
// test_save.c and test_ui_screens.c: a request the player waits for runs the utility's threads at the Stage 0
// values (graphics 0x11, access 0x13, font 0x12, sound 0x10: utility_*_priority), the safe point's save of the
// system record, which plays on, at the same order below every runtime thread (graphics 0x22, access 0x24, font
// 0x23, sound 0x21: utility_background_*_priority).

#ifndef US_TEST_DLG_H
#define US_TEST_DLG_H

#include <stdbool.h>
#include <stdint.h>

#include "dlg/host/dlg_host.h"
#include "gen/us_budget.h"

// Whether start `k` since the host's reset (below US_DLG_HOST_STARTS_KEPT) gave the utility's threads the background
// set (`background`) or the set of a request the player waits for.
static inline bool td_priorities(uint32_t k, bool background) {
    const us_dlg_host_seen_t seen = us_dlg_host_seen();
    if (k >= seen.starts || k >= US_DLG_HOST_STARTS_KEPT) {
        return false;
    }
    const us_dlg_host_priorities_t p = seen.priority[k];
    if (background) {
        return p.graphics == (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_GRAPHICS_PRIORITY &&
               p.access == (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_ACCESS_PRIORITY &&
               p.font == (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_FONT_PRIORITY &&
               p.sound == (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_SOUND_PRIORITY;
    }
    return p.graphics == (int32_t)US_BUDGET_DLG_UTILITY_GRAPHICS_PRIORITY &&
           p.access == (int32_t)US_BUDGET_DLG_UTILITY_ACCESS_PRIORITY &&
           p.font == (int32_t)US_BUDGET_DLG_UTILITY_FONT_PRIORITY &&
           p.sound == (int32_t)US_BUDGET_DLG_UTILITY_SOUND_PRIORITY;
}

// Whether starts `first` .. `last` (inclusive) all gave the set td_priorities names.
static inline bool td_priorities_all(uint32_t first, uint32_t last, bool background) {
    for (uint32_t k = first; k <= last; k++) {
        if (!td_priorities(k, background)) {
            return false;
        }
    }
    return true;
}

#endif // US_TEST_DLG_H
