// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// sys's private seam between the logic both platforms share (sys.c) and the platform itself: every
// function here is implemented twice, by sys/psp/sys_psp.c on the firmware and by sys/host/sys_host.c on
// macOS. Results are the firmware's raw codes (negative: an error); sys.c turns them into us_err_t and
// keeps the last failing one. Not a public header: only sys includes it.

#ifndef US_SYS_PORT_H
#define US_SYS_PORT_H

#include "sys/sys.h"

// The notifications the callbacks thread has counted since boot, each counter written by it alone.
typedef struct us_sys_port_counts_t {
    uint32_t exits;    // exit callbacks (the HOME menu's quit)
    uint32_t suspends; // power callbacks reporting a suspend
    uint32_t resumes;  // power callbacks reporting a completed resume
    uint32_t lows;     // rises of the low-battery flag
} us_sys_port_counts_t;

// Reads the counters (acquire). Main.
US_THREADS(main)
void us_sys_port_counts(us_sys_port_counts_t *out);

// Creates and starts the callbacks thread of `cb`; its result code, and its id in `*id`.
US_THREADS(main)
int32_t us_sys_port_start_callbacks(const us_sys_thread_desc_t *cb, int32_t *id);

// Creates and starts a thread running entry(arg); its result code, and its id in `*id`.
US_THREADS(main)
int32_t us_sys_port_thread_start(const us_sys_thread_desc_t *desc, us_sys_entry_t entry, void *arg, int32_t *id);

// The calling thread's id.
US_THREADS(any)
int32_t us_sys_port_thread_self(void);

// Sets a thread's priority; its result code.
US_THREADS(any)
int32_t us_sys_port_thread_priority(int32_t id, uint32_t priority);

// The untouched bytes of a thread's stack, 0 when unknown.
US_THREADS(any)
uint32_t us_sys_port_stack_free(int32_t id);

// A thread's run time since it started (microseconds), 0 when unknown.
US_THREADS(any)
uint64_t us_sys_port_run_us(int32_t id);

// Blocks for at least `us` microseconds (the host yields once); its result code.
US_THREADS(any)
int32_t us_sys_port_sleep_us(uint32_t us);

// Microseconds since boot.
US_THREADS(any)
uint64_t us_sys_port_time_us(void);

// Returns to the system menu.
US_THREADS(any)
US_NORETURN void us_sys_port_exit(void);

// Requests the clock; its result code.
US_THREADS(main)
int32_t us_sys_port_clock_set(uint32_t pll_mhz, uint32_t cpu_mhz, uint32_t bus_mhz);

// Reads the CPU and bus clocks in MHz.
US_THREADS(main)
void us_sys_port_clock_read(uint32_t *cpu_mhz, uint32_t *bus_mhz);

// Takes the power lock; its result code.
US_THREADS(main, loader)
int32_t us_sys_port_power_lock(void);

// Releases the power lock; its result code.
US_THREADS(main, loader)
int32_t us_sys_port_power_unlock(void);

// The display power tick; its result code.
US_THREADS(main)
int32_t us_sys_port_power_tick(void);

// The largest free partition-2 block in bytes.
US_THREADS(main)
uint32_t us_sys_port_mem_max_free(void);

// Allocates a partition-2 block of `bytes` (rounded up to whole DMA granules by the caller); its result
// code, and the block's first byte in `*out`.
US_THREADS(main)
int32_t us_sys_port_mem_alloc(uint32_t bytes, void **out);

// Locks the volatile partition; its result code, and the partition in `*ptr`, `*bytes`.
US_THREADS(main)
int32_t us_sys_port_volatile_lock(void **ptr, uint32_t *bytes);

// Unlocks the volatile partition; its result code.
US_THREADS(main)
int32_t us_sys_port_volatile_unlock(void);

// Writes back the data-cache lines of `bytes` at `p` (both multiples of US_DMA_ALIGN).
US_THREADS(any)
void us_sys_port_dcache_writeback(const void *p, uint32_t bytes);

// Drops the data-cache lines of `bytes` at `p` without writing them back (both multiples of US_DMA_ALIGN).
US_THREADS(any)
void us_sys_port_dcache_invalidate(const void *p, uint32_t bytes);

// Reads the confirm-button setting (0 circle, 1 cross); its result code.
US_THREADS(main)
int32_t us_sys_port_confirm_button(int32_t *value);

// Reads the language setting (the firmware's number; English when it cannot tell); its result code.
US_THREADS(main)
int32_t us_sys_port_language(int32_t *value);

// Reads the local time; its result code.
US_THREADS(main)
int32_t us_sys_port_local_time(us_sys_date_t *out);

// Loads a firmware module; its result code, already-loaded counting as success.
US_THREADS(main)
int32_t us_sys_port_module_load(us_sys_module_t module);

// Ends every other thread of the program's module, gives the power callback's slot back, unloads the modules
// us_sys_port_module_load loaded and frees every block us_sys_port_mem_alloc gave (us_sys_term); the first failing
// result code, the rest done regardless.
US_THREADS(main)
int32_t us_sys_port_term(void);

// Unloads the program's module with its calling thread (us_sys_unload_self); returns only when the kernel refuses,
// with its result code.
US_THREADS(main)
int32_t us_sys_port_unload_self(void);

#endif // US_SYS_PORT_H
