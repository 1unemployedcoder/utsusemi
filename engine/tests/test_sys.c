// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module sys (its shared logic, sys.c, over the host platform and its switches,
// sys/host/sys_host.h): firmware failures into us_err_t, events, the clock's read back (INV-SYS-9), the
// data-cache ranges (INV-GPU-4), stack high-water marks of real threads (INV-MEM-5), boot memory and its
// seal, the volatile partition's release and retake, power, the system parameter and module loads. What only the
// firmware shows (a real suspend, a stale cache line, a clock override) is T-HW-REG's and T-HW-SYS's.

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "sys/sys.h"
#include "us_test.h"
#include "us_test_death.h"

static void test_init_and_events(void) {
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_callbacks_thread().id == -1); // not started yet
    US_TEST_CHECK(us_sys_init() == US_OK);
    // the callbacks thread's handle, for its stack mark (INV-MEM-5): a painted stack, mostly untouched
    const us_sys_thread_t cb = us_sys_callbacks_thread();
    US_TEST_CHECK(cb.id > 0 && us_sys_thread_stack_free(cb) > US_BUDGET_THREAD_US_CB_STACK_BYTES / 2u);
    us_sys_events_t ev = us_sys_poll_events();
    US_TEST_CHECK(!ev.exit && !ev.suspend && !ev.resume && !ev.battery_low);
    us_sys_host_raise(US_SYS_HOST_EXIT);
    ev = us_sys_poll_events();
    US_TEST_CHECK(ev.exit && !ev.suspend && !ev.resume && !ev.battery_low);
    US_TEST_CHECK(!us_sys_poll_events().exit); // taken once
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    us_sys_host_raise(US_SYS_HOST_RESUME);
    us_sys_host_raise(US_SYS_HOST_BATTERY_LOW);
    ev = us_sys_poll_events();
    US_TEST_CHECK(!ev.exit && ev.suspend && ev.resume && ev.battery_low);
    // a refused callbacks thread is a boot failure with the raw code kept for the log
    us_sys_host_fail(US_SYS_HOST_CALLBACKS, -0x7ABC);
    US_TEST_CHECK(us_sys_init() == US_E_THREAD && us_sys_last_firmware_code() == -0x7ABC);
    US_TEST_CHECK(us_sys_callbacks_thread().id == -1);
    us_sys_host_reset();
}

// INV-SYS-9: the clock is requested and read back; the read back decides, so an override that accepts the
// request and keeps another clock is reported, and so is a refused request.
static void test_clock(void) {
    us_sys_host_reset();
    us_sys_clock_t c = us_sys_clock_assert();
    US_TEST_CHECK(c.as_requested && c.set_code == 0 && c.cpu_mhz == 333u && c.bus_mhz == 166u);
    us_sys_host_clock_override(222, 111);
    c = us_sys_clock_assert();
    US_TEST_CHECK(!c.as_requested && c.set_code == 0 && c.cpu_mhz == 222u && c.bus_mhz == 111u);
    us_sys_host_clock_override(0, 0);
    us_sys_host_fail(US_SYS_HOST_CLOCK, -5);
    c = us_sys_clock_assert();
    US_TEST_CHECK(!c.as_requested && c.set_code == -5 && us_sys_last_firmware_code() == -5);
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_clock_assert().as_requested); // after a resume, asserted again
}

static void test_power(void) {
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_power_lock() && us_sys_host_power_locks() == 1u);
    us_sys_power_unlock();
    US_TEST_CHECK(us_sys_host_power_locks() == 0u);
    us_sys_host_fail(US_SYS_HOST_POWER_LOCK, -9);
    US_TEST_CHECK(!us_sys_power_lock() && us_sys_host_power_locks() == 0u && us_sys_last_firmware_code() == -9);
    US_TEST_CHECK(us_sys_power_tick() && us_sys_host_power_ticks() == 1u);
    us_sys_host_fail(US_SYS_HOST_POWER_TICK, -3);
    US_TEST_CHECK(!us_sys_power_tick() && us_sys_host_power_ticks() == 1u);
    us_sys_host_reset();
}

static us_dma_buf_t s_buf;

static void dma_odd_offset(void) {
    us_sys_dma_from_device(&s_buf, 32, 64);
}

static void dma_past_end(void) {
    us_sys_dma_to_device(&s_buf, 64, s_buf.bytes);
}

static void dma_not_a_buffer(void) {
    static US_ALIGNED(64) uint8_t raw[256];
    const us_dma_buf_t fake = {raw + 8, 128};
    us_sys_dma_to_device(&fake, 0, 128);
}

// INV-GPU-4 (the part the host shows): maintenance covers exactly the granule range asked for, of a buffer
// mem made; a range that is not whole granules of the buffer, or a buffer off the granule, stops the
// program (a partial line could drop a neighbour's data). The PSP's stale lines are T-HW-REG's.
static void test_dma(void) {
    static US_ALIGNED(64) uint8_t region[4096];
    us_mem_arena_t a;
    us_mem_arena_init(&a, region + 5, 4000);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 1000, &s_buf) == US_OK && s_buf.bytes == 1024u);
    us_sys_host_reset();
    us_sys_dma_to_device(&s_buf, 0, s_buf.bytes);
    us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.invalidates == 0u && d.last_writeback == 1u);
    US_TEST_CHECK(d.last_ptr == s_buf.ptr && d.last_bytes == 1024u);
    us_sys_dma_from_device(&s_buf, 64, 128);
    d = us_sys_host_dma();
    US_TEST_CHECK(d.invalidates == 1u && d.last_writeback == 0u && d.last_bytes == 128u);
    US_TEST_CHECK(d.last_ptr == (const uint8_t *)s_buf.ptr + 64);
    us_sys_dma_from_device(&s_buf, 1024, 0); // an empty range at the end: nothing reaches the platform
    US_TEST_CHECK(us_sys_host_dma().invalidates == 1u);
    const us_test_death_t odd = us_test_death(dma_odd_offset, true, false);
    US_TEST_CHECK(odd.hook_calls == 1 && odd.err == US_E_ASSERT && strcmp(odd.file, "sys.c") == 0);
    const us_test_death_t past = us_test_death(dma_past_end, true, false);
    US_TEST_CHECK(past.hook_calls == 1 && past.err == US_E_ASSERT && !past.returned);
    const us_test_death_t fake = us_test_death(dma_not_a_buffer, true, false);
    US_TEST_CHECK(fake.hook_calls == 1 && fake.err == US_E_ASSERT && !fake.returned);
}

typedef struct probe_t {
    uint32_t touch;  // stack bytes the thread's body writes
    uint32_t done;   // set by the thread when it has finished
    int32_t self_id; // what us_sys_thread_self said inside it
} probe_t;

// Writes `touch` bytes of stack in frames of LEVEL_BYTES (a frame stays under C-VLA-1's limit, and the
// runtime forbids recursion, so a chain of eight functions goes deep; each calls the next through a
// volatile pointer, which no compiler inlines into one frame, and writes its frame after the call returns,
// so the call is no tail call that would reuse the frame).
enum { LEVEL_BYTES = 1536 };
#define LEVEL(n, next)                                                                                                 \
    static void level##n(uint32_t touch) {                                                                             \
        volatile uint8_t buf[LEVEL_BYTES];                                                                             \
        void (*volatile go)(uint32_t) = next;                                                                          \
        if (touch > LEVEL_BYTES) {                                                                                     \
            go(touch - LEVEL_BYTES);                                                                                   \
        }                                                                                                              \
        for (uint32_t i = 0; i < LEVEL_BYTES && i < touch; i++) {                                                      \
            buf[i] = (uint8_t)i;                                                                                       \
        }                                                                                                              \
    }
static void level9(uint32_t touch) {
    (void)touch;
}
LEVEL(8, level9)
LEVEL(7, level8)
LEVEL(6, level7)
LEVEL(5, level6)
LEVEL(4, level5)
LEVEL(3, level4)
LEVEL(2, level3)
LEVEL(1, level2)

static void probe_body(void *arg) {
    probe_t *p = arg;
    void (*volatile go)(uint32_t) = level1;
    go(p->touch);
    p->self_id = us_sys_thread_self().id;
    US_STORE_REL(&p->done, 1u);
}

static void wait_done(probe_t *p) {
    while (US_LOAD_ACQ(&p->done) == 0u) {
        us_sys_sleep_us(1000);
    }
}

// INV-MEM-5 (the run-time half; the build-time half is lint.py stack): a thread's stack free is its
// high-water mark, measured on a painted stack as the PSP kernel measures it: a body that writes 12 KiB of
// locals in eight frames leaves less than its stack minus that untouched, and at least six frames' worth
// less than one that writes nothing (the two share the frames at the top).
static void test_threads(void) {
    us_sys_host_reset();
    const us_sys_thread_desc_t desc = {"us_probe", 0x30, 65536};
    probe_t deep = {.touch = 12288, .done = 0, .self_id = -1};
    probe_t shallow = {.touch = 0, .done = 0, .self_id = -1};
    us_sys_thread_t t_deep;
    us_sys_thread_t t_shallow;
    US_TEST_CHECK(us_sys_thread_start(&desc, probe_body, &deep, &t_deep) == US_OK);
    wait_done(&deep);
    US_TEST_CHECK(us_sys_thread_start(&desc, probe_body, &shallow, &t_shallow) == US_OK);
    wait_done(&shallow);
    US_TEST_CHECK(deep.self_id == t_deep.id && shallow.self_id == t_shallow.id && t_deep.id != t_shallow.id);
    const uint32_t free_deep = us_sys_thread_stack_free(t_deep);
    const uint32_t free_shallow = us_sys_thread_stack_free(t_shallow);
    US_TEST_CHECK(free_deep > 0u && free_deep <= 65536u - 12288u);
    US_TEST_CHECK(free_shallow >= 65536u / 2u &&
                  free_shallow - free_deep >= 6u * LEVEL_BYTES); // frames shared at the top
    US_TEST_CHECK(us_sys_thread_self().id == 0);                 // the main thread
    us_sys_host_fail(US_SYS_HOST_THREAD, -2);
    us_sys_thread_t t_bad = {7};
    US_TEST_CHECK(us_sys_thread_start(&desc, probe_body, &deep, &t_bad) == US_E_THREAD && t_bad.id == -1);
    us_sys_host_reset();
}

static void test_time(void) {
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_time_us() == 0u);
    us_sys_host_advance_us(16683);
    us_sys_sleep_us(500000); // the host's sleep does not move the virtual clock
    US_TEST_CHECK(us_sys_time_us() == 16683u);
    us_sys_host_reset();
}

static void test_params_and_modules(void) {
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_confirm_button() == US_SYS_CONFIRM_CIRCLE);
    us_sys_host_set_confirm(1);
    US_TEST_CHECK(us_sys_confirm_button() == US_SYS_CONFIRM_CROSS);
    us_sys_host_set_confirm(0);
    us_sys_host_fail(US_SYS_HOST_CONFIRM, -1);
    US_TEST_CHECK(us_sys_confirm_button() == US_SYS_CONFIRM_CROSS); // the default when it cannot tell
    // the language: the setting as it is, English (the firmware's 1) when the firmware cannot tell
    US_TEST_CHECK(us_sys_language() == 1);
    us_sys_host_set_language(0);
    US_TEST_CHECK(us_sys_language() == 0);
    us_sys_host_fail(US_SYS_HOST_LANGUAGE, -0x21);
    US_TEST_CHECK(us_sys_language() == 1 && us_sys_last_firmware_code() == -0x21);
    US_TEST_CHECK(us_sys_module_load(US_SYS_MODULE_AVCODEC) == US_OK);
    us_sys_host_fail(US_SYS_HOST_MODULE, -0x1234);
    US_TEST_CHECK(us_sys_module_load(US_SYS_MODULE_SASCORE) == US_E_MODULE_LOAD);
    US_TEST_CHECK(us_sys_last_firmware_code() == -0x1234);
    us_sys_host_reset();
}

// The end of a program that unloads itself (us_sys_term): every block us_sys_mem_alloc gave is free again, the modules
// it loaded are unloaded and the volatile partition it held is unlocked; a failure is reported with its raw code (the
// rest is done regardless).
static void test_term(void) {
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_term() == US_OK); // what earlier tests took
    const uint32_t before = us_sys_mem_max_free();
    void *p = NULL;
    US_TEST_CHECK(us_sys_mem_alloc(4096, &p) == US_OK && us_sys_mem_alloc(100, &p) == US_OK);
    US_TEST_CHECK(us_sys_mem_max_free() < before);
    US_TEST_CHECK(us_sys_module_load(US_SYS_MODULE_AVCODEC) == US_OK);
    US_TEST_CHECK(us_sys_module_load(US_SYS_MODULE_SASCORE) == US_OK && us_sys_host_modules_loaded() == 2u);
    us_dma_buf_t vol;
    US_TEST_CHECK(us_sys_volatile_lock(&vol) && us_sys_host_volatile_locked());
    US_TEST_CHECK(us_sys_term() == US_OK && us_sys_mem_max_free() == before && us_sys_host_modules_loaded() == 0u);
    US_TEST_CHECK(!us_sys_host_volatile_locked() && !us_sys_volatile_held()); // handed back with the rest
    US_TEST_CHECK(us_sys_mem_alloc(100, &p) == US_OK);
    us_sys_host_fail(US_SYS_HOST_TERM, -0x55);
    US_TEST_CHECK(us_sys_term() == US_E_THREAD && us_sys_last_firmware_code() == -0x55);
    US_TEST_CHECK(us_sys_mem_max_free() == before);
    us_sys_host_reset();
}

static void exit_on_host(void) {
    us_sys_exit();
}

// INV-MEM-1 for partition memory: blocks on the granule until us_mem_seal, none after it. Runs last.
static void test_memory(void) {
    us_sys_host_reset();
    void *p = NULL;
    void *q = NULL;
    const uint32_t before = us_sys_mem_max_free();
    US_TEST_CHECK(us_sys_mem_alloc(100, &p) == US_OK && (uintptr_t)p % US_DMA_ALIGN == 0u);
    US_TEST_CHECK(us_sys_mem_alloc(64, &q) == US_OK && q == (uint8_t *)p + 128);
    US_TEST_CHECK(us_sys_mem_max_free() == before - 192u);
    US_TEST_CHECK(us_sys_mem_alloc(before, &p) == US_E_MEM_BUDGET && p == NULL);
    US_TEST_CHECK(us_sys_mem_alloc(0, &p) == US_E_MEM_BUDGET);
    us_sys_host_fail(US_SYS_HOST_MEM_ALLOC, -4);
    US_TEST_CHECK(us_sys_mem_alloc(64, &p) == US_E_MEM_BUDGET && us_sys_last_firmware_code() == -4);
    us_sys_host_reset();
    us_dma_buf_t v;
    US_TEST_CHECK(us_sys_volatile_lock(&v) && (uintptr_t)v.ptr % US_DMA_ALIGN == 0u && v.bytes == 4u << 20u);
    us_sys_volatile_unlock();
    us_sys_host_fail(US_SYS_HOST_VOLATILE, -6);
    US_TEST_CHECK(!us_sys_volatile_lock(&v) && v.ptr == NULL && v.bytes == 0u);
    us_sys_host_reset();
    const us_test_death_t ex = us_test_death(exit_on_host, true, false);
    US_TEST_CHECK(ex.hook_calls == 0 && ex.trapped && !ex.returned); // the host has no system menu to go to
    us_mem_seal();
    US_TEST_CHECK(us_sys_mem_alloc(64, &p) == US_E_MEM_SEALED && p == NULL);
}

// system.md sections 2 and 3: the volatile partition handed to the firmware for a suspend and a utility. A release
// unlocks what is held and refuses every lock until its reason ends; reasons stack (a suspend during a utility), and
// the end of the last one locks the partition again only if a release unlocked it. A lock the firmware refuses then
// is reported, its raw code kept.
static void test_volatile(void) {
    us_sys_host_reset();
    us_dma_buf_t v;
    US_TEST_CHECK(us_sys_volatile_lock(&v) && us_sys_volatile_held() && us_sys_host_volatile_locked());
    us_sys_volatile_release(US_SYS_VOLATILE_UTILITY);
    US_TEST_CHECK(!us_sys_volatile_held() && !us_sys_host_volatile_locked());
    US_TEST_CHECK(!us_sys_volatile_lock(&v) && v.ptr == NULL && !us_sys_host_volatile_locked()); // the firmware's now
    us_sys_volatile_release(US_SYS_VOLATILE_SUSPEND);
    US_TEST_CHECK(us_sys_volatile_retake(US_SYS_VOLATILE_UTILITY) && !us_sys_host_volatile_locked()); // still asleep
    US_TEST_CHECK(us_sys_volatile_retake(US_SYS_VOLATILE_SUSPEND) && us_sys_host_volatile_locked());
    US_TEST_CHECK(us_sys_volatile_held());
    us_sys_volatile_unlock();
    us_sys_volatile_release(US_SYS_VOLATILE_SUSPEND); // nothing held: nothing to take again
    US_TEST_CHECK(us_sys_volatile_retake(US_SYS_VOLATILE_SUSPEND) && !us_sys_host_volatile_locked());
    US_TEST_CHECK(us_sys_volatile_lock(&v)); // no reason open: a holder may lock
    us_sys_volatile_release(US_SYS_VOLATILE_SUSPEND);
    us_sys_host_fail(US_SYS_HOST_VOLATILE, -9);
    US_TEST_CHECK(!us_sys_volatile_retake(US_SYS_VOLATILE_SUSPEND) && us_sys_last_firmware_code() == -9);
    US_TEST_CHECK(!us_sys_volatile_held() && !us_sys_host_volatile_locked());
    us_sys_host_reset();
    US_TEST_CHECK(us_sys_volatile_lock(&v) && us_sys_volatile_retake(US_SYS_VOLATILE_UTILITY)); // a stray end: no-op
    us_sys_volatile_unlock();
}

int main(void) {
    test_init_and_events();
    test_clock();
    test_power();
    test_dma();
    test_threads();
    test_time();
    test_params_and_modules();
    test_volatile();
    test_term();
    test_memory();
    return us_test_result("test_sys");
}
