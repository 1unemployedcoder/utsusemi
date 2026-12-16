// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: an MPEG-1 Layer III frame's length, 144000 x kbit/s / Hz plus its padding byte, from the header's
// bit-rate and sample-rate indices (ISO/IEC 11172-3); the test's shape (each stream decoded alone from its first
// frame as the reference, then N contexts round-robin from the first frame, every frame CRC-compared) from the
// Stage 0 four-stream test (bench/src/codectest.c, own; check2 audio.codec.n4).
// Check 3 item 10 (check3.md): five and six concurrent MP3 decoders. Six synthetic MP3s beside the EBOOT decode
// alone, then on 5 and on 6 contexts at once. The contexts are snd's decoder exactly: its firmware port
// (snd_port.h), its context size and its cache maintenance (the frame written back once, each decoded frame
// dropped from the cache before it is read), on more contexts than snd opens, which is what the item asks. It
// runs before snd is up in a run (the mixer's own four decoders would count against the firmware's), beside the
// loader's reads, so it loads the codec module itself (snd and mpeg load it only when they start; without it every
// context fails at once on the PSP, while PPSSPP's codecs need no module: the first two PSP runs' reference failed),
// and records the first failing open and decode with their firmware codes.

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "gen/us_budget.h"
#include "gen/us_tests.h"
#include "hw.h"
#include "snd/snd.h"
#include "snd/snd_port.h"
#include "sys/sys.h"

#define STREAMS      6u
#define FRAMES       100u // frames per stream (about 2.6 s of each)
#define CTX          US_BUDGET_SND_MP3_CONTEXT_BYTES
#define ROUND_US_MAX (US_TESTS_CHECK3_ITEM10_ROUND_MS_MAX * 1000u) // one round of every context at most

static const char *const k_files[STREAMS] = {"bgm_a.mp3",   "bgm_b.mp3", "loop.mp3",
                                             "mp3loop.mp3", "mov25.mp3", "mov30.mp3"};

typedef struct stream_t {
    us_dma_buf_t file;
    uint32_t frames;
    uint32_t off[FRAMES];
    uint32_t size[FRAMES];
    uint32_t crc[FRAMES];
} stream_t;

static struct {
    stream_t st[STREAMS];
    us_dma_buf_t ctx[STREAMS];
    us_dma_buf_t pcm[STREAMS];
    bool open[STREAMS];
    uint32_t round_us[FRAMES];
    int32_t ref_open_rc;   // the reference's first failing open (0: none)
    int32_t ref_decode_rc; // its first failing decode (0: none) and where
    uint32_t ref_stream;
    uint32_t ref_frame;
} s;

uint32_t hw_mp3_frame_len(const uint8_t *h) {
    static const uint16_t kbps[16] = {0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0};
    static const uint16_t hz[4] = {44100, 48000, 32000, 0};
    if (h[0] != 0xFFu || (h[1] & 0xFEu) != 0xFAu) {
        return 0; // not an MPEG-1 Layer III frame header
    }
    const uint32_t k = kbps[h[2] >> 4];
    const uint32_t r = hz[(h[2] >> 2) & 3u];
    return k == 0u || r == 0u ? 0u : 144000u * k / r + ((h[2] >> 1) & 1u);
}

static bool load(stream_t *st, const char *name, uint32_t want) {
    uint32_t bytes = 0;
    if (!hw_file_load(name, &st->file, &bytes)) {
        return false;
    }
    const uint8_t *p = st->file.ptr;
    uint32_t off = 0;
    st->frames = 0;
    while (st->frames < want && off + 4u <= bytes) {
        const uint32_t n = hw_mp3_frame_len(p + off);
        if (n == 0u || off + n > bytes) {
            break;
        }
        st->off[st->frames] = off;
        st->size[st->frames] = n;
        st->frames++;
        off += n;
    }
    return st->frames == want;
}

// Opens context `c` as snd opens a decoder: zeroed, its memory need, the Media Engine's memory, the init.
static int32_t ctx_open(uint32_t c) {
    memset(s.ctx[c].ptr, 0, CTX);
    int32_t rc = us_snd_port_mp3_need_mem(s.ctx[c].ptr);
    if (rc >= 0) {
        rc = us_snd_port_mp3_edram_get(s.ctx[c].ptr);
    }
    if (rc >= 0) {
        rc = us_snd_port_mp3_init(s.ctx[c].ptr);
        if (rc < 0) {
            (void)us_snd_port_mp3_edram_release(s.ctx[c].ptr);
        }
    }
    s.open[c] = rc >= 0;
    return rc;
}

static void ctx_close_all(void) {
    for (uint32_t c = 0; c < STREAMS; c++) {
        if (s.open[c]) {
            (void)us_snd_port_mp3_edram_release(s.ctx[c].ptr);
            s.open[c] = false;
        }
    }
}

// Decodes frame `f` of stream `i` on context `c` into its PCM buffer and drops that buffer from the cache.
static int32_t decode(uint32_t c, uint32_t i, uint32_t f) {
    const stream_t *st = &s.st[i];
    const int32_t rc =
        us_snd_port_mp3_decode(s.ctx[c].ptr, (const uint8_t *)st->file.ptr + st->off[f], st->size[f], s.pcm[c].ptr);
    us_sys_dma_from_device(&s.pcm[c], 0, s.pcm[c].bytes);
    return rc;
}

static uint32_t pcm_crc(uint32_t c) {
    return us_base_crc32(0u, s.pcm[c].ptr, US_SND_MP3_PCM_BYTES);
}

// The reference: each stream alone on a fresh context. False when a context does not open or a frame fails (the
// first failure's code and place kept).
static bool reference(uint32_t frames) {
    bool ok = true;
    for (uint32_t i = 0; i < STREAMS && ok; i++) {
        const int32_t open_rc = ctx_open(0);
        ok = open_rc >= 0;
        s.ref_open_rc = ok ? 0 : open_rc;
        s.ref_stream = i;
        for (uint32_t f = 0; f < frames && ok; f++) {
            const int32_t rc = decode(0, i, f);
            ok = rc >= 0;
            s.ref_decode_rc = ok ? 0 : rc;
            s.ref_frame = f;
            s.st[i].crc[f] = pcm_crc(0);
        }
        ctx_close_all();
        hw_tick();
    }
    return ok;
}

// N contexts round-robin from the first frame: the verdict of check3.md's threshold. True when it passes.
static bool concurrent(uint32_t n, uint32_t frames) {
    char k[48];
    char tag[8];
    (void)snprintf(tag, sizeof tag, "n%lu", (unsigned long)n);
    hw_stage(n == 5u ? "item10 open 5 contexts" : "item10 open 6 contexts");
    uint32_t opened = 0;
    int32_t first_rc = 0;
    for (uint32_t c = 0; c < n; c++) {
        const int32_t rc = ctx_open(c);
        opened += rc >= 0 ? 1u : 0u;
        first_rc = first_rc == 0 && rc < 0 ? rc : first_rc;
    }
    (void)snprintf(k, sizeof k, "c3.item10.%s.open_rc", tag);
    hw_put_x(k, (uint32_t)first_rc);
    uint32_t bad = 0;
    uint32_t errors = 0;
    if (opened == n) {
        hw_stage(n == 5u ? "item10 decode 5" : "item10 decode 6");
        for (uint32_t f = 0; f < frames; f++) {
            const uint64_t t0 = hw_now_us();
            int32_t rc = 0;
            for (uint32_t c = 0; c < n; c++) {
                const int32_t r = decode(c, c, f);
                rc = r < 0 ? r : rc;
            }
            s.round_us[f] = (uint32_t)(hw_now_us() - t0);
            errors += rc < 0 ? 1u : 0u;
            for (uint32_t c = 0; c < n; c++) {
                bad += pcm_crc(c) != s.st[c].crc[f] ? 1u : 0u;
            }
            hw_tick();
        }
    }
    ctx_close_all();
    (void)snprintf(k, sizeof k, "c3.item10.%s.decode_error_rounds", tag);
    hw_put_u(k, errors);
    const hw_stats_t rs = hw_stats(s.round_us, opened == n ? frames : 0u);
    (void)snprintf(k, sizeof k, "c3.item10.%s.round_us", tag);
    hw_put_stats(k, &rs);
    (void)snprintf(k, sizeof k, "c3.item10.%s.opened", tag);
    const uint32_t m_open = hw_measure(k, opened);
    (void)snprintf(k, sizeof k, "c3.item10.%s.mismatched_frames", tag);
    const uint32_t m_bad = hw_measure(k, bad + errors);
    (void)snprintf(k, sizeof k, "c3.item10.%s.round_us_max", tag);
    const uint32_t m_round = hw_measure(k, rs.max);
    char why[96];
    if (m_open < n) {
        (void)snprintf(why, sizeof why, "only %lu of %lu contexts opened", (unsigned long)m_open, (unsigned long)n);
    } else if (m_bad > 0u) {
        (void)snprintf(why, sizeof why, "%lu frames differ from the decode alone", (unsigned long)m_bad);
    } else {
        (void)snprintf(why, sizeof why, "round %lu us > %lu us", (unsigned long)m_round, (unsigned long)ROUND_US_MAX);
    }
    const bool pass = m_open == n && m_bad == 0u && m_round <= ROUND_US_MAX;
    (void)snprintf(k, sizeof k, "c3.item10.%s", tag);
    hw_verdict(k, pass, why);
    return pass;
}

void hw_item10(void) {
    if (hw_snd_up()) {
        hw_skip("c3.item10", "snd's own decoders are open in this run: start the program again and run item 10 first");
        return;
    }
    const uint32_t frames = hw_smoke() ? 24u : FRAMES;
    bool media = true;
    for (uint32_t i = 0; i < STREAMS; i++) {
        media = media && load(&s.st[i], k_files[i], frames);
        s.ctx[i] = hw_take(CTX);
        s.pcm[i] = hw_take(US_SND_MP3_PCM_BYTES);
    }
    if (!media) {
        hw_skip("c3.item10", "the six synthetic MP3s are not beside the EBOOT (copy the card folder whole)");
        return;
    }
    hw_load_start(false, true);
    hw_put_u("c3.item10.frames_per_stream", frames);
    hw_stage("item10 codec module");
    const us_err_t mod = us_sys_module_load(US_SYS_MODULE_AVCODEC);
    hw_put("c3.item10.avcodec", us_err_name(mod));
    hw_put_x("c3.item10.avcodec_raw", mod == US_OK ? 0u : (uint32_t)us_sys_last_firmware_code());
    hw_stage("item10 reference decodes");
    const bool ref = mod == US_OK && reference(frames);
    hw_put("c3.item10.reference", ref ? "ok" : "a context or a frame failed alone");
    if (!ref && mod == US_OK) {
        char where[64];
        (void)snprintf(where, sizeof where, "%s frame %lu", k_files[s.ref_stream], (unsigned long)s.ref_frame);
        hw_put("c3.item10.reference.failed_at", s.ref_open_rc != 0 ? k_files[s.ref_stream] : where);
        hw_put_x("c3.item10.reference.open_rc", (uint32_t)s.ref_open_rc);
        hw_put_x("c3.item10.reference.decode_rc", (uint32_t)s.ref_decode_rc);
    }
    static const uint32_t k_tried[US_TESTS_CHECK3_ITEM10_DECODERS_TRIED_COUNT] = US_TESTS_CHECK3_ITEM10_DECODERS_TRIED;
    const bool five = ref && concurrent(k_tried[0], frames);
    const bool six = ref && concurrent(k_tried[1], frames);
    if (five) {
        hw_branch(10, "10A",
                  six ? "5 and 6 decoders bit-exact within the round time: limit 5, and MP3 voices possible"
                      : "5 decoders bit-exact within the round time: the limit becomes 5 (6 failed)");
    } else {
        hw_branch(10, "10B",
                  ref ? "5 decoders failed (see c3.item10.n5.why): the limit stays 4 with the degrade rule"
                      : "a stream failed alone: the limit stays 4 with the degrade rule");
    }
}
