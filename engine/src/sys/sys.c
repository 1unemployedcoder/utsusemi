// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The logic of sys.h both platforms share: firmware results into us_err_t (the raw code kept), event
// counters into events, the clock's read back, the range checks of cache maintenance, the seal of boot
// allocation. The platform calls are sys_port.h's.

#include "sys/sys.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "sys/sys_port.h"

static struct {
    // The last failing firmware result; any thread may store one, a 32-bit store is atomic on both
    // platforms, and the latest wins, so it carries no owner.
    int32_t last_code;
    // The event counts the previous us_sys_poll_events saw.
    us_sys_port_counts_t events_seen; // owner: main
    // The callbacks thread, set by us_sys_init before any other thread starts: -1 until then.
    int32_t cb_id;
    uint32_t cb_known;
    bool vol_held;    // owner: main; the volatile partition is locked (a lock granted, no unlock since)
    bool vol_again;   // owner: main; a release unlocked it: the end of the last reason locks it again
    uint32_t vol_why; // owner: main; the reasons open (us_sys_volatile_why_t bits)
} s;

// Keeps a failing firmware result for the log; true when `code` is a failure.
static bool failed(int32_t code) {
    if (code < 0) {
        US_STORE_REL(&s.last_code, code);
        return true;
    }
    return false;
}

us_err_t us_sys_init(void) {
    const us_sys_thread_desc_t cb = {
        .name = US_BUDGET_THREAD_US_CB_NAME,
        .priority = US_BUDGET_THREAD_US_CB_PRIORITY,
        .stack_bytes = US_BUDGET_THREAD_US_CB_STACK_BYTES,
    };
    int32_t id = -1;
    s.cb_known = 0;
    if (failed(us_sys_port_start_callbacks(&cb, &id))) {
        return US_E_THREAD;
    }
    s.cb_id = id;
    s.cb_known = 1;
    return US_OK;
}

void us_sys_exit(void) {
    us_sys_port_exit();
}

int32_t us_sys_last_firmware_code(void) {
    return US_LOAD_ACQ(&s.last_code);
}

us_err_t us_sys_thread_start(const us_sys_thread_desc_t *desc, us_sys_entry_t entry, void *arg, us_sys_thread_t *out) {
    int32_t id = -1;
    const bool bad = failed(us_sys_port_thread_start(desc, entry, arg, &id));
    *out = (us_sys_thread_t){.id = bad ? -1 : id};
    return bad ? US_E_THREAD : US_OK;
}

us_sys_thread_t us_sys_thread_self(void) {
    return (us_sys_thread_t){.id = us_sys_port_thread_self()};
}

us_sys_thread_t us_sys_callbacks_thread(void) {
    // an id of 0 asks the firmware about the calling thread: never handed out before the thread exists
    return (us_sys_thread_t){.id = s.cb_known != 0u ? s.cb_id : -1};
}

uint32_t us_sys_thread_stack_free(us_sys_thread_t thread) {
    return us_sys_port_stack_free(thread.id);
}

void us_sys_thread_priority(us_sys_thread_t thread, uint32_t priority) {
    (void)failed(us_sys_port_thread_priority(thread.id, priority));
}

uint64_t us_sys_thread_run_us(us_sys_thread_t thread) {
    return us_sys_port_run_us(thread.id);
}

void us_sys_sleep_us(uint32_t us) {
    (void)failed(us_sys_port_sleep_us(us));
}

uint64_t us_sys_time_us(void) {
    return us_sys_port_time_us();
}

us_sys_events_t us_sys_poll_events(void) {
    us_sys_port_counts_t now;
    us_sys_port_counts(&now);
    // counters only grow (by one per notification), so a difference is the number since the last poll,
    // wrap included
    const us_sys_events_t ev = {
        .exit = now.exits != s.events_seen.exits,
        .suspend = now.suspends != s.events_seen.suspends,
        .resume = now.resumes != s.events_seen.resumes,
        .battery_low = now.lows != s.events_seen.lows,
    };
    s.events_seen = now;
    return ev;
}

us_sys_clock_t us_sys_clock_assert(void) {
    us_sys_clock_t c = {.as_requested = false, .set_code = 0, .cpu_mhz = 0, .bus_mhz = 0};
    // the clock of ADR-0006 (spec/modules.toml runtime.sys.params)
    c.set_code =
        us_sys_port_clock_set(US_BUDGET_SYS_CLOCK_PLL_MHZ, US_BUDGET_SYS_CLOCK_CPU_MHZ, US_BUDGET_SYS_CLOCK_BUS_MHZ);
    (void)failed(c.set_code);
    us_sys_port_clock_read(&c.cpu_mhz, &c.bus_mhz);
    // the read back decides (INV-SYS-9): a firmware that accepts the request and keeps another clock (an
    // ARK-4 override) is caught here, not by the request's result
    c.as_requested =
        c.set_code >= 0 && c.cpu_mhz == US_BUDGET_SYS_CLOCK_CPU_MHZ && c.bus_mhz == US_BUDGET_SYS_CLOCK_BUS_MHZ;
    return c;
}

bool us_sys_power_lock(void) {
    return !failed(us_sys_port_power_lock());
}

void us_sys_power_unlock(void) {
    (void)failed(us_sys_port_power_unlock());
}

bool us_sys_power_tick(void) {
    return !failed(us_sys_port_power_tick());
}

uint32_t us_sys_mem_max_free(void) {
    return us_sys_port_mem_max_free();
}

us_err_t us_sys_mem_alloc(uint32_t bytes, void **out) {
    *out = NULL;
    if (us_mem_sealed()) {
        return US_E_MEM_SEALED;
    }
    if (bytes == 0u || bytes > UINT32_MAX - (US_DMA_ALIGN - 1u)) {
        return US_E_MEM_BUDGET;
    }
    void *p = NULL;
    if (failed(us_sys_port_mem_alloc((bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u), &p))) {
        return US_E_MEM_BUDGET;
    }
    US_ASSERT(p != NULL && (uintptr_t)p % US_DMA_ALIGN == 0u);
    *out = p;
    return US_OK;
}

bool us_sys_volatile_lock(us_dma_buf_t *out) {
    void *p = NULL;
    uint32_t bytes = 0;
    *out = (us_dma_buf_t){.ptr = NULL, .bytes = 0};
    if (s.vol_why != 0u) {
        return false; // the firmware's while a suspend or a utility needs it
    }
    if (failed(us_sys_port_volatile_lock(&p, &bytes))) {
        return false;
    }
    // the partition is page-aligned on the PSP; the check keeps the us_dma_buf_t promise on any platform
    US_ASSERT(p != NULL && (uintptr_t)p % US_DMA_ALIGN == 0u);
    *out = (us_dma_buf_t){.ptr = p, .bytes = bytes & ~(US_DMA_ALIGN - 1u)};
    s.vol_held = true;
    return true;
}

void us_sys_volatile_unlock(void) {
    s.vol_held = false;
    (void)failed(us_sys_port_volatile_unlock());
}

bool us_sys_volatile_held(void) {
    return s.vol_held;
}

void us_sys_volatile_release(us_sys_volatile_why_t why) {
    s.vol_why |= (uint32_t)why;
    if (s.vol_held) {
        us_sys_volatile_unlock();
        s.vol_again = true;
    }
}

bool us_sys_volatile_retake(us_sys_volatile_why_t why) {
    s.vol_why &= ~(uint32_t)why;
    if (s.vol_why != 0u || !s.vol_again) {
        return true; // another reason still needs it, or nothing was released
    }
    s.vol_again = false;
    us_dma_buf_t buf;
    return us_sys_volatile_lock(&buf);
}

// The range [offset, offset + bytes) of `buf` in whole granules, so that maintenance never reaches a
// neighbour's cache line (C-MEM-2).
static const uint8_t *dma_range(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes) {
    US_ASSERT(buf->ptr != NULL && (uintptr_t)buf->ptr % US_DMA_ALIGN == 0u && buf->bytes % US_DMA_ALIGN == 0u);
    US_ASSERT(offset % US_DMA_ALIGN == 0u && bytes % US_DMA_ALIGN == 0u);
    US_ASSERT(offset <= buf->bytes && bytes <= buf->bytes - offset);
    return (const uint8_t *)buf->ptr + offset;
}

void us_sys_dma_to_device(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes) {
    const uint8_t *p = dma_range(buf, offset, bytes);
    if (bytes != 0u) {
        us_sys_port_dcache_writeback(p, bytes);
    }
}

void us_sys_dma_from_device(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes) {
    const uint8_t *p = dma_range(buf, offset, bytes);
    if (bytes != 0u) {
        us_sys_port_dcache_invalidate(p, bytes);
    }
}

us_sys_confirm_t us_sys_confirm_button(void) {
    int32_t v = 1;
    if (failed(us_sys_port_confirm_button(&v))) {
        return US_SYS_CONFIRM_CROSS;
    }
    return v == 0 ? US_SYS_CONFIRM_CIRCLE : US_SYS_CONFIRM_CROSS;
}

int32_t us_sys_language(void) {
    int32_t v = 0;
    (void)failed(us_sys_port_language(&v));
    return v;
}

bool us_sys_local_time(us_sys_date_t *out) {
    us_sys_date_t d = {0};
    const bool read = !failed(us_sys_port_local_time(&d));
    const bool valid = read && d.month >= 1u && d.month <= 12u && d.day >= 1u && d.day <= 31u && d.hour < 24u &&
                       d.minute < 60u && d.second < 60u;
    *out = valid ? d : (us_sys_date_t){0};
    return valid;
}

us_err_t us_sys_module_load(us_sys_module_t module) {
    return failed(us_sys_port_module_load(module)) ? US_E_MODULE_LOAD : US_OK;
}

us_err_t us_sys_term(void) {
    if (s.vol_held) {
        us_sys_volatile_unlock(); // the volatile partition is the firmware's again (Check 3's item 6 may hold it)
    }
    return failed(us_sys_port_term()) ? US_E_THREAD : US_OK;
}

void us_sys_unload_self(void) {
    (void)failed(us_sys_port_unload_self()); // refused: kept, and the program exits instead
    us_sys_port_exit();
}
