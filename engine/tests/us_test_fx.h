// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The fx module's host-test harness, shared by test_fx.c and test_fx_blur.c: gpu booted over its host recorder, frames
// whose events the tests read, and the checks every pass shares (the base draw state left behind, the blend set).

#ifndef US_TEST_FX_H
#define US_TEST_FX_H

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/gpu_port.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"
#include "vram/vram.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

#define SUB US_GPU_SUB

static inline const us_gpu_host_event_t *ev(uint32_t i) {
    static const us_gpu_host_event_t none = {.kind = US_GPU_HOST_NONE};
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    return i < n ? &e[i] : &none;
}

static inline uint32_t ev_count(void) {
    uint32_t n = 0;
    (void)us_gpu_host_events(&n);
    return n;
}

static inline uint32_t count(us_gpu_host_kind_t kind, uint32_t from) {
    uint32_t n = 0;
    for (uint32_t i = from; i < ev_count(); i++) {
        n += ev(i)->kind == kind ? 1u : 0u;
    }
    return n;
}

static inline uint32_t find(us_gpu_host_kind_t kind, uint32_t from) {
    for (uint32_t i = from; i < ev_count(); i++) {
        if (ev(i)->kind == kind) {
            return i;
        }
    }
    return UINT32_MAX;
}

// The last event of `kind` at or after `from`, or UINT32_MAX.
static inline uint32_t last(us_gpu_host_kind_t kind, uint32_t from) {
    uint32_t at = UINT32_MAX;
    for (uint32_t i = from; i < ev_count(); i++) {
        at = ev(i)->kind == kind ? i : at;
    }
    return at;
}

// The last SET of `cap` at or after `from` turned it off (or none was set).
static inline bool ends_off(us_gpu_port_cap_t cap, uint32_t from) {
    int on = -1;
    for (uint32_t i = from; i < ev_count(); i++) {
        if (ev(i)->kind == US_GPU_HOST_SET && ev(i)->a == (uint32_t)cap) {
            on = (int)ev(i)->b;
        }
    }
    return on != 1;
}

// A pass that started at event `from` left gpu's base draw state: no blend, no logic operation, texels
// unmodulated, the back buffer's 8888 view the target.
static inline bool base_state_after(uint32_t from) {
    const uint32_t m = last(US_GPU_HOST_MODULATE, from);
    const uint32_t t = last(US_GPU_HOST_TARGET, from);
    const uint32_t a = last(US_GPU_HOST_ALIAS16, from);
    const bool target_ok = (a == UINT32_MAX || (t != UINT32_MAX && t > a)) &&
                           (t == UINT32_MAX || ev(t)->surface.offset == us_gpu_back_buffer().offset);
    return ends_off(US_GPU_PORT_CAP_BLEND, from) && ends_off(US_GPU_PORT_CAP_LOGIC_OP, from) &&
           (m == UINT32_MAX || ev(m)->a == 0xFFFFFFFFu) && target_ok;
}

static inline bool blend_is(const us_gpu_host_event_t *e, us_gpu_blend_op_t op, us_gpu_factor_t src,
                            us_gpu_factor_t dst, uint32_t src_fix, uint32_t dst_fix) {
    const us_gpu_blend_t *b = &e->blend;
    return e->kind == US_GPU_HOST_BLEND && b->op == op && b->src == src && b->dst == dst &&
           (src != US_GPU_FACTOR_FIX || b->src_fix == src_fix) && (dst != US_GPU_FACTOR_FIX || b->dst_fix == dst_fix);
}

static inline uint32_t grey(uint32_t f) {
    return f * 0x010101u;
}

static inline bool died_in(us_test_death_t d, const char *file) {
    return d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, file) == 0 && d.trapped;
}

// A fresh frame with the back buffer cleared (the scene a pass reads) and SNAP kept across frames, as render
// declares it during a transition (INV-GPU-8); the recorder's counters from zero.
static inline uint32_t frame_start(void) {
    us_gpu_host_reset();
    us_gpu_host_keep(US_VRAM_SNAP_OFFSET, US_VRAM_SNAP_BYTES);
    us_gpu_frame_begin();
    us_gpu_clear(0xFF000000u);
    return ev_count();
}

// Ends the frame: no pass read VRAM no earlier draw of the list wrote (INV-GPU-8).
static inline void frame_finish(void) {
    us_gpu_frame_end();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u);
}

// Boots sys and gpu over the host recorder (once a process).
static inline void fx_test_boot(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t arena;
    us_mem_arena_init(&arena, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&arena) == US_OK);
}

#endif // US_TEST_FX_H
