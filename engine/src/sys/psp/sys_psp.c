// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK headers (BSD) and the callbacks thread of its sample samples/controller/basic/main.c
// (SetupCallbacks: a thread that creates the exit callback, registers it and sleeps with callbacks); written
// from them, no code copied.
// sys on the firmware (sys_port.h): the callbacks thread us_cb, threads, time, clock, power, partition and
// volatile memory, data-cache maintenance, the system parameter and module loads.

#include <pspkerneltypes.h>
#include <psploadexec.h>
#include <pspmodulemgr.h>
#include <psppower.h>
#include <psprtc.h>
#include <pspsuspend.h>
#include <pspsysmem.h>
#include <pspthreadman.h>
#include <psputility.h>
#include <psputility_modules.h>
#include <psputility_sysparam.h>
#include <psputils.h>

#include "sys/sys_port.h"

// The result sceUtilityLoadModule gives for a module already loaded, which counts as loaded (spec/errors.toml
// US_E_MODULE_LOAD's hint, observed by the Stage 0 bench).
#define ALREADY_LOADED 0x80111102u
// How long boot waits for that report, in steps of a millisecond: the thread outranks main and registers
// before sceKernelStartThread returns, so the wait is a guard, not a schedule.
#define REGISTER_WAIT_STEPS 100
// The blocks us_sys_port_mem_alloc gave, which us_sys_port_term frees: the runtime takes a handful at boot (app.c),
// the Check 3 program about a dozen; one past them is refused rather than left unfreeable.
#define BLOCKS_MAX 32u
// The thread ids us_sys_port_term looks through: every thread of the system (about twenty) and the program's.
#define THREADS_MAX 128

// The us_cb thread's body (spec/modules.toml [meta.threads] us_cb `entry`): registers the exit and power
// callbacks and sleeps in callback-servicing sleep for the program's life. Created by us_sys_init.
int us_sys_cb_thread(SceSize args, void *argp);

// What a started thread runs: copied onto the new thread's stack by sceKernelStartThread.
typedef struct start_t {
    us_sys_entry_t entry;
    void *arg;
} start_t;

static struct {
    uint32_t cb_exits;            // owner: cb
    uint32_t cb_suspends;         // owner: cb
    uint32_t cb_resumes;          // owner: cb
    uint32_t cb_lows;             // owner: cb
    uint32_t cb_flags;            // owner: cb
    int32_t cb_register;          // owner: cb
    int32_t cb_slot;              // owner: cb; the power callback's slot (published by cb_ready), when cb_slotted
    uint32_t cb_slotted;          // owner: cb
    uint32_t cb_ready;            // owner: cb
    SceUID block_ids[BLOCKS_MAX]; // owner: main; the partition blocks given, freed by us_sys_port_term
    uint32_t block_count;         // owner: main
    uint32_t slot_returned;       // owner: main; us_sys_port_term gave the power callback's slot back
    uint32_t loaded;              // owner: main; bit m: us_sys_port_module_load loaded module m itself
} s;

// The utility's numbers of the modules us_sys_module_t names.
static const int k_module_ids[] = {
    [US_SYS_MODULE_AVCODEC] = PSP_MODULE_AV_AVCODEC,
    [US_SYS_MODULE_SASCORE] = PSP_MODULE_AV_SASCORE,
    [US_SYS_MODULE_MPEGBASE] = PSP_MODULE_AV_MPEGBASE,
};
#define MODULES ((int)(sizeof k_module_ids / sizeof k_module_ids[0]))

// Keeps the first failing result of a series into *first.
static void keep(int32_t *first, int32_t rc) {
    if (rc < 0 && *first == 0) {
        *first = rc;
    }
}

// The exit callback: the player quit in the HOME menu. It only counts; main exits at a frame boundary
// (system.md section 3).
US_THREADS(cb)
static int exit_callback(int arg1, int arg2, void *common) {
    (void)arg1;
    (void)arg2;
    (void)common;
    US_STORE_REL(&s.cb_exits, s.cb_exits + 1u);
    return 0;
}

// The power callback: counts a suspend, a completed resume and the rise of the low-battery flag.
US_THREADS(cb)
static int power_callback(int unknown, int flags, void *common) {
    (void)unknown;
    (void)common;
    const uint32_t f = (uint32_t)flags;
    if ((f & PSP_POWER_CB_SUSPENDING) != 0u) {
        US_STORE_REL(&s.cb_suspends, s.cb_suspends + 1u);
    }
    if ((f & PSP_POWER_CB_RESUME_COMPLETE) != 0u) {
        US_STORE_REL(&s.cb_resumes, s.cb_resumes + 1u);
    }
    if ((f & PSP_POWER_CB_BATTERY_LOW) != 0u && (s.cb_flags & PSP_POWER_CB_BATTERY_LOW) == 0u) {
        US_STORE_REL(&s.cb_lows, s.cb_lows + 1u);
    }
    s.cb_flags = f;
    return 0;
}

int us_sys_cb_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int rc = sceKernelCreateCallback("us_exit", exit_callback, NULL);
    if (rc >= 0) {
        rc = sceKernelRegisterExitCallback(rc);
    }
    if (rc >= 0) {
        rc = sceKernelCreateCallback("us_power", power_callback, NULL);
    }
    if (rc >= 0) {
        rc = scePowerRegisterCallback(-1, rc); // -1: the first free slot; the slot taken is the result
    }
    if (rc >= 0) {
        s.cb_slot = rc; // us_sys_port_term gives it back
        s.cb_slotted = 1u;
    }
    s.cb_register = rc < 0 ? (int32_t)rc : 0;
    US_STORE_REL(&s.cb_ready, 1u); // publishes cb_register to the main thread waiting in us_sys_init
    // callbacks run only while their thread sleeps in a callback-servicing wait
    return sceKernelSleepThreadCB();
}

void us_sys_port_counts(us_sys_port_counts_t *out) {
    *out = (us_sys_port_counts_t){
        .exits = US_LOAD_ACQ(&s.cb_exits),
        .suspends = US_LOAD_ACQ(&s.cb_suspends),
        .resumes = US_LOAD_ACQ(&s.cb_resumes),
        .lows = US_LOAD_ACQ(&s.cb_lows),
    };
}

int32_t us_sys_port_start_callbacks(const us_sys_thread_desc_t *cb, int32_t *thread_id) {
    const SceUID id = sceKernelCreateThread(cb->name, us_sys_cb_thread, (int)cb->priority, (int)cb->stack_bytes,
                                            PSP_THREAD_ATTR_USER, NULL);
    if (id < 0) {
        return id;
    }
    *thread_id = id;
    const int rc = sceKernelStartThread(id, 0, NULL);
    if (rc < 0) {
        return rc;
    }
    for (int i = 0; i < REGISTER_WAIT_STEPS && US_LOAD_ACQ(&s.cb_ready) == 0u; i++) {
        if (sceKernelDelayThread(1000) < 0) {
            break;
        }
    }
    return US_LOAD_ACQ(&s.cb_ready) != 0u ? s.cb_register : -1;
}

static int trampoline(SceSize args, void *argp) {
    (void)args;
    const start_t *start = argp;
    start->entry(start->arg);
    return 0;
}

int32_t us_sys_port_thread_start(const us_sys_thread_desc_t *desc, us_sys_entry_t entry, void *arg, int32_t *id) {
    start_t start = {.entry = entry, .arg = arg};
    const SceUID th = sceKernelCreateThread(desc->name, trampoline, (int)desc->priority, (int)desc->stack_bytes,
                                            PSP_THREAD_ATTR_USER, NULL);
    if (th < 0) {
        return th;
    }
    *id = th;
    return sceKernelStartThread(th, sizeof start, &start); // the kernel copies `start` to the new stack
}

int32_t us_sys_port_thread_self(void) {
    return sceKernelGetThreadId();
}

uint32_t us_sys_port_stack_free(int32_t id) {
    const int free_bytes = sceKernelGetThreadStackFreeSize(id);
    return free_bytes > 0 ? (uint32_t)free_bytes : 0u;
}

int32_t us_sys_port_thread_priority(int32_t id, uint32_t priority) {
    return sceKernelChangeThreadPriority(id, (int)priority);
}

uint64_t us_sys_port_run_us(int32_t id) {
    SceKernelThreadRunStatus st = {.size = sizeof st};
    if (sceKernelReferThreadRunStatus(id, &st) < 0) {
        return 0u;
    }
    return (uint64_t)st.runClocks.hi << 32u | st.runClocks.low; // the system clock counts microseconds
}

int32_t us_sys_port_sleep_us(uint32_t us) {
    return sceKernelDelayThread(us);
}

uint64_t us_sys_port_time_us(void) {
    return (uint64_t)sceKernelGetSystemTimeWide();
}

void us_sys_port_exit(void) {
    sceKernelExitGame();
    US_TRAP(); // sceKernelExitGame does not return; its prototype does not say so
}

int32_t us_sys_port_clock_set(uint32_t pll_mhz, uint32_t cpu_mhz, uint32_t bus_mhz) {
    return scePowerSetClockFrequency((int)pll_mhz, (int)cpu_mhz, (int)bus_mhz);
}

void us_sys_port_clock_read(uint32_t *cpu_mhz, uint32_t *bus_mhz) {
    const int cpu = scePowerGetCpuClockFrequencyInt();
    const int bus = scePowerGetBusClockFrequencyInt();
    *cpu_mhz = cpu > 0 ? (uint32_t)cpu : 0u;
    *bus_mhz = bus > 0 ? (uint32_t)bus : 0u;
}

int32_t us_sys_port_power_lock(void) {
    return scePowerLock(0);
}

int32_t us_sys_port_power_unlock(void) {
    return scePowerUnlock(0);
}

int32_t us_sys_port_power_tick(void) {
    return scePowerTick(PSP_POWER_TICK_DISPLAY);
}

uint32_t us_sys_port_mem_max_free(void) {
    return sceKernelMaxFreeMemSize();
}

int32_t us_sys_port_mem_alloc(uint32_t bytes, void **out) {
    if (s.block_count == BLOCKS_MAX) {
        return -1; // a block us_sys_port_term could not free
    }
    // partition 2 is the user partition; the low end, as the arenas and the pool are allocated in turn
    const SceUID id = sceKernelAllocPartitionMemory(2, "us_arena", PSP_SMEM_Low, bytes, NULL);
    if (id < 0) {
        return id;
    }
    s.block_ids[s.block_count++] = id;
    *out = sceKernelGetBlockHeadAddr(id);
    return *out != NULL ? 0 : -1;
}

int32_t us_sys_port_volatile_lock(void **ptr, uint32_t *bytes) {
    int size = 0;
    const int rc = sceKernelVolatileMemTryLock(0, ptr, &size);
    *bytes = rc >= 0 && size > 0 ? (uint32_t)size : 0u;
    return rc;
}

int32_t us_sys_port_volatile_unlock(void) {
    return sceKernelVolatileMemUnlock(0);
}

void us_sys_port_dcache_writeback(const void *p, uint32_t bytes) {
    sceKernelDcacheWritebackRange(p, bytes);
}

void us_sys_port_dcache_invalidate(const void *p, uint32_t bytes) {
    sceKernelDcacheInvalidateRange(p, bytes);
}

int32_t us_sys_port_confirm_button(int32_t *value) {
    int v = 0;
    const int rc = sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP, &v);
    *value = v == PSP_UTILITY_ACCEPT_CIRCLE ? 0 : 1;
    return rc;
}

int32_t us_sys_port_language(int32_t *value) {
    int v = PSP_SYSTEMPARAM_LANGUAGE_ENGLISH;
    const int rc = sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_LANGUAGE, &v);
    *value = rc >= 0 ? v : PSP_SYSTEMPARAM_LANGUAGE_ENGLISH;
    return rc;
}

int32_t us_sys_port_local_time(us_sys_date_t *out) {
    ScePspDateTime t = {0};
    const int rc = sceRtcGetCurrentClockLocalTime(&t);
    *out = (us_sys_date_t){.year = (uint16_t)t.year,
                           .month = (uint8_t)t.month,
                           .day = (uint8_t)t.day,
                           .hour = (uint8_t)t.hour,
                           .minute = (uint8_t)t.minute,
                           .second = (uint8_t)t.second};
    return rc;
}

int32_t us_sys_port_module_load(us_sys_module_t module) {
    const int rc = sceUtilityLoadModule(k_module_ids[module]);
    if (rc >= 0) {
        s.loaded |= 1u << (uint32_t)module; // ours to unload (one already loaded is another program's)
    }
    return (uint32_t)rc == ALREADY_LOADED ? 0 : rc;
}

// Ends every thread of the program's module but the caller's, as PSPLink's `kill` ends a module's threads
// (psplinkusb psplink/shell.c kill_cmd with psplinkReferThreadsByModule, util.c: a thread is the module's when its
// entry lies in the module): terminated (one that returned is dormant already) and deleted, its callbacks with it. The
// first failing result.
static int32_t end_threads(void) {
    const int mine = sceKernelGetModuleIdByAddress((const void *)(uintptr_t)&end_threads);
    if (mine < 0) {
        return mine; // without the module's id no thread is known to be ours
    }
    SceUID ids[THREADS_MAX];
    int n = 0;
    const int rc = sceKernelGetThreadmanIdList(SCE_KERNEL_TMID_Thread, ids, THREADS_MAX, &n);
    if (rc < 0) {
        return rc;
    }
    const SceUID self = sceKernelGetThreadId();
    int32_t first = 0;
    for (int i = 0; i < n && i < THREADS_MAX; i++) {
        SceKernelThreadInfo info = {.size = sizeof info};
        if (ids[i] == self || sceKernelReferThreadStatus(ids[i], &info) < 0) {
            continue; // the caller, or a thread the program may not look at (the kernel's)
        }
        if (sceKernelGetModuleIdByAddress((const void *)(uintptr_t)info.entry) != mine) {
            continue;
        }
        if (((uint32_t)info.status & (uint32_t)PSP_THREAD_STOPPED) == 0u) { // one that returned is dormant already
            keep(&first, sceKernelTerminateThread(ids[i]));
        }
        keep(&first, sceKernelDeleteThread(ids[i]));
    }
    return first;
}

int32_t us_sys_port_term(void) {
    int32_t first = 0;
    if (US_LOAD_ACQ(&s.cb_ready) != 0u && s.cb_slotted != 0u && s.slot_returned == 0u) {
        keep(&first, scePowerUnregisterCallback(s.cb_slot)); // before its callback goes with its thread
        s.slot_returned = 1u;
    }
    keep(&first, end_threads());
    for (int m = MODULES - 1; m >= 0; m--) { // the reverse of the loads: avcodec under sascore
        if ((s.loaded & (1u << (uint32_t)m)) != 0u) {
            keep(&first, sceUtilityUnloadModule(k_module_ids[m]));
        }
    }
    s.loaded = 0u;
    for (uint32_t i = 0; i < s.block_count; i++) {
        keep(&first, sceKernelFreePartitionMemory(s.block_ids[i]));
    }
    s.block_count = 0u;
    return first;
}

int32_t us_sys_port_unload_self(void) {
    // the first argument as PSPSDK's crt0_prx and psplinkusb's bootstrap/main.c pass it; it returns only when the
    // kernel refuses, with its code
    return sceKernelSelfStopUnloadModule(1, 0, NULL);
}
