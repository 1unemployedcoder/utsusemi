// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches and records of sys's host implementation (sys/host/sys_host.c), for host tests and the
// host build's driver only: the virtual clock, the callbacks a PSP would make, firmware calls made to
// fail, and what the data-cache and power calls were asked to do. Not part of sys.h: nothing on the PSP
// has them, and no module includes this header.

#ifndef US_SYS_HOST_H
#define US_SYS_HOST_H

#include <stdbool.h>
#include <stdint.h>

#include "sys/sys.h"

// A notification the PSP's callbacks thread counts.
typedef enum us_sys_host_event_t {
    US_SYS_HOST_EXIT = 0,
    US_SYS_HOST_SUSPEND = 1,
    US_SYS_HOST_RESUME = 2,
    US_SYS_HOST_BATTERY_LOW = 3,
} us_sys_host_event_t;

// A firmware call the host can make fail.
typedef enum us_sys_host_call_t {
    US_SYS_HOST_CALLBACKS = 0, // the callbacks thread or its registration
    US_SYS_HOST_THREAD = 1,    // thread creation
    US_SYS_HOST_CLOCK = 2,     // the clock request
    US_SYS_HOST_POWER_LOCK = 3,
    US_SYS_HOST_POWER_TICK = 4,
    US_SYS_HOST_MEM_ALLOC = 5,
    US_SYS_HOST_VOLATILE = 6,
    US_SYS_HOST_CONFIRM = 7,
    US_SYS_HOST_MODULE = 8,
    US_SYS_HOST_LANGUAGE = 9,
    US_SYS_HOST_TERM = 10,  // us_sys_term's giving back
    US_SYS_HOST_CALLS = 11, // the number of calls above
} us_sys_host_call_t;

// What the data-cache calls were asked to do since the last us_sys_host_reset.
typedef struct us_sys_host_dma_t {
    uint32_t writebacks;     // us_sys_dma_to_device calls that reached the platform
    uint32_t invalidates;    // us_sys_dma_from_device calls that reached the platform
    const void *last_ptr;    // the last range's first byte
    uint32_t last_bytes;     // the last range's length
    uint32_t last_writeback; // 1 when the last call was a writeback, 0 an invalidate
} us_sys_host_dma_t;

// Puts every switch and record back to its boot state (the clock follows requests, nothing fails, the
// confirm button is circle, the language English, the volatile partition unlocked) and the virtual clock to zero.
// Partition memory already allocated stays.
void us_sys_host_reset(void);

// Advances the virtual clock us_sys_time_us reads by `us` microseconds (the host's only time source).
void us_sys_host_advance_us(uint64_t us);

// Counts one notification as the PSP's callbacks thread would.
void us_sys_host_raise(us_sys_host_event_t event);

// Makes `call` return the firmware code `code` (negative) from now on; 0 makes it succeed again.
void us_sys_host_fail(us_sys_host_call_t call, int32_t code);

// Makes the clock read back (cpu_mhz, bus_mhz) whatever is requested, as an ARK-4 clock override does;
// (0, 0) makes it follow the requests again.
void us_sys_host_clock_override(uint32_t cpu_mhz, uint32_t bus_mhz);

// Sets the confirm-button setting the host reports (0 circle, 1 cross).
void us_sys_host_set_confirm(int32_t value);

// Sets the language setting the host reports (the firmware's number).
void us_sys_host_set_language(int32_t value);

// Sets the local time the host reports (us_sys_host_reset: 2026-01-02 03:04:05); a month of 0 makes the read fail.
void us_sys_host_set_date(const us_sys_date_t *date);

// The data-cache record.
us_sys_host_dma_t us_sys_host_dma(void);

// The priority thread `id` was last set to (us_sys_thread_priority; 0: never), and in *sets the calls that set one
// since us_sys_host_reset.
uint32_t us_sys_host_priority(int32_t id, uint32_t *sets);

// Power locks taken and not released.
uint32_t us_sys_host_power_locks(void);

// Power ticks given.
uint32_t us_sys_host_power_ticks(void);

// Whether the volatile partition is locked as the firmware sees it (a lock it granted and no unlock since).
bool us_sys_host_volatile_locked(void);

// How many firmware modules us_sys_module_load has loaded and us_sys_term not yet unloaded.
uint32_t us_sys_host_modules_loaded(void);

#endif // US_SYS_HOST_H
