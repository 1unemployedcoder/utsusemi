// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// sys on macOS (sys_port.h; ADR-0063): a virtual clock the driver advances, callbacks the tests raise,
// firmware calls the tests can make fail (sys_host.h), partition and volatile memory as static buffers,
// data-cache calls recorded instead of made (the Mac's caches are coherent), and real threads whose stacks
// are static buffers painted like the PSP kernel paints them, so the high-water mark is measured as there.

#include "sys/host/sys_host.h"

#include <limits.h>
#include <pthread.h>
#include <sched.h>

#include "sys/sys_port.h"

// Partition 2 as the host offers it, and the volatile partition (the PSP's is 4 MiB, mem1 result
// mem.volatile_size).
#define HOST_RAM_BYTES      (64u << 20u)
#define HOST_VOLATILE_BYTES (4u << 20u)
// Thread stacks: macOS wants a custom stack page-aligned, whole pages and at least PTHREAD_STACK_MIN.
#define HOST_PAGE         16384u
#define HOST_STACKS_BYTES (1u << 20u)
#define HOST_THREADS      8u
// The byte the stacks are painted with; the kernel's own paint on the PSP.
#define PAINT 0xFFu
// The firmware's number for English (PSPSDK psputility_sysparam.h), the language the host reports.
#define HOST_ENGLISH 1

// A thread the host started: index 0 is the process's main thread.
typedef struct host_thread_t {
    int32_t id; // its index
    us_sys_entry_t entry;
    void *arg;
    uint8_t *stack;
    uint32_t stack_bytes;
} host_thread_t;

static US_ALIGNED(64) uint8_t s_ram[HOST_RAM_BYTES];
static US_ALIGNED(64) uint8_t s_volatile[HOST_VOLATILE_BYTES];
static US_ALIGNED(16384) uint8_t s_stacks[HOST_STACKS_BYTES];

static struct {
    uint64_t now_us;
    us_sys_port_counts_t counts;
    int32_t fail[US_SYS_HOST_CALLS];
    uint32_t override_cpu;
    uint32_t override_bus;
    uint32_t asked_cpu;
    uint32_t asked_bus;
    int32_t confirm;
    int32_t language;
    us_sys_date_t date;
    us_sys_host_dma_t dma;
    uint32_t power_locks;
    uint32_t power_ticks;
    bool volatile_locked; // the firmware's view: the partition is the application's
    uint32_t ram_used;
    uint32_t modules; // bit m: module m loaded (us_sys_port_module_load), not yet unloaded
    uint32_t stacks_used;
    uint32_t threads; // started threads, plus the main thread's slot 0
    host_thread_t thread[HOST_THREADS];
    uint32_t priority[HOST_THREADS]; // the priority each thread was last set to (0: never), us_sys_host_priority
    uint32_t priority_sets;          // the calls that set one
} s;

// ---- the switches (sys_host.h) ---------------------------------------------------------------------

void us_sys_host_reset(void) {
    US_STORE_REL(&s.now_us, (uint64_t)0);
    s.counts = (us_sys_port_counts_t){0, 0, 0, 0};
    for (uint32_t i = 0; i < US_SYS_HOST_CALLS; i++) {
        s.fail[i] = 0;
    }
    s.override_cpu = 0;
    s.override_bus = 0;
    s.asked_cpu = 0;
    s.asked_bus = 0;
    s.confirm = 0;
    s.language = HOST_ENGLISH;
    s.date = (us_sys_date_t){.year = 2026, .month = 1, .day = 2, .hour = 3, .minute = 4, .second = 5};
    s.dma = (us_sys_host_dma_t){0, 0, NULL, 0, 0};
    for (uint32_t i = 0; i < HOST_THREADS; i++) {
        s.priority[i] = 0;
    }
    s.priority_sets = 0;
    s.power_locks = 0;
    s.power_ticks = 0;
    s.volatile_locked = false;
    s.modules = 0;
}

void us_sys_host_advance_us(uint64_t us) {
    US_STORE_REL(&s.now_us, US_LOAD_ACQ(&s.now_us) + us);
}

void us_sys_host_raise(us_sys_host_event_t event) {
    switch (event) {
    case US_SYS_HOST_EXIT:
        s.counts.exits++;
        break;
    case US_SYS_HOST_SUSPEND:
        s.counts.suspends++;
        break;
    case US_SYS_HOST_RESUME:
        s.counts.resumes++;
        break;
    case US_SYS_HOST_BATTERY_LOW:
        s.counts.lows++;
        break;
    }
}

void us_sys_host_fail(us_sys_host_call_t call, int32_t code) {
    if (call < US_SYS_HOST_CALLS) {
        s.fail[call] = code;
    }
}

void us_sys_host_clock_override(uint32_t cpu_mhz, uint32_t bus_mhz) {
    s.override_cpu = cpu_mhz;
    s.override_bus = bus_mhz;
}

void us_sys_host_set_confirm(int32_t value) {
    s.confirm = value;
}

void us_sys_host_set_date(const us_sys_date_t *date) {
    s.date = *date;
}

int32_t us_sys_port_local_time(us_sys_date_t *out) {
    *out = s.date;
    return s.date.month == 0u ? -1 : 0;
}

void us_sys_host_set_language(int32_t value) {
    s.language = value;
}

us_sys_host_dma_t us_sys_host_dma(void) {
    return s.dma;
}

uint32_t us_sys_host_power_locks(void) {
    return s.power_locks;
}

uint32_t us_sys_host_power_ticks(void) {
    return s.power_ticks;
}

bool us_sys_host_volatile_locked(void) {
    return s.volatile_locked;
}

// ---- the platform (sys_port.h) ---------------------------------------------------------------------

void us_sys_port_counts(us_sys_port_counts_t *out) {
    *out = s.counts;
}

// The callbacks thread's body on the host: the host has no HOME menu and no power events (the tests raise
// them, us_sys_host_raise), so it ends at once; its painted stack stays for its high-water mark.
static void host_cb_body(void *arg) {
    (void)arg;
}

int32_t us_sys_port_start_callbacks(const us_sys_thread_desc_t *cb, int32_t *id) {
    if (s.fail[US_SYS_HOST_CALLBACKS] < 0) {
        return s.fail[US_SYS_HOST_CALLBACKS];
    }
    return us_sys_port_thread_start(cb, host_cb_body, NULL, id);
}

// The running thread's index, which its trampoline sets before its entry runs: 0 on the main thread and on a thread
// the host did not start. A thread may ask for it at once, before pthread_create has returned to its starter, so it
// is not looked up from what the starter records (POSIX stores the new thread's id only on that return; ruling LR-85).
static _Thread_local int32_t s_self;

static void *host_trampoline(void *p) {
    const host_thread_t *t = p;
    s_self = t->id;
    t->entry(t->arg);
    return NULL;
}

int32_t us_sys_port_thread_start(const us_sys_thread_desc_t *desc, us_sys_entry_t entry, void *arg, int32_t *id) {
    if (s.fail[US_SYS_HOST_THREAD] < 0) {
        return s.fail[US_SYS_HOST_THREAD];
    }
    uint32_t bytes = (desc->stack_bytes + HOST_PAGE - 1u) / HOST_PAGE * HOST_PAGE;
    if (bytes < (uint32_t)PTHREAD_STACK_MIN) {
        bytes = (uint32_t)PTHREAD_STACK_MIN;
    }
    if (s.threads == 0u) {
        s.threads = 1; // the main thread's slot
    }
    if (s.threads >= HOST_THREADS || bytes > HOST_STACKS_BYTES - s.stacks_used) {
        return -1;
    }
    const uint32_t slot = s.threads;
    host_thread_t *t = &s.thread[slot];
    *t = (host_thread_t){
        .id = (int32_t)slot, .entry = entry, .arg = arg, .stack = s_stacks + s.stacks_used, .stack_bytes = bytes};
    for (uint32_t i = 0; i < bytes; i++) {
        t->stack[i] = PAINT;
    }
    pthread_attr_t attr;
    if (pthread_attr_init(&attr) != 0) {
        return -1;
    }
    // the slot and its stack are taken before the thread can run (it may read the count at once: ruling LR-85), and
    // given back if it does not start
    s.threads = slot + 1u;
    s.stacks_used += bytes;
    pthread_t th;
    int rc = pthread_attr_setstack(&attr, t->stack, bytes);
    if (rc == 0) {
        rc = pthread_create(&th, &attr, host_trampoline, t);
    }
    (void)pthread_attr_destroy(&attr);
    if (rc != 0) {
        s.threads = slot;
        s.stacks_used -= bytes;
        return -1;
    }
    *id = (int32_t)slot;
    return 0;
}

int32_t us_sys_port_thread_priority(int32_t id, uint32_t priority) {
    if (id < 0 || (uint32_t)id >= HOST_THREADS) {
        return -1;
    }
    s.priority[id] = priority;
    s.priority_sets++;
    return 0;
}

uint32_t us_sys_host_priority(int32_t id, uint32_t *sets) {
    *sets = s.priority_sets;
    return id >= 0 && (uint32_t)id < HOST_THREADS ? s.priority[id] : 0u;
}

int32_t us_sys_port_thread_self(void) {
    return s_self;
}

uint64_t us_sys_port_run_us(int32_t id) {
    (void)id;
    return 0u; // the host keeps no thread's run time
}

uint32_t us_sys_port_stack_free(int32_t id) {
    if (id <= 0 || (uint32_t)id >= s.threads) {
        return 0; // the process's main thread: its stack is the system's, not painted
    }
    const host_thread_t *t = &s.thread[id];
    uint32_t n = 0;
    // the stack grows down: what was never touched is the painted run at the low end
    while (n < t->stack_bytes && t->stack[n] == PAINT) {
        n++;
    }
    return n;
}

int32_t us_sys_port_sleep_us(uint32_t us) {
    (void)us; // the virtual clock moves only when the driver advances it
    return sched_yield();
}

uint64_t us_sys_port_time_us(void) {
    return US_LOAD_ACQ(&s.now_us);
}

void us_sys_port_exit(void) {
    // a host run ends by returning from main; reaching the PSP's exit here is the driver's bug
    US_TRAP();
}

int32_t us_sys_port_clock_set(uint32_t pll_mhz, uint32_t cpu_mhz, uint32_t bus_mhz) {
    (void)pll_mhz;
    if (s.fail[US_SYS_HOST_CLOCK] < 0) {
        return s.fail[US_SYS_HOST_CLOCK];
    }
    s.asked_cpu = cpu_mhz;
    s.asked_bus = bus_mhz;
    return 0;
}

void us_sys_port_clock_read(uint32_t *cpu_mhz, uint32_t *bus_mhz) {
    const bool over = s.override_cpu != 0u || s.override_bus != 0u;
    *cpu_mhz = over ? s.override_cpu : s.asked_cpu;
    *bus_mhz = over ? s.override_bus : s.asked_bus;
}

int32_t us_sys_port_power_lock(void) {
    if (s.fail[US_SYS_HOST_POWER_LOCK] < 0) {
        return s.fail[US_SYS_HOST_POWER_LOCK];
    }
    s.power_locks++;
    return 0;
}

int32_t us_sys_port_power_unlock(void) {
    if (s.power_locks == 0u) {
        return -1; // the firmware refuses an unlock without a lock too
    }
    s.power_locks--;
    return 0;
}

int32_t us_sys_port_power_tick(void) {
    if (s.fail[US_SYS_HOST_POWER_TICK] < 0) {
        return s.fail[US_SYS_HOST_POWER_TICK];
    }
    s.power_ticks++;
    return 0;
}

uint32_t us_sys_port_mem_max_free(void) {
    return HOST_RAM_BYTES - s.ram_used;
}

int32_t us_sys_port_mem_alloc(uint32_t bytes, void **out) {
    if (s.fail[US_SYS_HOST_MEM_ALLOC] < 0) {
        return s.fail[US_SYS_HOST_MEM_ALLOC];
    }
    if (bytes > HOST_RAM_BYTES - s.ram_used) {
        return -1;
    }
    *out = s_ram + s.ram_used;
    s.ram_used += bytes; // a multiple of the DMA granule (sys.c rounds), so the next block stays aligned
    return 0;
}

int32_t us_sys_port_volatile_lock(void **ptr, uint32_t *bytes) {
    *bytes = 0;
    if (s.fail[US_SYS_HOST_VOLATILE] < 0) {
        return s.fail[US_SYS_HOST_VOLATILE];
    }
    if (s.volatile_locked) {
        return -1; // the firmware refuses a second lock too
    }
    s.volatile_locked = true;
    *ptr = s_volatile;
    *bytes = HOST_VOLATILE_BYTES;
    return 0;
}

int32_t us_sys_port_volatile_unlock(void) {
    if (!s.volatile_locked) {
        return -1; // and an unlock without a lock
    }
    s.volatile_locked = false;
    return 0;
}

static void dma_record(const void *p, uint32_t bytes, uint32_t writeback) {
    if (writeback != 0u) {
        s.dma.writebacks++;
    } else {
        s.dma.invalidates++;
    }
    s.dma.last_ptr = p;
    s.dma.last_bytes = bytes;
    s.dma.last_writeback = writeback;
}

void us_sys_port_dcache_writeback(const void *p, uint32_t bytes) {
    dma_record(p, bytes, 1u);
}

void us_sys_port_dcache_invalidate(const void *p, uint32_t bytes) {
    dma_record(p, bytes, 0u);
}

int32_t us_sys_port_confirm_button(int32_t *value) {
    *value = s.confirm;
    return s.fail[US_SYS_HOST_CONFIRM];
}

int32_t us_sys_port_language(int32_t *value) {
    *value = s.fail[US_SYS_HOST_LANGUAGE] < 0 ? HOST_ENGLISH : s.language;
    return s.fail[US_SYS_HOST_LANGUAGE];
}

int32_t us_sys_port_module_load(us_sys_module_t module) {
    // no firmware modules on the Mac: a load succeeds unless a test makes it fail, and is counted
    const int32_t rc = s.fail[US_SYS_HOST_MODULE];
    s.modules |= rc >= 0 ? 1u << (uint32_t)module : 0u;
    return rc;
}

uint32_t us_sys_host_modules_loaded(void) {
    uint32_t n = 0;
    for (uint32_t m = s.modules; m != 0u; m &= m - 1u) {
        n++;
    }
    return n;
}

int32_t us_sys_port_term(void) {
    s.ram_used = 0;
    s.modules = 0;
    return s.fail[US_SYS_HOST_TERM];
}

int32_t us_sys_port_unload_self(void) {
    // a host run ends by returning from main; reaching the PSP's unload here is the driver's bug
    US_TRAP();
}
