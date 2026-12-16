// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: psplinkusb (BSD-3-Clause, tools/versions.toml [psplinkusb]): `ld` loads a PRX and starts it with argv
// (psplink/util.c load_start_module); its host0: reads travel in exchanges of at most 64 KiB (usbhostfs/usbhostfs.h
// HOSTFS_MAX_BLOCK, usbhostfs/host_driver.c usb_read_data); a program's sceKernelExitGame makes PSPLink reset itself
// (psplink/main.c exit_reset). PSPSDK's crt0_prx (BSD) calls sceKernelExitGame when main returns, after _fini and
// __libcglue_deinit (its own module start created the main thread). Written from those facts; no code copied.
//
// Our copier (docs/design/agents.md section 7; tools/pspkit/linkcp.py has the job and result files and why PSPLink's
// own `cp` is not used). Under PSPLink it is loaded by `ld` with argv: itself, the job file, the result file (host0:
// paths); as an EBOOT (the gate's PPSSPP smoke, tools/linkcp/smoke.py) it has no arguments and takes linkcp-job.txt
// beside itself, writing linkcp-result.txt there. A copy pumps the source through SLOTS blocks of BLOCK bytes: a
// reader thread fills them while the main thread writes each to the destination, so the USB host file system's reads
// and the card's writes overlap; every read's and write's result is checked, and the bytes read must be the source's
// size. Then the destination is read back the same way for its size and CRC-32 (zlib's: the reflected polynomial
// 0xEDB88320, four bytes a step from four tables). A patch writes the source's bytes (one block at most) at the start
// of an existing destination, which is neither created nor truncated, and reads those back. Each item's line goes
// into the result file as it ends; then the end line on stdout. Under PSPLink it gives back libc and unloads itself,
// so PSPLink's shell carries on as it was (a returning main would reset PSPLink); as an EBOOT it exits.

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>
#include <pspkernel.h>
#include <psploadexec.h>
#include <pspmodulemgr.h>
#include <pspthreadman.h>

PSP_MODULE_INFO("linkcp", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_HEAP_SIZE_KB(64);

enum {
    BLOCK = 1 << 20, // bytes a read or a write moves
    SLOTS = 3,       // blocks in flight: one being read, one being written, one between them
    JOB_MAX = 64 * 1024,
    ITEMS_MAX = 512,
    PATH_MAX_LEN = 512,
    LINE_MAX_LEN = 320,
    READER_PRIORITY = 0x20,
    READER_STACK = 0x4000,
    SHORT_WRITE = 1, // a sink's code for a write that took fewer bytes than given (firmware codes are negative)
};

static const char FORMAT[] = "linkcp/1";
static const char JOB_NAME[] = "linkcp-job.txt";
static const char RESULT_NAME[] = "linkcp-result.txt";

// libc's end, as crt0_prx's _exit runs it before its own ending
extern void _fini(void);
extern void __libcglue_deinit(void);

static uint8_t s_buf[SLOTS][BLOCK] __attribute__((aligned(64)));
static char s_job[JOB_MAX + 1];
static uint32_t s_crc[4][256];

// The pump's shared state: the reader thread fills slots in turn, the main thread empties them in the same turn.
static struct {
    SceUID fd;
    int64_t left;       // bytes the reader has still to read
    int32_t len[SLOTS]; // a filled slot's bytes: 0 the source's end, below 0 the read's error
    SceUID empty;       // slots free to fill
    SceUID full;        // slots filled
    volatile int stop;  // the main thread gave up: the reader ends at its next slot
} s_pump;

typedef int32_t (*sink_fn)(const uint8_t *data, uint32_t n, void *ctx);

// One item's outcome, as its result line carries it.
typedef struct {
    char status[64];
    int64_t bytes;
    int64_t size; // -1: not read back
    uint32_t crc;
    int verified;
    int64_t copy_us;
    int64_t verify_us;
} result_t;

static void crc_init(void) {
    for (uint32_t i = 0; i < 256u; i++) {
        uint32_t c = i;
        for (int k = 0; k < 8; k++) {
            c = (c & 1u) != 0u ? 0xEDB88320u ^ (c >> 1) : c >> 1;
        }
        s_crc[0][i] = c;
    }
    for (uint32_t i = 0; i < 256u; i++) {
        for (int t = 1; t < 4; t++) {
            s_crc[t][i] = (s_crc[t - 1][i] >> 8) ^ s_crc[0][s_crc[t - 1][i] & 0xFFu];
        }
    }
}

// The CRC-32 register (kept inverted, as zlib keeps it) after `n` more bytes.
static uint32_t crc_update(uint32_t c, const uint8_t *p, uint32_t n) {
    while (n >= 4u) {
        uint32_t w;
        memcpy(&w, p, sizeof w); // little-endian, as the tables expect
        c ^= w;
        c = s_crc[3][c & 0xFFu] ^ s_crc[2][(c >> 8) & 0xFFu] ^ s_crc[1][(c >> 16) & 0xFFu] ^ s_crc[0][c >> 24];
        p += 4;
        n -= 4u;
    }
    while (n-- > 0u) {
        c = s_crc[0][(c ^ *p++) & 0xFFu] ^ (c >> 8);
    }
    return c;
}

static int reader(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    for (uint32_t slot = 0;; slot = (slot + 1u) % SLOTS) {
        if (sceKernelWaitSema(s_pump.empty, 1, NULL) < 0 || s_pump.stop != 0) {
            break;
        }
        int32_t n = 0;
        if (s_pump.left > 0) {
            const SceSize want = s_pump.left < BLOCK ? (SceSize)s_pump.left : (SceSize)BLOCK;
            n = sceIoRead(s_pump.fd, s_buf[slot], want);
        }
        s_pump.len[slot] = n;
        if (n > 0) {
            s_pump.left -= n;
        }
        (void)sceKernelSignalSema(s_pump.full, 1);
        if (n <= 0) {
            break;
        }
    }
    return 0;
}

static void say(result_t *r, const char *what, int32_t code) {
    if (code < 0) {
        (void)snprintf(r->status, sizeof r->status, "%s:0x%08X", what, (unsigned)code);
    } else {
        (void)snprintf(r->status, sizeof r->status, "%s", what);
    }
}

// `size` bytes of `fd` through the reader thread into `sink`; the bytes taken in *got. 0, or the failed step's code
// with its name in *what.
static int32_t pump(SceUID fd, int64_t size, sink_fn sink, void *ctx, int64_t *got, const char **what) {
    *got = 0;
    s_pump.fd = fd;
    s_pump.left = size;
    s_pump.stop = 0;
    s_pump.empty = sceKernelCreateSema("linkcp_empty", 0, SLOTS, 2 * SLOTS, NULL);
    s_pump.full = sceKernelCreateSema("linkcp_full", 0, 0, 2 * SLOTS, NULL);
    const SceUID th =
        sceKernelCreateThread("linkcp_reader", reader, READER_PRIORITY, READER_STACK, PSP_THREAD_ATTR_USER, NULL);
    int32_t err = s_pump.empty < 0 ? s_pump.empty : s_pump.full < 0 ? s_pump.full : th < 0 ? th : 0;
    if (err == 0) {
        err = sceKernelStartThread(th, 0, NULL);
    }
    if (err < 0) {
        *what = "thread";
    }
    for (uint32_t slot = 0; err == 0; slot = (slot + 1u) % SLOTS) {
        (void)sceKernelWaitSema(s_pump.full, 1, NULL);
        const int32_t n = s_pump.len[slot];
        if (n <= 0) {
            err = n;
            *what = "read";
            break;
        }
        err = sink(s_buf[slot], (uint32_t)n, ctx);
        if (err != 0) {
            *what = err == SHORT_WRITE ? "short-write" : "write";
            break;
        }
        *got += n;
        (void)sceKernelSignalSema(s_pump.empty, 1);
    }
    s_pump.stop = 1;
    if (th >= 0) {
        (void)sceKernelSignalSema(s_pump.empty, SLOTS); // a reader waiting for a slot wakes and sees stop
        (void)sceKernelWaitThreadEnd(th, NULL);
        (void)sceKernelDeleteThread(th);
    }
    (void)sceKernelDeleteSema(s_pump.empty);
    (void)sceKernelDeleteSema(s_pump.full);
    return err;
}

static int32_t write_sink(const uint8_t *data, uint32_t n, void *ctx) {
    const int32_t w = sceIoWrite(*(const SceUID *)ctx, data, n);
    return w < 0 ? w : (uint32_t)w != n ? SHORT_WRITE : 0;
}

static int32_t crc_sink(const uint8_t *data, uint32_t n, void *ctx) {
    uint32_t *c = ctx;
    *c = crc_update(*c, data, n);
    return 0;
}

// The destination read back from the card: its size and the CRC-32 of its first `limit` bytes (below 0: all).
static void read_back(const char *dst, int64_t limit, result_t *r) {
    const int64_t t0 = sceKernelGetSystemTimeWide();
    const SceUID fd = sceIoOpen(dst, PSP_O_RDONLY, 0);
    if (fd < 0) {
        say(r, "verify-open", fd);
        return;
    }
    const SceOff size = sceIoLseek(fd, 0, PSP_SEEK_END);
    const SceOff start = size >= 0 ? sceIoLseek(fd, 0, PSP_SEEK_SET) : size;
    if (start < 0) {
        (void)sceIoClose(fd);
        say(r, "verify-seek", (int32_t)start);
        return;
    }
    const int64_t want = limit < 0 || limit > size ? size : limit;
    uint32_t c = 0xFFFFFFFFu;
    int64_t got = 0;
    const char *what = "";
    const int32_t err = pump(fd, want, crc_sink, &c, &got, &what);
    (void)sceIoClose(fd);
    r->verify_us = sceKernelGetSystemTimeWide() - t0;
    r->size = size;
    if (err != 0 || got != want) {
        say(r, err != 0 ? "verify-read" : "verify-short", err);
        return;
    }
    r->crc = ~c;
    r->verified = 1;
}

static void copy_item(const char *src, const char *dst, int verify, result_t *r) {
    const int64_t t0 = sceKernelGetSystemTimeWide();
    const SceUID in = sceIoOpen(src, PSP_O_RDONLY, 0);
    if (in < 0) {
        say(r, "open-src", in);
        return;
    }
    const SceOff size = sceIoLseek(in, 0, PSP_SEEK_END);
    const SceOff start = size >= 0 ? sceIoLseek(in, 0, PSP_SEEK_SET) : size;
    if (start < 0) {
        (void)sceIoClose(in);
        say(r, "seek", (int32_t)start);
        return;
    }
    SceUID out = sceIoOpen(dst, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (out < 0) {
        (void)sceIoClose(in);
        say(r, "open-dst", out);
        return;
    }
    const char *what = "";
    const int32_t err = pump(in, size, write_sink, &out, &r->bytes, &what);
    const int closed = sceIoClose(out);
    (void)sceIoClose(in);
    r->copy_us = sceKernelGetSystemTimeWide() - t0;
    if (err != 0) {
        say(r, what, err);
    } else if (r->bytes != size) {
        say(r, "short-read", 0);
    } else if (closed < 0) {
        say(r, "close", closed);
    } else if (verify != 0) {
        read_back(dst, -1, r);
    }
}

static void patch_item(const char *src, const char *dst, int verify, result_t *r) {
    const int64_t t0 = sceKernelGetSystemTimeWide();
    const SceUID in = sceIoOpen(src, PSP_O_RDONLY, 0);
    if (in < 0) {
        say(r, "open-src", in);
        return;
    }
    const int32_t n = sceIoRead(in, s_buf[0], BLOCK);
    const int32_t more = n >= 0 ? sceIoRead(in, s_buf[1], 1) : 0;
    (void)sceIoClose(in);
    if (n <= 0 || more != 0) {
        say(r, n < 0 ? "read" : "patch-size", n < 0 ? n : 0); // empty, or more than a block: no patch
        return;
    }
    const SceUID out = sceIoOpen(dst, PSP_O_WRONLY, 0); // an existing file, neither created nor truncated
    if (out < 0) {
        say(r, "open-dst", out);
        return;
    }
    const int32_t w = sceIoWrite(out, s_buf[0], (SceSize)n);
    const int closed = sceIoClose(out);
    r->copy_us = sceKernelGetSystemTimeWide() - t0;
    if (w != n) {
        say(r, w < 0 ? "write" : "short-write", w < 0 ? w : 0);
        return;
    }
    r->bytes = n;
    if (closed < 0) {
        say(r, "close", closed);
    } else if (verify != 0) {
        read_back(dst, n, r);
    }
}

static void put(SceUID fd, const char *line) {
    if (fd >= 0) {
        (void)sceIoWrite(fd, line, strlen(line));
    }
}

// The next line of the job from *at (NUL-terminated in place), split at tabs into at most `max` words; their count.
static int words(char **at, char *out[], int max) {
    char *line = *at;
    char *nl = strchr(line, '\n');
    if (nl == NULL) {
        return 0;
    }
    *nl = '\0';
    *at = nl + 1;
    int n = 0;
    for (char *w = line; w != NULL && n < max; n++) {
        out[n] = w;
        w = strchr(w, '\t');
        if (w != NULL) {
            *w++ = '\0';
        }
    }
    return n;
}

// The job run, its results into `result_path`; the items done and the items, by *ok and the return.
static int run(const char *job_path, const char *result_path, int *ok) {
    *ok = 0;
    const SceUID res = sceIoOpen(result_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    char line[LINE_MAX_LEN];
    (void)snprintf(line, sizeof line, "%s\n", FORMAT);
    put(res, line);
    const SceUID jf = sceIoOpen(job_path, PSP_O_RDONLY, 0);
    const int32_t len = jf >= 0 ? sceIoRead(jf, s_job, JOB_MAX) : jf;
    if (jf >= 0) {
        (void)sceIoClose(jf);
    }
    s_job[len > 0 ? len : 0] = '\0';
    char *at = s_job;
    char *w[3];
    const int head = words(&at, w, 1) == 1 && strcmp(w[0], FORMAT) == 0 && words(&at, w, 2) == 2 &&
                     strcmp(w[0], "verify") == 0 && (strcmp(w[1], "0") == 0 || strcmp(w[1], "1") == 0);
    const int verify = head != 0 && strcmp(w[1], "1") == 0;
    int items = 0;
    printf("linkcp: start (job %s)\n", head != 0 ? "read" : "unreadable");
    while (head != 0 && items < ITEMS_MAX) {
        const int n = words(&at, w, 3);
        if (n == 0) {
            break;
        }
        result_t r = {.status = "ok", .size = -1};
        if (n == 3 && strcmp(w[0], "copy") == 0) {
            copy_item(w[1], w[2], verify, &r);
        } else if (n == 3 && strcmp(w[0], "patch") == 0) {
            patch_item(w[1], w[2], verify, &r);
        } else {
            say(&r, "bad-item", 0);
        }
        char crc[12] = "-";
        if (r.verified != 0) {
            (void)snprintf(crc, sizeof crc, "%08x", (unsigned)r.crc);
        }
        (void)snprintf(line, sizeof line, "item\t%d\t%s\t%lld\t%lld\t%s\t%lld\t%lld\n", items, r.status,
                       (long long)r.bytes, (long long)r.size, crc, (long long)r.copy_us, (long long)r.verify_us);
        put(res, line);
        printf("linkcp: %d %s %lld bytes\n", items, r.status, (long long)r.bytes);
        *ok += strcmp(r.status, "ok") == 0;
        items++;
    }
    (void)snprintf(line, sizeof line, "done\t%d\t%d\n", items, *ok);
    put(res, line);
    if (res >= 0) {
        (void)sceIoClose(res);
    }
    return items;
}

// `name` beside this program (argv[0]'s folder) into `out`; 0 when it does not fit.
static int beside(const char *self, const char *name, char *out, size_t size) {
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) : 0;
    return len > 0 && snprintf(out, size, "%.*s/%s", (int)len, self, name) < (int)size;
}

int main(int argc, char *argv[]) {
    static char job[PATH_MAX_LEN];
    static char result[PATH_MAX_LEN];
    const int linked = argc >= 3; // PSPLink's `ld PRX JOB RESULT`
    int fits = 0;
    if (linked) {
        fits = snprintf(job, sizeof job, "%s", argv[1]) < (int)sizeof job &&
               snprintf(result, sizeof result, "%s", argv[2]) < (int)sizeof result;
    } else if (argc > 0) {
        fits = beside(argv[0], JOB_NAME, job, sizeof job) && beside(argv[0], RESULT_NAME, result, sizeof result);
    }
    crc_init();
    int ok = 0;
    const int items = fits != 0 ? run(job, result, &ok) : 0;
    printf("linkcp: done %d/%d\n", ok, items);
    (void)fflush(stdout);
    if (!linked) {
        sceKernelExitGame();
        return 0;
    }
    _fini();
    __libcglue_deinit(); // no libc after this
    (void)sceKernelSelfStopUnloadModule(1, 0, NULL);
    for (;;) { // the kernel refused the unload: stay asleep (the Mac finds it loaded: tools/psp.sh reset)
        (void)sceKernelSleepThread();
    }
}
