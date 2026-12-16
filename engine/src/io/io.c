// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The logic of io.h both platforms share: the file table, its descriptors (at most open_files_max, the least
// recently used closed for a read that needs one) and its reopen, chunked reads with the power lock, their
// retries and the medium's check, the data cache after a read and before an append, firmware results into
// us_err_t (the raw code kept), and INV-TIME-1's thread check. The platform calls are io_port.h's.

#include "io/io.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "io/io_port.h"
#include "mem/mem.h"
#include "sys/sys.h"

#define FILES_MAX US_BUDGET_IO_FILES_MAX
#define OPEN_MAX  US_BUDGET_IO_OPEN_FILES_MAX

// One file io keeps: its path (for every reopen) and its descriptor, -1 while it has none.
typedef struct io_file_t {
    char path[US_IO_PATH_BYTES];
    int32_t fd;
    uint32_t used; // s.uses when it was last opened or read: the least recently used descriptor is closed first
    bool held;     // us_io_open_held: its descriptor stays open until us_io_close, outside open_files_max
    bool reopen;   // us_io_close_all closed its descriptor: us_io_reopen_all opens it again
    bool taken;    // stored last when opened (release), first when closed: a scan that sees it sees the rest
} io_file_t;

// The table and its counts are written by the main thread at boot and by the loader thread after it (the
// loader starts once boot has opened the packs, so the two never overlap); a held file's slot only by the
// thread that opened it, which no other thread's read, open or close touches (but a suspend's
// us_io_close_all, when no such thread reads); last_code by any thread.
static struct {
    // The last failing firmware result; a 32-bit store is atomic on both platforms and the latest wins,
    // so it carries no owner.
    int32_t last_code;
    int32_t main_id;     // the main thread, recorded by us_io_init
    uint32_t main_known; // us_io_init has run
    uint32_t open;       // descriptors of the files not held (at most OPEN_MAX), stored with release for us_io_stats
    uint32_t uses;       // opens and reads of those files so far: the clock of `used`
    uint32_t evictions;  // descriptors closed for another file's read, stored with release for us_io_stats
    bool suspended;      // from us_io_close_all to a us_io_reopen_all that succeeded: no read
    io_file_t file[FILES_MAX];
} s;

// Keeps a failing firmware result for the log.
static void keep(int32_t code) {
    if (code < 0) {
        US_STORE_REL(&s.last_code, code);
    }
}

// INV-TIME-1 (C-THR-3): after boot, which us_mem_seal ends, the main thread does no file IO.
static void check_thread(void) {
    US_ASSERT(s.main_known != 0u);
    US_ASSERT(!us_mem_sealed() || us_sys_thread_self().id != s.main_id);
}

static uint32_t granules(uint32_t bytes) {
    return (bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u);
}

// Whether the medium is known to be out (a failed query counts as present: the read's own error stands).
static bool medium_gone(void) {
    const int32_t m = us_io_port_medium();
    keep(m);
    return m == 0;
}

void us_io_init(void) {
    for (uint32_t i = 0; i < FILES_MAX; i++) {
        if (s.file[i].taken && s.file[i].fd >= 0) {
            keep(us_io_port_close(s.file[i].fd)); // an earlier start's (the host tests start io again)
        }
        s.file[i].fd = -1;
        s.file[i].held = false;
        s.file[i].reopen = false;
        s.file[i].taken = false;
    }
    s.open = 0;
    s.uses = 0;
    s.evictions = 0;
    s.suspended = false;
    s.main_id = us_sys_thread_self().id;
    s.main_known = 1;
}

// Closes the descriptor of `f` (it has one).
static void close_fd(io_file_t *f) {
    keep(us_io_port_close(f->fd));
    f->fd = -1;
    if (!f->held) {
        US_STORE_REL(&s.open, s.open - 1u);
    }
}

// Closes the least recently used descriptor of the files not held while they have open_files_max: the firmware
// refuses an open past its limit (resources.md section 3).
static void make_room(void) {
    while (s.open >= OPEN_MAX) {
        io_file_t *lru = NULL;
        for (uint32_t i = 0; i < FILES_MAX; i++) {
            io_file_t *f = &s.file[i];
            if (US_LOAD_ACQ(&f->taken) && !f->held && f->fd >= 0 && (lru == NULL || f->used < lru->used)) {
                lru = f;
            }
        }
        US_ASSERT(lru != NULL);
        close_fd(lru);
        US_STORE_REL(&s.evictions, s.evictions + 1u);
    }
}

// Opens the slot's kept path into its descriptor (it has none), making room first unless the file is held.
static us_err_t open_slot(io_file_t *f) {
    if (!f->held) {
        make_room();
    }
    const int32_t fd = us_io_port_open(f->path);
    if (fd < 0) {
        keep(fd);
        f->fd = -1;
        return medium_gone() ? US_E_IO_MS_REMOVED : US_E_IO_OPEN;
    }
    f->fd = fd;
    if (!f->held) {
        US_STORE_REL(&s.open, s.open + 1u);
        f->used = ++s.uses;
    }
    return US_OK;
}

// Copies `path` into `out`; false when it does not fit.
static bool copy_path(char *out, const char *path) {
    for (uint32_t i = 0; i < US_IO_PATH_BYTES; i++) {
        out[i] = path[i];
        if (path[i] == '\0') {
            return true;
        }
    }
    return false;
}

// Takes a free slot for `path` and opens it, `held` or not.
static us_err_t open_file(const char *path, bool held, us_io_file_t *out) {
    check_thread();
    *out = (us_io_file_t){.slot = FILES_MAX};
    uint32_t slot = 0;
    while (slot < FILES_MAX && s.file[slot].taken) {
        slot++;
    }
    US_ASSERT(slot < FILES_MAX && path != NULL);
    io_file_t *f = &s.file[slot];
    const bool fits = copy_path(f->path, path);
    US_ASSERT(fits);
    f->held = held;
    f->reopen = false;
    const us_err_t err = open_slot(f);
    if (err != US_OK) {
        return err;
    }
    US_STORE_REL(&f->taken, true);
    *out = (us_io_file_t){.slot = slot};
    return US_OK;
}

us_err_t us_io_open(const char *path, us_io_file_t *out) {
    return open_file(path, false, out);
}

us_err_t us_io_open_held(const char *path, us_io_file_t *out) {
    return open_file(path, true, out);
}

void us_io_close(us_io_file_t file) {
    check_thread();
    US_ASSERT(file.slot < FILES_MAX && s.file[file.slot].taken);
    io_file_t *f = &s.file[file.slot];
    US_STORE_REL(&f->taken, false);
    if (f->fd >= 0) {
        close_fd(f);
    }
    f->reopen = false;
}

us_err_t us_io_read(us_io_file_t file, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset, uint32_t bytes) {
    check_thread();
    US_ASSERT(file.slot < FILES_MAX && s.file[file.slot].taken && !s.suspended);
    US_ASSERT(bytes != 0u && bytes <= US_IO_CHUNK_BYTES);
    const uint32_t span = granules(bytes);
    US_ASSERT(dst->ptr != NULL && dst_offset % US_DMA_ALIGN == 0u);
    US_ASSERT(dst_offset <= dst->bytes && span <= dst->bytes - dst_offset);
    io_file_t *f = &s.file[file.slot];
    if (f->fd < 0) {
        US_ASSERT(!f->held); // a held file keeps its descriptor
        const us_err_t err = open_slot(f);
        if (err != US_OK) {
            return err;
        }
    } else if (!f->held) {
        f->used = ++s.uses;
    }
    uint8_t *p = (uint8_t *)dst->ptr + dst_offset;
    for (uint32_t attempt = 0;; attempt++) {
        const bool locked = us_sys_power_lock();
        const int32_t got = us_io_port_read(f->fd, offset, p, span);
        if (locked) {
            us_sys_power_unlock();
        }
        if (got >= 0 && (uint32_t)got >= bytes) {
            // whether the firmware moved the data by DMA (memory holds it, a cached line may be stale) or
            // through the CPU (dirty lines hold it), writing back then dropping leaves memory and cache
            // agreeing on the card's bytes, for the CPU and for the GE, SAS or the Media Engine alike
            us_sys_dma_to_device(dst, dst_offset, span);
            us_sys_dma_from_device(dst, dst_offset, span);
            return US_OK;
        }
        keep(got);
        if (medium_gone()) {
            return US_E_IO_MS_REMOVED; // the retry screen within a second of the first failed read (INV-SYS-3)
        }
        if (attempt >= US_BUDGET_IO_READ_RETRIES) {
            return US_E_IO_READ;
        }
    }
}

void us_io_close_all(void) {
    check_thread();
    for (uint32_t i = 0; i < FILES_MAX; i++) {
        io_file_t *f = &s.file[i];
        if (f->taken && f->fd >= 0) {
            close_fd(f);
            f->reopen = true;
        }
    }
    s.suspended = true;
}

us_err_t us_io_reopen_all(void) {
    check_thread();
    for (uint32_t i = 0; i < FILES_MAX; i++) {
        io_file_t *f = &s.file[i];
        if (f->taken && f->reopen) {
            const us_err_t err = open_slot(f);
            if (err != US_OK) {
                return err;
            }
            f->reopen = false;
        }
    }
    s.suspended = false;
    return US_OK;
}

us_io_stats_t us_io_stats(void) {
    return (us_io_stats_t){.descriptors = US_LOAD_ACQ(&s.open), .evictions = US_LOAD_ACQ(&s.evictions)};
}

bool us_io_medium_present(void) {
    check_thread();
    return !medium_gone();
}

bool us_io_append(const char *path, const us_dma_buf_t *src, uint32_t bytes) {
    US_ASSERT(path != NULL && bytes <= src->bytes);
    if (bytes == 0u) {
        return true;
    }
    us_sys_dma_to_device(src, 0, granules(bytes));
    const int32_t n = us_io_port_append(path, src->ptr, bytes);
    keep(n);
    return n >= 0 && (uint32_t)n == bytes;
}

int32_t us_io_last_firmware_code(void) {
    return US_LOAD_ACQ(&s.last_code);
}
