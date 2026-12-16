// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The loader thread (ADR-0022, ADR-0028; resources.md section 3): the one place the package is read after
// boot. Requests come through one SPSC ring per producer (main, audio) and wait in a queue ordered by class
// in strict priority (stream refills, then what is needed now, then preloads) and earliest deadline first
// within a class; each is read in chunks of at most one cache block (io.h US_IO_CHUNK_BYTES), and the queue's
// head is picked again between two chunks, so a stream refill waits for one chunk read at most (INV-TIME-2).
// A read lands straight in its destination (a device buffer, or a chain of cache blocks), and every request
// ends in one completion record on the ring its requester named. The loader also closes every file before a
// suspend and, on its own thread, reopens them and checks the package after a resume or the player's retry
// (INV-TIME-1, INV-SYS-3; system.md sections 3, 4).

#ifndef US_LOADER_H
#define US_LOADER_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "pack/pack.h"

// A request's class, in strict priority (resources.md section 3); within a class the earliest deadline goes
// first, then the earliest request.
typedef enum us_loader_class_t {
    US_LOADER_STREAM = 0,  // a stream refill: its deadline is when the ring runs dry (us_sys_time_us)
    US_LOADER_NOW = 1,     // needed now: a residency stall
    US_LOADER_PRELOAD = 2, // a PRELOAD: its deadline from the op, on the session clock
    US_LOADER_CLASSES = 3, // the number of classes above
} us_loader_class_t;

// Where a request's end is told: exactly one of the two is set.
typedef struct us_loader_reply_t {
    // A completion ring the requester owns (records us_loader_done_t, consumed on the requester's thread), with
    // room for every request it has not seen end: which of many requests ended, and whether whole (the cache).
    us_mem_ring_t *ring;
    // A word only the loader writes (`// owner: loader` where it lives) and the requester reads with
    // US_LOAD_ACQ: one more for each request naming it that ends, a cancelled one included. Requests naming
    // one word are read and counted strictly in the order they were posted, whatever their deadlines, so the
    // word says how many of them, from the first, have landed (a stream's refills, audio.md section 5).
    uint32_t *landed;
} us_loader_reply_t;

// One read. Its destination and `chain` belong to the loader from us_loader_submit until its reply says the
// request ended: the requester neither reads nor writes them meanwhile (C-MEM-2).
typedef struct us_loader_req_t {
    us_pack_asset_t asset; // what to read (us_pack_locate's)
    uint32_t offset;       // the first byte, within the asset
    uint32_t bytes;        // bytes to read; offset + bytes inside the asset
    us_dma_buf_t dst;      // where the first `head` bytes land, at dst_offset, in whole granules: `head`
                           // rounded up to US_DMA_ALIGN must fit dst after dst_offset
    uint32_t dst_offset;   // a multiple of US_DMA_ALIGN
    uint32_t head;         // the bytes that land in dst: all of them unless `pool` is set
    // The rest (bytes - head) lands in blocks of `pool`, one block's bytes each, from block `first_block`
    // on, the block after b being chain[b] (the cache's pictures: a header, then one tile per block). NULL
    // for a request that lands in dst alone.
    const us_mem_pool_t *pool;
    const uint16_t *chain;
    uint32_t first_block;
    uint64_t deadline_us;    // in the clock of its class (us_loader_class_t)
    us_loader_class_t cls;   // its priority class
    uint32_t tag;            // the requester's name for it: its completion carries it, cancel and promote name it
    us_loader_reply_t reply; // where its end is told
} us_loader_req_t;

// A request's end, posted on its reply ring: every request ends in exactly one.
typedef struct us_loader_done_t {
    uint32_t tag;       // the request's tag
    uint32_t cancelled; // 1 when a cancel ended it before all its bytes were read (what was read stays)
} us_loader_done_t;

// What the loader is doing.
typedef enum us_loader_phase_t {
    US_LOADER_RUNNING = 0,   // reading
    US_LOADER_SUSPENDED = 1, // every file closed for a suspend (us_loader_suspend)
    US_LOADER_STOPPED = 2,   // stopped by an error (us_loader_state's err) until us_loader_resume
} us_loader_phase_t;

// The loader's phase, the error that stopped it (US_OK otherwise), and whether it has acted on the last
// us_loader_suspend or us_loader_resume (`settled`).
typedef struct us_loader_state_t {
    us_loader_phase_t phase;
    us_err_t err;
    bool settled;
} us_loader_state_t;

// Starts the loader at boot: takes its rings and queue from `arena` (loader's, spec/modules.toml
// runtime.loader.ram_bytes); the loader runs, its queue empty. Errors: us_mem_arena_take's. Boot, main, once,
// after us_pack_init and before the loader thread starts.
US_THREADS(main)
US_MUST_CHECK us_err_t us_loader_init(us_mem_arena_t *arena);

// Posts `req` on the main thread's request ring: true when posted, false when the ring is full (nothing
// posted; the requester tries again later). The request must be valid: inside its asset, its destination
// large enough, a chain long enough for the rest, a class of us_loader_class_t (all asserted where the
// loader can see them). Main.
US_THREADS(main)
bool us_loader_submit(const us_loader_req_t *req);

// As us_loader_submit, on the audio thread's ring (its stream refills). Audio.
US_THREADS(audio)
bool us_loader_submit_audio(const us_loader_req_t *req);

// Cancels the main thread's requests that carry `tag` and `reply`: each ends at its next chunk (cancelled
// when bytes were left), so a request already being read stops after its current chunk. A request already
// ended is not touched. True when posted, false when the ring is full. Main.
US_THREADS(main)
bool us_loader_cancel(uint32_t tag, us_loader_reply_t reply);

// As us_loader_cancel, for the audio thread's requests (a stopped stream's refills). Audio.
US_THREADS(audio)
bool us_loader_cancel_audio(uint32_t tag, us_loader_reply_t reply);

// Moves the main thread's requests that carry `tag` and `reply` into US_LOADER_NOW if they are in a lower
// class (a preloaded picture became a residency stall). True when posted, false when the ring is full. Main.
US_THREADS(main)
bool us_loader_promote(uint32_t tag, us_loader_reply_t reply);

// Tells the loader the session clock the PRELOAD deadlines count on (us, the VM's virtual time at this frame's vblank),
// once a frame (lane CPUFRAME, ruling LR-269): the loader reads a PRELOAD below main (runtime.loader.params
// preload_priority) until the time it must read it at its own priority to land it, and every PRELOAD before it, by
// its deadline at the preload plan's throughput (preload_bytes_per_ms) less a margin (preload_due_margin_us); once
// that time has come this raises it, mid-chunk too. A stream refill, a read needed now and a promote raise it as they
// are posted (INV-TIME-2: a refill waits one chunk read at most). The clock starts at 0. Main.
US_THREADS(main)
void us_loader_clock(uint64_t session_us);

// Asks the loader to finish its chunk and close every file (system.md section 3, suspend step 2); it is
// done when us_loader_state says SUSPENDED and settled. Requests keep queueing meanwhile. Main.
US_THREADS(main)
void us_loader_suspend(void);

// Asks the loader to close and reopen every file and check that the card holds the package boot validated
// (us_pack_recheck), then read on: after a resume, and on the player's confirm on the retry screen
// (system.md sections 3, 4; INV-SYS-3). A stopped read is read again. When settled, us_loader_state says
// RUNNING, or STOPPED with the error: US_E_IO_MS_REMOVED (still no medium), US_E_PACK_MISMATCH (another
// package: fatal), io's or pack's others. Main.
US_THREADS(main)
void us_loader_resume(void);

// The loader's state as main sees it now (frame phase 2): a STOPPED loader's error is what the retry or
// error screen shows (US_E_IO_MS_REMOVED within the frame of the first failed read, INV-SYS-3). Main.
US_THREADS(main)
us_loader_state_t us_loader_state(void);

// One pass of the loader: takes the waiting requests and controls off both rings, acts on a suspend or a
// resume asked for, then, while running, reads the next chunk of the queue's best request and posts the
// completions due. True when it read or posted something (call again), false when there is nothing to do
// now. The body of us_loader_thread; host tests drive it directly. Loader.
US_THREADS(loader)
bool us_loader_step(void);

// The loader thread's body (spec/modules.toml [meta.threads] us_loader `entry`, started by the application
// after us_loader_init): us_loader_step while it has work, else a sleep of
// runtime.loader.params.idle_poll_ms. Never returns. Loader.
US_THREADS(loader)
US_NORETURN void us_loader_thread(void *arg);

#endif // US_LOADER_H
