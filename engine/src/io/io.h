// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The single owner of sceIo* (ADR-0028): files opened by path and kept in a table, which share at most
// open_files_max descriptors (the firmware refuses an open past its own limit: a read whose file has none
// reopens it, closing the least recently used), reads of at most one chunk straight into a device buffer,
// every descriptor closed before a suspend and reopened after a resume or a new card, the Memory Stick's
// presence, and the crash record's append. Two implementations behind
// this header: io/psp/ (the firmware) and io/host/ (macOS: real files, and switches the host tests set,
// io/host/io_host.h); the logic both share is io.c.
// File IO runs on the loader thread; the main thread only at boot (the packs are opened and validated
// there) and on the terminal fatal path (INV-TIME-1, C-THR-3): a read or an open on main after us_mem_seal
// is a failed US_ASSERT.

#ifndef US_IO_H
#define US_IO_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "gen/us_budget.h"
#include "mem/us_dma.h"

// The largest read, one chunk (spec/modules.toml runtime.io.params.chunk_bytes, one cache block): a
// stream refill waits for one chunk at most (INV-TIME-2).
#define US_IO_CHUNK_BYTES US_BUDGET_IO_CHUNK_BYTES

// The longest path io keeps, its terminator included.
#define US_IO_PATH_BYTES 128u

// A file io opened: a slot of its table, valid from us_io_open to us_io_close and across
// us_io_close_all / us_io_reopen_all.
typedef struct us_io_file_t {
    uint32_t slot; // the table's entry
} us_io_file_t;

// What io's descriptors are doing (the Check 3 program's result lines).
typedef struct us_io_stats_t {
    uint32_t descriptors; // descriptors the files not held have now: at most US_BUDGET_IO_OPEN_FILES_MAX
    uint32_t evictions;   // descriptors closed for another file's read since us_io_init (each costs a reopen)
} us_io_stats_t;

// Starts io: records the calling thread as the main thread, for INV-TIME-1's check, and empties the table
// (a descriptor an earlier start left open is closed: the host tests start io again). Boot, main, once,
// before the loader thread starts: us_pack_init calls it (the package's first file IO is pack's, C-THR-3).
US_THREADS(main)
void us_io_init(void);

// Opens `path` (at most US_IO_PATH_BYTES - 1 characters, asserted) for reading into `*out`; io keeps the
// path to reopen it whenever it needs (a read after its descriptor went to another file's, a resume). At most
// spec/modules.toml runtime.io.params.files_max files are kept at once (asserted); their descriptors are at
// most runtime.io.params.open_files_max, the least recently used closed when another is needed (the open's
// own included). Errors: US_E_IO_MS_REMOVED when the Memory Stick is not there, else US_E_IO_OPEN (raw code
// kept, us_io_last_firmware_code). Main at boot (asserted), loader.
US_THREADS(main, loader)
US_MUST_CHECK us_err_t us_io_open(const char *path, us_io_file_t *out);

// Opens `path` as us_io_open does, but its descriptor stays open until us_io_close: io never closes it for
// another file and it is not among open_files_max (it takes one of runtime.io.params.open_files_reserve).
// For a file another thread reads beside the loader (the Check 3 program's own test file): only the thread
// that opened it reads and closes it. Errors as us_io_open's. Main at boot (asserted), loader.
US_THREADS(main, loader)
US_MUST_CHECK us_err_t us_io_open_held(const char *path, us_io_file_t *out);

// Closes `file` and frees its slot. Main at boot, loader.
US_THREADS(main, loader)
void us_io_close(us_io_file_t file);

// Reads `bytes` (1 .. US_IO_CHUNK_BYTES) at byte `offset` of `file` into `dst` at `dst_offset` (a multiple of
// US_DMA_ALIGN), holding the power lock so a suspend never cuts the read in half. The read spans whole
// granules: `bytes` rounded up to US_DMA_ALIGN must fit `dst` after `dst_offset` (the bytes past `bytes` in
// the last granule are the file's next bytes, or anything at its end); all asserted. On return the range
// is coherent for the CPU and for every device (C-MEM-2, INV-GPU-4): its cached lines are written back and
// dropped, which is right whether the firmware delivered the data by DMA or through the CPU's cache. The
// CPU must not have written the range since its last us_sys_dma_to_device (a dirty line could be written
// back over the card's data). A file whose descriptor went to another file's is opened again first (errors
// as us_io_open's). A failed or short read asks for the medium: gone is US_E_IO_MS_REMOVED at once; else the
// read is retried runtime.io.params.read_retries times, then US_E_IO_READ (raw code kept). Main at boot
// (asserted), loader.
US_THREADS(main, loader)
US_MUST_CHECK us_err_t us_io_read(us_io_file_t file, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset,
                                  uint32_t bytes);

// Closes every descriptor and keeps the paths: before a suspend acknowledges, and when the Memory Stick was
// removed (system.md sections 3 and 4). Reading a file before a us_io_reopen_all that succeeds is a failed
// US_ASSERT. Loader.
US_THREADS(loader)
void us_io_close_all(void);

// Reopens every descriptor us_io_close_all closed (after a resume, or on the player's confirm with a medium
// back); the other files reopen at their next read. Checking that the card holds the same package is pack's.
// Errors as us_io_open's, for the first file that fails; the files before it stay open, the rest closed, and
// no read is allowed until a call succeeds. Loader.
US_THREADS(loader)
US_MUST_CHECK us_err_t us_io_reopen_all(void);

// Whether a Memory Stick is in the slot; true when the firmware cannot tell (raw code kept). Main at boot,
// loader.
US_THREADS(main, loader)
bool us_io_medium_present(void);

// Appends `bytes` of `src` to `path` (created when missing), writing back the granules that hold them first
// so the card's DMA reads what the CPU wrote (C-MEM-2): diag's crash record and its end records. True when every byte
// was written; false keeps the raw code. Never on the main thread after boot (C-THR-3): any thread on the terminal
// fatal path (the crash record), else diag's watchdog thread (a session's end record).
US_THREADS(any)
bool us_io_append(const char *path, const us_dma_buf_t *src, uint32_t bytes);

// The raw result of the last firmware call io judged a failure (0 when none): logged next to our code,
// never shown alone (system.md section 6). Any thread; the latest of any thread's failures.
US_THREADS(any)
int32_t us_io_last_firmware_code(void);

// The descriptors' counts now. Any thread (each count is the loader's latest).
US_THREADS(any)
us_io_stats_t us_io_stats(void);

#endif // US_IO_H
