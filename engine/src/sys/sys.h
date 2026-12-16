// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The single owner of kernel objects (ADR-0040, ADR-0052, ADR-0006): threads and time, the HOME and power
// callbacks, the clock, the power lock and tick, volatile memory, partition memory at boot, data-cache
// maintenance for us_dma_buf_t (INV-GPU-4), system parameters and module loads. Two implementations behind
// this header: sys/psp/ (the firmware) and sys/host/ (macOS: a virtual clock and switches the host tests
// set, sys/host/sys_host.h); the logic both share is sys.c. Callbacks only count what happened; the main
// thread acts on it at a frame boundary (us_sys_poll_events, system.md section 3).

#ifndef US_SYS_H
#define US_SYS_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/us_dma.h"

// ---- boot and exit ---------------------------------------------------------------------------------

// What a thread is created with: its name, priority and stack, those of spec/modules.toml [meta.threads]
// (gen/us_budget.h US_BUDGET_THREAD_<name>_*).
typedef struct us_sys_thread_desc_t {
    const char *name;     // the thread's name ("us_loader")
    uint32_t priority;    // lower is higher on the PSP
    uint32_t stack_bytes; // the stack the kernel gives it
} us_sys_thread_desc_t;

// Starts sys: creates and starts the callbacks thread us_cb (its name, priority and stack from
// [meta.threads]), which registers the exit and power callbacks and sleeps in them. Errors: US_E_THREAD
// when the kernel refuses the thread or a callback (the raw code is kept for the boot log,
// us_sys_last_firmware_code). Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_sys_init(void);

// Returns to the system menu (the HOME exit and the end of the fatal path). Never returns. On the host,
// where a run ends by returning from main, reaching it traps.
US_THREADS(any)
US_NORETURN void us_sys_exit(void);

// The raw result of the last firmware call sys judged a failure (0 when none): logged next to our code,
// never shown alone (system.md section 6). Any thread; the value is the latest of any thread's failures.
US_THREADS(any)
int32_t us_sys_last_firmware_code(void);

// ---- threads and time ------------------------------------------------------------------------------

// A thread's body; returning ends the thread.
typedef void (*us_sys_entry_t)(void *arg);

// A started thread (the main thread's own handle is us_sys_thread_self on it).
typedef struct us_sys_thread_t {
    int32_t id; // the kernel's thread id (the host's index)
} us_sys_thread_t;

// Creates and starts a thread of `desc` running entry(arg); `*out` is its handle. Only the application
// starts threads (C-THR-1). Errors: US_E_THREAD when the kernel refuses (raw code kept). Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_sys_thread_start(const us_sys_thread_desc_t *desc, us_sys_entry_t entry, void *arg,
                                           us_sys_thread_t *out);

// The calling thread's handle. Any thread.
US_THREADS(any)
us_sys_thread_t us_sys_thread_self(void);

// Sets `thread`'s priority (lower is higher on the PSP): the loader's, below main while it reads a PRELOAD with time
// left and at its own while it reads anything else (loader.h; ruling LR-269). A refusal changes nothing and keeps the
// raw code (us_sys_last_firmware_code). Any thread.
US_THREADS(any)
void us_sys_thread_priority(us_sys_thread_t thread, uint32_t priority);

// The callbacks thread us_cb's handle, for its stack's high-water mark (diag's crash record; INV-MEM-5): id
// -1 until us_sys_init has started it. Any thread (it is set once, at boot, before the other threads start).
US_THREADS(any)
us_sys_thread_t us_sys_callbacks_thread(void);

// The bytes of `thread`'s stack it has never touched, its high-water mark (INV-MEM-5; diag logs it and
// T-HW-PERF wants a quarter left); 0 when the kernel cannot tell. Any thread.
US_THREADS(any)
uint32_t us_sys_thread_stack_free(us_sys_thread_t thread);

// The microseconds `thread` has run since it started, by the kernel's count (its run clocks): the CPU it took, waits
// and the time other threads ran left out; 0 when the kernel cannot tell (the host). Any thread.
US_THREADS(any)
uint64_t us_sys_thread_run_us(us_sys_thread_t thread);

// Blocks the calling thread for at least `us` microseconds (the host only yields). Any thread but us_cb.
US_THREADS(any)
void us_sys_sleep_us(uint32_t us);

// Microseconds since boot, monotonic (the host's virtual clock, sys_host.h). Any thread.
US_THREADS(any)
uint64_t us_sys_time_us(void);

// ---- callbacks: HOME, suspend, resume, battery -----------------------------------------------------

// What the callbacks saw since the previous poll; each flag one or more notifications.
typedef struct us_sys_events_t {
    bool exit;        // the player chose to quit in the HOME menu
    bool suspend;     // the system is suspending (sleep or the power switch)
    bool resume;      // the system has resumed
    bool battery_low; // the battery became low
} us_sys_events_t;

// Takes the events since the last poll (system.md sections 3 and 5): the main thread acts on them at the
// next frame boundary. Main.
US_THREADS(main)
us_sys_events_t us_sys_poll_events(void);

// ---- clock and power -------------------------------------------------------------------------------

// The clock sys asks for and what the firmware reports afterwards (ADR-0006, INV-SYS-9).
typedef struct us_sys_clock_t {
    bool as_requested; // the read back equals the request
    int32_t set_code;  // the firmware's result of the request (negative: its error code)
    uint32_t cpu_mhz;  // the CPU clock read back
    uint32_t bus_mhz;  // the bus clock read back
} us_sys_clock_t;

// Asks for the clock of spec/modules.toml runtime.sys.params (pll, CPU, bus) and reads it back: at boot and
// after every resume. A clock not as requested (an ARK-4 override) is not an error: the application shows
// its one-time notice and logs the values, and play goes on (system.md section 5). Main.
US_THREADS(main)
us_sys_clock_t us_sys_clock_assert(void);

// Takes the power lock: a suspend waits until us_sys_power_unlock, so a card read is never cut in half
// (resources.md section 3; io holds it around every read). True when held (only then unlock); false keeps
// the raw code. Loader, and main at boot (the packs are opened and validated there).
US_THREADS(main, loader)
bool us_sys_power_lock(void);

// Releases the power lock us_sys_power_lock took. Loader, and main at boot.
US_THREADS(main, loader)
void us_sys_power_unlock(void);

// Tells the firmware the display is in use, so it neither dims nor sleeps while the game plays by itself
// (INV-SYS-7; the application calls it every runtime.sys.params.power_tick_period_s). False keeps the raw
// code. Main.
US_THREADS(main)
bool us_sys_power_tick(void);

// ---- memory ----------------------------------------------------------------------------------------

// The largest partition-2 block boot can still allocate, in bytes (the cache pool takes it). Boot, main.
US_THREADS(main)
uint32_t us_sys_mem_max_free(void);

// Allocates a partition-2 block of `bytes` for an arena or the pool, aligned to US_DMA_ALIGN, into
// `*out`. Errors: US_E_MEM_SEALED after us_mem_seal (INV-MEM-1), US_E_MEM_BUDGET when the kernel has no
// such block (raw code kept). Blocks are never freed. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_sys_mem_alloc(uint32_t bytes, void **out);

// Locks the volatile partition (resources.md section 4: the runtime holds none; Check 3 item 6's program does): `*out`
// covers it, or is empty when the lock failed (false; raw code kept) or while it is released for a reason below
// (false; no firmware call: the firmware has it then). Main.
US_THREADS(main)
bool us_sys_volatile_lock(us_dma_buf_t *out);

// Unlocks the volatile partition. Main.
US_THREADS(main)
void us_sys_volatile_unlock(void);

// Whether the volatile partition is locked now (a lock granted and no unlock since). Main.
US_THREADS(main)
bool us_sys_volatile_held(void);

// Why the firmware needs the volatile partition for a while (Check 3's PSP runs: the PSP-3000 powers off instead of
// sleeping while an application holds it, and the save list does not open).
typedef enum us_sys_volatile_why_t {
    US_SYS_VOLATILE_SUSPEND = 1, // a suspend: from its quieting to the end of the resume (system.md section 3)
    US_SYS_VOLATILE_UTILITY = 2, // a savedata utility runs, with or without its dialog (system.md section 2)
} us_sys_volatile_why_t;

// Hands the volatile partition to the firmware for `why`: unlocks it if it is held, and refuses every lock until the
// reason ends (us_sys_volatile_retake). Its contents are lost from here on: whatever kept data there drops it before
// this call (system.md section 3, suspend step 4). A reason already open stays open. Main.
US_THREADS(main)
void us_sys_volatile_release(us_sys_volatile_why_t why);

// Ends reason `why`; once no reason is left, locks the partition again if a release unlocked it (the same partition,
// its contents lost: whatever used it refills on demand). False when that lock was due and the firmware refused it
// (raw code kept): the partition then stays unheld. Main.
US_THREADS(main)
bool us_sys_volatile_retake(us_sys_volatile_why_t why);

// ---- data cache (C-MEM-2, INV-GPU-4) ---------------------------------------------------------------

// Before a device reads what the CPU wrote: writes back the cached lines of `bytes` at `offset` in `buf`.
// `offset` and `bytes` are multiples of US_DMA_ALIGN inside the buffer (asserted). Any thread.
US_THREADS(any)
void us_sys_dma_to_device(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes);

// Before the CPU reads what a device wrote (a card read, codec PCM, a decoded frame): drops the cached
// lines of the range, so the CPU reads memory. The CPU must not have written the range since its last
// us_sys_dma_to_device (a dirty line could be written back over the device's data). Range as above.
// Any thread.
US_THREADS(any)
void us_sys_dma_from_device(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes);

// ---- system parameters and modules -----------------------------------------------------------------

// The button the system confirms with (the savedata dialogs follow it, so the game does too; ADR-0055).
typedef enum us_sys_confirm_t {
    US_SYS_CONFIRM_CIRCLE = 0,
    US_SYS_CONFIRM_CROSS = 1,
} us_sys_confirm_t;

// The system setting's confirm button; US_SYS_CONFIRM_CROSS when the firmware cannot tell (raw code
// kept). Main.
US_THREADS(main)
us_sys_confirm_t us_sys_confirm_button(void);

// The system language setting as the firmware numbers it: the utility dialogs (dlg) draw their own text in
// it and take the number as it is. English when the firmware cannot tell (raw code kept). Main.
US_THREADS(main)
int32_t us_sys_language(void);

// A local time: the system's clock in the time zone the PSP is set to.
typedef struct us_sys_date_t {
    uint16_t year;
    uint8_t month;  // 1 ... 12
    uint8_t day;    // 1 ... 31
    uint8_t hour;   // 0 ... 23
    uint8_t minute; // 0 ... 59
    uint8_t second; // 0 ... 59
} us_sys_date_t;

// The local time now into *out (a manual save's time, the save screen shows it); false, *out all zero, when the
// firmware cannot tell or tells a time out of the fields' ranges (raw code kept). Main.
US_THREADS(main)
bool us_sys_local_time(us_sys_date_t *out);

// A firmware module the runtime loads before using its API.
typedef enum us_sys_module_t {
    US_SYS_MODULE_AVCODEC = 0,  // sceAudiocodec and the Media Engine codecs
    US_SYS_MODULE_SASCORE = 1,  // the SAS core
    US_SYS_MODULE_MPEGBASE = 2, // sceMpeg
} us_sys_module_t;

// Loads `module`; one already loaded counts as loaded. Errors: US_E_MODULE_LOAD (raw code kept). Boot and
// resume, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_sys_module_load(us_sys_module_t module);

// ---- a program that unloads itself ------------------------------------------------------------------

// Gives back what sys started and gave, for a program that unloads itself instead of exiting (the Check 3 program's
// link run, which PSPLink's `ld` started; the runtime leaves by us_sys_exit, which ends everything, and never calls
// it): every other thread of the program's module ended and deleted, the callbacks thread and its callbacks with
// them (the power callback's slot given back first), the modules us_sys_module_load loaded unloaded (one that was
// already loaded stays), every block us_sys_mem_alloc gave freed, the volatile partition unlocked when held. The caller
// first stops what its threads do (each parked in a wait or returned: an ended thread holds no firmware resource) and
// gives back the firmware resources the modules above it hold (us_snd_term; the GE's lists drained); nothing may use a
// freed block after. The host frees its RAM and unloads its modules; its threads are the tests'. Errors: US_E_THREAD
// when a thread, a module or a block could not be given back (the first raw code kept); the rest is given back
// regardless. Main, last.
US_THREADS(main)
US_MUST_CHECK us_err_t us_sys_term(void);

// Unloads the program's own module, the calling thread with it, after us_sys_term: the program that loaded it
// (PSPLink's shell) carries on and nothing is reset, as psplinkusb's loader ends itself (bootstrap/main.c,
// sceKernelSelfStopUnloadModule; BSD-3-Clause). Falls back to us_sys_exit when the kernel refuses. Never returns;
// on the host, where a run ends by returning from main, reaching it traps. Main.
US_THREADS(main)
US_NORETURN void us_sys_unload_self(void);

#endif // US_SYS_H
