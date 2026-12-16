// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Stage 0 video bench: H.264 480x272 on the Media Engine, two paths, two frame rates.
//   EBOOT subahibi_vpsmf (path A): PSMF files (tools/psmf.py) through the user-mode sceMpeg
//     ringbuffer: sceMpegRingbufferPut -> sceMpegGetAvcAu -> sceMpegAvcDecode (RGBA 8888).
//   EBOOT subahibi_vnal (path B): raw NAL units (tools/h264.py nalpack) through the VSH
//     libmpeg as PMPlayer Advance does: flash0:/kd/mpeg_vsh.prx loaded with ARK-4's kubridge
//     (kuKernelLoadModule), sceMpegCreate mode 4 with a 4 MiB-aligned "ddrtop" buffer,
//     sceMpegGetAvcNalAu -> sceMpegAvcDecode -> sceMpegAvcDecodeDetail2 -> sceMpegBaseCscAvc.
// Each movie (29.97 and 25 fps, 30 s) plays against its MP3 audio track (sceAudiocodec,
// normal channel): frame p is shown at the vblank nearest to p / fps on the audio clock
// (samples played). Measured: decode time per picture, frame index read back from the
// picture's binary cells (decoder accepted the stream, no skipped/duplicated pictures),
// late (dropped) frames, frame A/V offset, and beep-vs-white-box offset (beep onsets found
// in the PCM we play, flips taken on the audio clock). Everything is computed; the separate
// video titles also ask the owner to confirm smoothness and sync at the end (check2 does not).
//
// Hardware run 2026-11-28 (PSP-3000 6.61): both titles froze after "clock.333.*"; nothing of
// the first movie reached the file because its results were flushed only after the teardown.
// Since then: a breadcrumb (bc_stage) before every risky call, a probe that decodes the first
// pictures without audio before the timed run, results flushed before the teardown, and the
// path A teardown passes &mpeg to sceMpegUnRegistStream (see dec_close).
#include <kubridge.h>
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspctrl.h>
#include <pspdebug.h>
#include <pspdisplay.h>
#include <pspgu.h>
#include <pspiofilemgr.h>
#include <pspkernel.h>
#include <pspmodulemgr.h>
#include <pspmpeg.h>
#include <psputility.h>

#include "avmath.h"
#include "avsys.h"
#include "bench.h"
#include "ge.h"
#include "media.h"
#include "mp3dec.h"

#ifdef BENCH_VIDEO_NAL
#define PATH_TAG      "b"
#define PATH_NAME     "raw NAL (mpeg_vsh)"
#define PATH_ACCEPTED "path B: ME decoded every frame"
#else
#define PATH_TAG      "a"
#define PATH_NAME     "PSMF (sceMpeg)"
#define PATH_ACCEPTED "path A: ME decoded every frame"
#endif

#define FRAME_STRIDE           512
#define FRAME_BYTES            (FRAME_STRIDE * SCR_H * 4)
#define AUDIO_GRAIN            512
#define SCE_MPEG_ERROR_NO_DATA 0x80618001u

static const Params *P;
static void *g_frame[2];

// ---------------------------------------------------------------------------------------
// Decoders

// The firmware's ringbuffer is 48 bytes: pspsdk's SceMpegRingbuffer (44) plus the caller's $gp,
// which sceMpegRingbufferConstruct stores at +44 (pspautotests tests/video/mpeg/shared.h,
// SceMpegRingbuffer2, dumped on a PSP). The union keeps that word inside our struct.
typedef union {
    SceMpegRingbuffer rb;
    uint8_t raw[64];
} MpegRingbuffer;

typedef struct {
    SceMpeg mpeg;
    MpegRingbuffer rbu __attribute__((aligned(64)));
    SceMpegAu au_s __attribute__((aligned(64)));
    SceMpegAu *au;
    void *mpeg_mem;
    void *rb_mem;
    SceMpegStream *stream;
    void *esbuf;
    SceUID fd;
    int eof;
    int calls;
    int pictures;
    int errors;
    int first_error;
    uint32_t put_us_max;
    int created;
#ifdef BENCH_VIDEO_NAL
    Blob nal;
    const uint8_t *sps, *pps;
    int sps_len, pps_len, count;
    const uint32_t *index;
    const uint8_t *data;
    void *ddrtop;
#endif
} Dec;

static int dec_error(Dec *d, int rc) {
    if (d->errors++ == 0) {
        d->first_error = rc;
    }
    return rc;
}

// Breadcrumbs inside the per-picture calls only while probing (a card write per call would
// wreck the timed run); setup and teardown always leave them.
static int g_trace;
static char g_tag[24]; // "video.a30" etc.
#define TRACE(...)                                                                                                     \
    do {                                                                                                               \
        if (g_trace) {                                                                                                 \
            bc_stage(__VA_ARGS__);                                                                                     \
        }                                                                                                              \
    } while (0)

#ifndef BENCH_VIDEO_NAL

static SceInt32 rb_callback(ScePVoid data, SceInt32 packets, ScePVoid param) {
    Dec *d = (Dec *)param;
    if (packets <= 0 || d->eof) {
        return 0;
    }
    const int n = sceIoRead(d->fd, data, (SceSize)packets * 2048);
    if (n <= 0) {
        d->eof = 1;
        return 0;
    }
    return n / 2048;
}

static int dec_open(Dec *d, const char *name) {
    memset(d, 0, sizeof(*d));
    d->au = &d->au_s;
    d->fd = -1;
    const char *file = params_str(P, name);
    char path[320];
    media_path(path, sizeof(path), file ? file : "missing.pmf");
    bc_stage("%s.open_file", g_tag);
    d->fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    res_hex("open_rc", (uint32_t)d->fd);
    if (d->fd < 0) {
        return d->fd;
    }
    static uint8_t header[2048] __attribute__((aligned(64)));
    if (sceIoRead(d->fd, header, sizeof(header)) != (int)sizeof(header)) {
        return -1;
    }
    const int packets = 512;
    bc_stage("%s.query_mem", g_tag);
    const int rb_size = sceMpegRingbufferQueryMemSize(packets);
    const int mem_size = sceMpegQueryMemSize(0);
    res_int("ringbuffer_bytes", rb_size);
    res_int("mpeg_mem_bytes", mem_size);
    if (rb_size <= 0 || mem_size <= 0) {
        return -1;
    }
    d->rb_mem = memalign(64, (size_t)rb_size);
    d->mpeg_mem = memalign(64, (size_t)mem_size);
    if (!d->rb_mem || !d->mpeg_mem) {
        return -1;
    }
    bc_stage("%s.sceMpegRingbufferConstruct", g_tag);
    int rc = sceMpegRingbufferConstruct(&d->rbu.rb, packets, d->rb_mem, rb_size, rb_callback, d);
    res_hex("ringbuffer_rc", (uint32_t)rc);
    if (rc < 0) {
        return rc;
    }
    bc_stage("%s.sceMpegCreate", g_tag);
    rc = sceMpegCreate(&d->mpeg, d->mpeg_mem, mem_size, &d->rbu.rb, FRAME_STRIDE, 0, 0);
    res_hex("create_rc", (uint32_t)rc);
    if (rc < 0) {
        return rc;
    }
    d->created = 1;
    bc_stage("%s.sceMpegAvcDecodeMode", g_tag);
    SceMpegAvcMode mode = {-1, SCE_MPEG_AVC_FORMAT_8888};
    res_hex("decode_mode_rc", (uint32_t)sceMpegAvcDecodeMode(&d->mpeg, &mode));
    bc_stage("%s.sceMpegRegistStream", g_tag);
    d->stream = sceMpegRegistStream(&d->mpeg, 0, 0);
    bc_stage("%s.sceMpegMallocAvcEsBuf", g_tag);
    d->esbuf = sceMpegMallocAvcEsBuf(&d->mpeg);
    bc_stage("%s.sceMpegInitAu", g_tag);
    rc = sceMpegInitAu(&d->mpeg, d->esbuf, d->au);
    res_hex("init_au_rc", (uint32_t)rc);
    bc_stage("%s.sceMpegQueryStreamOffset", g_tag);
    SceInt32 offset = 0, size = 0;
    const int qo = sceMpegQueryStreamOffset(&d->mpeg, header, &offset);
    const int qs = sceMpegQueryStreamSize(header, &size);
    res_hex("query_offset_rc", (uint32_t)qo);
    res_int("stream_offset", offset);
    res_int("stream_size", size);
    if (qo < 0 || qs < 0 || rc < 0 || !d->stream) {
        return qo < 0 ? qo : (qs < 0 ? qs : (rc < 0 ? rc : -1));
    }
    sceIoLseek(d->fd, offset, PSP_SEEK_SET);
    return 0;
}

// Next picture into *buf (one of g_frame). 1 picture, 0 end of stream, < 0 error.
static int dec_next(Dec *d, int which, uint32_t *decode_us) {
    void *buf = g_frame[which];
    uint64_t spent = 0;
    for (int guard = 0; guard < 64; guard++) {
        const int avail = sceMpegRingbufferAvailableSize(&d->rbu.rb);
        if (avail > 0 && !d->eof) {
            TRACE("%s.sceMpegRingbufferPut(%d)", g_tag, avail > 128 ? 128 : avail);
            const uint64_t t0 = now_us();
            const int put = sceMpegRingbufferPut(&d->rbu.rb, avail > 128 ? 128 : avail, avail);
            const uint32_t us = (uint32_t)(now_us() - t0);
            d->put_us_max = us > d->put_us_max ? us : d->put_us_max;
            if (put < 0) {
                return dec_error(d, put);
            }
        }
        TRACE("%s.sceMpegGetAvcAu", g_tag);
        const uint64_t t0 = now_us();
        SceInt32 unused = 0;
        int rc = sceMpegGetAvcAu(&d->mpeg, d->stream, d->au, &unused);
        if (rc < 0) {
            spent += now_us() - t0;
            if (d->eof) {
                // Every packet is in and no complete AU is left. The decoder still holds the
                // last picture; sceMpegAvcDecodeStop's buffer argument is undocumented (a
                // wrong guess writes a frame over the stack), so it is not flushed: the
                // verdict allows the final frame to be missing.
                return 0;
            }
            if ((uint32_t)rc != SCE_MPEG_ERROR_NO_DATA) {
                dec_error(d, rc);
            }
            continue; // feed more data
        }
        TRACE("%s.sceMpegAvcDecode(au %d bytes)", g_tag, (int)d->au->iAuSize);
        SceInt32 pic = 0;
        void *b = buf;
        rc = sceMpegAvcDecode(&d->mpeg, d->au, FRAME_STRIDE, &b, &pic);
        spent += now_us() - t0;
        d->calls++;
        if (rc < 0) {
            return dec_error(d, rc);
        }
        if (pic > 0) {
            d->pictures++;
            *decode_us = (uint32_t)spent;
            return 1;
        }
    }
    return dec_error(d, -2); // no picture after 64 attempts
}

static void dec_close(Dec *d) {
    if (d->created) {
        // Order of Sony's sample (pspautotests tests/video/pmf_simple). Every sceMpeg call
        // takes a pointer to the handle; pspsdk declares sceMpegUnRegistStream with the handle
        // by value, and the first version passed it so: PPSSPP rejects that ("bad mpeg handle":
        // it reads the handle through the pointer, provenance.md PF-3), the PSP's
        // libmpeg dereferences "LIBM" as an address. Hence the cast.
        bc_stage("%s.close.sceMpegFreeAvcEsBuf", g_tag);
        sceMpegFreeAvcEsBuf(&d->mpeg, d->esbuf);
        bc_stage("%s.close.sceMpegUnRegistStream", g_tag);
        sceMpegUnRegistStream((SceMpeg)&d->mpeg, d->stream);
        bc_stage("%s.close.sceMpegDelete", g_tag);
        sceMpegDelete(&d->mpeg);
        bc_stage("%s.close.sceMpegRingbufferDestruct", g_tag);
        sceMpegRingbufferDestruct(&d->rbu.rb);
        d->created = 0;
    }
    if (d->fd >= 0) {
        sceIoClose(d->fd);
        d->fd = -1;
    }
    free(d->rb_mem);
    free(d->mpeg_mem);
    d->rb_mem = d->mpeg_mem = NULL;
}

static int video_modules(void) {
    // The order of the sceMpeg test that ran on a PSP (pspautotests tests/video/mpeg/basic.c:
    // AVCODEC, ATRAC3PLUS, ..., MPEGBASE) and of Sony's PMF sample (pmf_simple.c); the first
    // version skipped ATRAC3PLUS.
    bc_stage("video.a.load_avcodec");
    int rc = av_load_module(PSP_MODULE_AV_AVCODEC, "avcodec");
    bc_stage("video.a.load_atrac3plus");
    rc |= av_load_module(PSP_MODULE_AV_ATRAC3PLUS, "atrac3plus");
    bc_stage("video.a.load_mpegbase");
    rc |= av_load_module(PSP_MODULE_AV_MPEGBASE, "mpegbase");
    return rc;
}

#else // path B: raw NAL units through mpeg_vsh.prx

typedef struct {
    ScePVoid sps;
    SceInt32 sps_size;
    ScePVoid pps;
    SceInt32 pps_size;
    SceInt32 nal_prefix_size;
    ScePVoid nal;
    SceInt32 nal_size;
    SceInt32 mode;
} NalAu;

typedef struct {
    SceInt32 unk0, unk1, width, height, unk4, unk5, unk6, unk7, unk8, unk9;
} AvcInfo;

typedef struct {
    ScePVoid buf[8];
    SceInt32 unk0, unk1, unk2;
} AvcYuv;

typedef struct {
    SceInt32 unk0, unk1, unk2, unk3;
    AvcInfo *info;
    SceInt32 unk5, unk6, unk7, unk8, unk9, unk10;
    AvcYuv *yuv;
    SceInt32 unk12[12];
} AvcDetail2;

typedef struct {
    SceInt32 height_mbs, width_mbs, mode0, mode1;
    ScePVoid buf[8];
} AvcCsc;

// Exported by mpeg_vsh.prx / avcodec.prx; stubs in mpeg_vsh_imports.S.
int sceMpegGetAvcNalAu(SceMpeg *mpeg, NalAu *nal, SceMpegAu *au);
int sceMpegAvcDecodeDetail2(SceMpeg *mpeg, AvcDetail2 **detail);
int sceMpegBaseCscAvc(void *dst, int unk, int width, AvcCsc *csc);

static int g_vsh_loaded;

static int video_modules(void) {
    // As PMPlayer Advance (ppa/mod/codec_prx.c): avcodec, then flash0:/kd/mpeg_vsh.prx loaded
    // with kernel rights and started.
    bc_stage("video.b.load_avcodec");
    int rc = av_load_module(PSP_MODULE_AV_AVCODEC, "avcodec");
    bc_stage("video.b.kuKernelLoadModule(mpeg_vsh)");
    const SceUID mod = kuKernelLoadModule("flash0:/kd/mpeg_vsh.prx", 0, NULL);
    res_hex("mpeg_vsh_load_rc", (uint32_t)mod);
    int st = -1;
    if (mod >= 0) {
        int status = 0;
        bc_stage("video.b.sceKernelStartModule(mpeg_vsh)");
        st = sceKernelStartModule(mod, 0, NULL, &status, NULL);
        res_hex("mpeg_vsh_start_rc", (uint32_t)st);
    }
    g_vsh_loaded = mod >= 0 && st >= 0;
    return rc != 0 ? rc : (g_vsh_loaded ? 0 : (mod < 0 ? mod : st));
}

// As in PMPlayer Advance: SPS and PPS copied together into one 64-byte aligned buffer, and each
// AU handed over from the start of a 64-byte aligned buffer (there every sample is read to the
// start of a malloc_64 buffer, ppa/mod/mp4_read.c). Our container packs AUs at 4-byte
// boundaries, so they are staged.
#define NAL_STAGE_BYTES (128 * 1024)
static uint8_t g_spspps[256] __attribute__((aligned(64)));
static uint8_t g_nal_stage[NAL_STAGE_BYTES] __attribute__((aligned(64)));

static uint32_t rd32le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int dec_open(Dec *d, const char *name) {
    memset(d, 0, sizeof(*d));
    d->fd = -1;
    bc_stage("%s.load_nal", g_tag);
    const int lrc = media_load_param(P, name, &d->nal);
    res_hex("load_rc", (uint32_t)lrc);
    if (lrc != 0) {
        return lrc;
    }
    const uint8_t *h = d->nal.data;
    if (d->nal.size < 52 || memcmp(h, "SHNL", 4) != 0 || rd32le(h + 4) != 1) {
        return -1;
    }
    d->count = (int)rd32le(h + 24);
    d->sps_len = (int)rd32le(h + 32);
    d->pps_len = (int)rd32le(h + 40);
    if (d->sps_len <= 0 || d->pps_len <= 0 || d->sps_len + d->pps_len > (int)sizeof(g_spspps)) {
        return -1;
    }
    memcpy(g_spspps, h + rd32le(h + 28), (size_t)d->sps_len);
    memcpy(g_spspps + d->sps_len, h + rd32le(h + 36), (size_t)d->pps_len);
    sceKernelDcacheWritebackRange(g_spspps, sizeof(g_spspps));
    d->sps = g_spspps;
    d->pps = g_spspps + d->sps_len;
    d->index = (const uint32_t *)(h + rd32le(h + 44));
    d->data = h + rd32le(h + 48);
    res_int("aus", d->count);
    // The ME works on a 4 MiB-aligned 2 MiB window ("ddrtop"); the AU buffer sits inside it.
    // Same allocation as PMPlayer Advance (ppa/mod/mp4avcdecoder.c: memalign(0x400000,
    // 0x200000), AU buffer at +0x10000). Kept across movies, as there.
    static void *ddrtop;
    if (!ddrtop) {
        bc_stage("%s.alloc_ddrtop", g_tag);
        ddrtop = memalign(0x400000, 0x200000);
    }
    d->ddrtop = ddrtop;
    res_hex("ddrtop", (uint32_t)(uintptr_t)d->ddrtop);
    bc_stage("%s.sceMpegQueryMemSize(4)", g_tag);
    const int mem_size = sceMpegQueryMemSize(4);
    res_int("mpeg_mem_bytes", mem_size);
    d->mpeg_mem = mem_size > 0 ? memalign(64, (size_t)mem_size) : NULL;
    d->au = (SceMpegAu *)memalign(64, 64);
    if (!d->ddrtop || !d->mpeg_mem || !d->au) {
        return -1;
    }
    memset(&d->rbu, 0, sizeof(d->rbu));
    bc_stage("%s.sceMpegCreate(mode 4)", g_tag);
    int rc =
        sceMpegCreate(&d->mpeg, d->mpeg_mem, mem_size, &d->rbu.rb, FRAME_STRIDE, 4, (SceInt32)(uintptr_t)d->ddrtop);
    res_hex("create_rc", (uint32_t)rc);
    if (rc < 0) {
        return rc;
    }
    d->created = 1;
    memset(d->au, 0xFF, 64);
    bc_stage("%s.sceMpegInitAu", g_tag);
    rc = sceMpegInitAu(&d->mpeg, (uint8_t *)d->ddrtop + 0x10000, d->au);
    res_hex("init_au_rc", (uint32_t)rc);
    return rc < 0 ? rc : 0;
}

static int dec_next(Dec *d, int which, uint32_t *decode_us) {
    uint64_t spent = 0;
    while (d->calls < d->count) {
        const int i = d->calls++;
        const uint32_t size = d->index[3 * i + 1];
        if (size == 0 || size > NAL_STAGE_BYTES) {
            return dec_error(d, -4);
        }
        memcpy(g_nal_stage, d->data + d->index[3 * i], size);
        sceKernelDcacheWritebackRange(g_nal_stage, (size + 63u) & ~63u);
        NalAu nal = {(ScePVoid)d->sps,      d->sps_len,     (ScePVoid)d->pps, d->pps_len, 4,
                     (ScePVoid)g_nal_stage, (SceInt32)size, i == 0 ? 3 : 0};
        TRACE("%s.sceMpegGetAvcNalAu(au %d, %d bytes)", g_tag, i, (int)nal.nal_size);
        const uint64_t t0 = now_us();
        int rc = sceMpegGetAvcNalAu(&d->mpeg, &nal, d->au);
        if (rc < 0) {
            return dec_error(d, rc);
        }
        TRACE("%s.sceMpegAvcDecode", g_tag);
        SceInt32 pic = 0;
        rc = sceMpegAvcDecode(&d->mpeg, d->au, FRAME_STRIDE, 0, &pic);
        if (rc < 0) {
            return dec_error(d, rc);
        }
        TRACE("%s.sceMpegAvcDecodeDetail2(pic %d)", g_tag, (int)pic);
        AvcDetail2 *det = NULL;
        rc = sceMpegAvcDecodeDetail2(&d->mpeg, &det);
        if (rc < 0 || !det || (pic > 0 && (!det->info || !det->yuv))) {
            return dec_error(d, rc < 0 ? rc : -3);
        }
        if (pic > 0) {
            AvcCsc csc;
            csc.height_mbs = (det->info->height + 15) >> 4;
            csc.width_mbs = (det->info->width + 15) >> 4;
            csc.mode0 = 0;
            csc.mode1 = 0;
            for (int k = 0; k < 8; k++) {
                csc.buf[k] = det->yuv->buf[k];
            }
            TRACE("%s.sceMpegBaseCscAvc(%dx%d)", g_tag, (int)det->info->width, (int)det->info->height);
            rc = sceMpegBaseCscAvc(g_frame[which], 0, FRAME_STRIDE, &csc);
            spent += now_us() - t0;
            if (rc < 0) {
                return dec_error(d, rc);
            }
            d->pictures++;
            *decode_us = (uint32_t)spent;
            return 1;
        }
        spent += now_us() - t0;
    }
    return 0; // the last picture stays in the decoder (no flush on this path)
}

static void dec_close(Dec *d) {
    if (d->created) {
        bc_stage("%s.close.sceMpegDelete", g_tag);
        sceMpegDelete(&d->mpeg);
        d->created = 0;
    }
    media_free(&d->nal);
    free(d->mpeg_mem);
    free(d->au);
    d->mpeg_mem = NULL;
    d->au = NULL;
    // ddrtop is kept: mpeg_vsh may still reference it until the module is gone.
}

#endif

// ---------------------------------------------------------------------------------------
// Movie audio: raw MP3 decode on a normal channel, beep onsets in what is played.

typedef struct {
    Blob blob;
    Mp3Index ix;
    uint32_t off[2048];
    uint16_t size[2048];
    Mp3Codec *codec;
    RawStream raw;
    AudioOut out;
    OnsetDet onsets;
    volatile int stop;
    volatile int started;
    int64_t delay;
} MovieAudio;

static MovieAudio g_ma;
static int16_t g_abuf[2][AUDIO_GRAIN * 2] __attribute__((aligned(64)));

static int audio_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int buf = 0;
    g_ma.started = 1;
    while (!g_ma.stop) {
        int16_t *out = g_abuf[buf];
        buf ^= 1;
        const int n = raw_read(&g_ma.raw, out, AUDIO_GRAIN);
        if (n < AUDIO_GRAIN) {
            memset(out + 2 * n, 0, (size_t)(AUDIO_GRAIN - n) * 4);
        }
        onset_feed(&g_ma.onsets, out, AUDIO_GRAIN, 2);
        if (aout_write(&g_ma.out, out) < 0) {
            // A failing output returns at once; at priority 0x12 this loop would then starve
            // the main thread for good once the stream has ended (nothing else blocks).
            sceKernelDelayThread(AUDIO_GRAIN * 1000000 / 44100);
        }
    }
    return 0;
}

static int movie_audio_open(const char *key) {
    memset(&g_ma, 0, sizeof(g_ma));
    bc_stage("%s.audio.load", g_tag);
    if (media_load_param(P, key, &g_ma.blob) != 0) {
        return -1;
    }
    g_ma.ix.offset = g_ma.off;
    g_ma.ix.size = g_ma.size;
    g_ma.ix.cap = 2048;
    int rc = mp3_index_build(&g_ma.ix, g_ma.blob.data, g_ma.blob.size);
    if (rc != 0) {
        res_int("audio_index_rc", rc);
        return rc;
    }
    g_ma.codec = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
    bc_stage("%s.audio.sceAudiocodec_open", g_tag);
    rc = g_ma.codec ? mp3c_open(g_ma.codec) : -1;
    res_hex("audio_codec_rc", (uint32_t)rc);
    if (rc != 0) {
        res_int("audio_codec_stage", g_ma.codec ? g_ma.codec->stage : 0);
        return rc;
    }
    g_ma.delay = g_ma.ix.enc_delay + MP3_DECODER_DELAY;
    raw_init(&g_ma.raw, g_ma.codec, g_ma.blob.data, &g_ma.ix, 2);
    bc_stage("%s.audio.first_decode", g_tag);
    raw_seek(&g_ma.raw, g_ma.delay); // played sample 0 = movie time 0
    res_int("audio_first_decode_errors", g_ma.raw.decode_errors);
    onset_init(&g_ma.onsets, 6000, 22050);
    bc_stage("%s.audio.sceAudioChReserve", g_tag);
    rc = aout_open(&g_ma.out, 0, AUDIO_GRAIN);
    res_hex("audio_channel_rc", (uint32_t)rc);
    return rc < 0 ? rc : 0;
}

static void movie_audio_close(void) {
    bc_stage("%s.audio.close.sceAudioChRelease", g_tag);
    aout_close(&g_ma.out);
    if (g_ma.codec) {
        bc_stage("%s.audio.close.sceAudiocodecReleaseEDRAM", g_tag);
        mp3c_close(g_ma.codec);
        free(g_ma.codec);
        g_ma.codec = NULL;
    }
    media_free(&g_ma.blob);
}

// ---------------------------------------------------------------------------------------
// Player

static void show_frame(const void *pic, uint32_t vram_off, const char *osd) {
    gl_direct_begin();
    sceGuCopyImage(GU_PSM_8888, 0, 0, SCR_W, SCR_H, FRAME_STRIDE, (void *)pic, 0, 0, FB_STRIDE, VRAM_ABS(vram_off));
    sceGuTexSync();
    gl_direct_end_sync();
    pspDebugScreenSetBase((u32 *)VRAM_UNCACHED(vram_off));
    pspDebugScreenSetXY(0, 33);
    pspDebugScreenSetBackColor(0xFF000000);
    pspDebugScreenSetTextColor(0xFF80FFFF);
    pspDebugScreenPrintf("%-60.60s", osd);
    ge_show(vram_off);
}

#define MAX_REC 1024

static uint32_t g_dec_us[MAX_REC];
static int32_t g_off_us[MAX_REC];
static uint32_t g_abs_us[MAX_REC];

// Signed offsets: min, max, mean, and p99 of the absolute value.
static void res_signed(const char *key, const int32_t *v, int n) {
    if (n <= 0) {
        return;
    }
    int32_t mn = v[0], mx = v[0];
    long long sum = 0;
    for (int i = 0; i < n; i++) {
        mn = v[i] < mn ? v[i] : mn;
        mx = v[i] > mx ? v[i] : mx;
        sum += v[i];
        g_abs_us[i] = (uint32_t)(v[i] < 0 ? -v[i] : v[i]);
    }
    char k[96];
    snprintf(k, sizeof(k), "%s.min", key);
    res_int(k, mn);
    snprintf(k, sizeof(k), "%s.max", key);
    res_int(k, mx);
    snprintf(k, sizeof(k), "%s.mean", key);
    res_int(k, sum / n);
    Summary s;
    summarize(g_abs_us, n, &s);
    snprintf(k, sizeof(k), "%s.abs_p99", key);
    res_int(k, s.p99);
}
static int64_t g_beep_flip[64];
static Dec g_dec __attribute__((aligned(64))); // the firmware keeps pointers into it

static const char *container_key_suffix(void) {
#ifdef BENCH_VIDEO_NAL
    return "nal";
#else
    return "pmf";
#endif
}

typedef struct {
    int frames, beep_every, cells, cell_w, cell_y;
    int64_t fps_num, fps_den;
} MovieParams;

static int movie_params(const char *mov, MovieParams *m) {
    char key[64];
    snprintf(key, sizeof(key), "%s.frames", mov);
    m->frames = (int)params_int(P, key, 0);
    snprintf(key, sizeof(key), "%s.fps_num", mov);
    m->fps_num = params_int(P, key, 0);
    snprintf(key, sizeof(key), "%s.fps_den", mov);
    m->fps_den = params_int(P, key, 1);
    snprintf(key, sizeof(key), "%s.beep_every", mov);
    m->beep_every = (int)params_int(P, key, 30);
    m->cells = (int)params_int(P, "pattern.cells", 16);
    m->cell_w = (int)params_int(P, "pattern.cell_w", 30);
    m->cell_y = (int)params_int(P, "pattern.cell_y", 16);
    return m->frames > 0 && m->fps_num > 0 ? 0 : -1;
}

static int read_index(int which, const MovieParams *m) {
    return cells_read((const uint32_t *)((uintptr_t)g_frame[which] | 0x40000000u), FRAME_STRIDE, m->cells, m->cell_w,
                      m->cell_y);
}

// Probe: open the decoder, decode the first PROBE_PICTURES pictures with a breadcrumb before
// every firmware call, check their frame index, close. No audio, no timing: if the Media
// Engine refuses the stream or the teardown crashes, the file names the call.
#define PROBE_PICTURES 3

static void probe_decoder(const char *mov) {
    MovieParams m;
    res_prefix("video.%s.probe.", PATH_TAG);
    snprintf(g_tag, sizeof(g_tag), "video.%s.probe", PATH_TAG);
    if (movie_params(mov, &m) != 0) {
        res_str("status", "failed: params");
        return;
    }
    ui_status("Video %s: probing the decoder (%s)", PATH_NAME, mov);
    char key[64];
    snprintf(key, sizeof(key), "%s.%s", mov, container_key_suffix());
    const int rc = dec_open(&g_dec, key);
    res_hex("setup_rc", (uint32_t)rc);
    int ok = 0, first_idx = -2;
    if (rc == 0) {
        g_trace = 1;
        for (int p = 0; p < PROBE_PICTURES; p++) {
            uint32_t us = 0;
            bc_stage("%s.picture%d", g_tag, p);
            const int got = dec_next(&g_dec, p & 1, &us);
            if (got != 1) {
                break;
            }
            const int idx = read_index(p & 1, &m);
            if (p == 0) {
                first_idx = idx;
            }
            char k[40];
            snprintf(k, sizeof(k), "picture%d.index", p);
            res_int(k, idx);
            snprintf(k, sizeof(k), "picture%d.decode_us", p);
            res_int(k, us);
            ok += idx == p;
        }
        g_trace = 0;
    }
    res_int("pictures_ok", ok);
    res_int("decode_errors", g_dec.errors);
    res_hex("decode_first_error", (uint32_t)g_dec.first_error);
    res_int("first_index", first_idx);
    res_flush(); // before the teardown, which crashed path A in the first version
    dec_close(&g_dec);
    bc_stage("%s.closed", g_tag);
}

typedef struct {
    int played;
    int ok;
} MovieResult;

static MovieResult play_movie(const char *mov) {
    MovieResult mr = {0, 0};
    const char *rate = strstr(mov, "30") ? "30" : "25";
    res_prefix("video.%s%s.", PATH_TAG, rate);
    snprintf(g_tag, sizeof(g_tag), "video.%s%s", PATH_TAG, rate);
    MovieParams m;
    if (movie_params(mov, &m) != 0) {
        res_str("status", "failed: params");
        return mr;
    }
    const int limit = g_env.smoke ? 60 : m.frames;
    res_int("frames_in_file", m.frames);
    res_int("frames_played_limit", limit);
    ui_status("Video %s: %s %s fps, %d frames", PATH_NAME, mov, rate, limit);

    Dec *const dp = &g_dec;
    char key[64];
    snprintf(key, sizeof(key), "%s.%s", mov, container_key_suffix());
    int rc = dec_open(dp, key);
    res_hex("setup_rc", (uint32_t)rc);
    snprintf(key, sizeof(key), "%s.mp3", mov);
    const int arc = rc == 0 ? movie_audio_open(key) : -1;
    if (rc != 0 || arc != 0) {
        res_str("status", rc != 0 ? "failed: decoder setup" : "failed: audio setup");
        res_flush();
        dec_close(dp);
        movie_audio_close();
        return mr;
    }

    // First picture before the clock starts, so frame 0 is not late.
    bc_stage("%s.first_picture", g_tag);
    uint32_t dus = 0;
    int which = 0;
    int got = dec_next(dp, which, &dus);
    int cell_errors = 0, first_bad = -1, first_bad_read = -2, late = 0, shown = 0, n_dec = 0, n_off = 0;
    bc_stage("%s.audio.thread_start", g_tag);
    const SceUID th = sceKernelCreateThread("bench_maudio", audio_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    if (got == 1 && th >= 0) {
        sceKernelStartThread(th, 0, NULL);
        while (!g_ma.started) {
            sceKernelDelayThread(1000);
        }
    }
    const int64_t frame_samples = 44100 * m.fps_den / m.fps_num;
    for (int k = 0; k < 64; k++) {
        g_beep_flip[k] = -1; // a dropped beep frame leaves its slot empty
    }
    int clock_stalls = 0;
    int p = 0;
    // From here to the end of the loop nothing is written to the card (it would make frames
    // late); the watchdog reports the frame reached (progress) if the run hangs.
    bc_stage("%s.playing", g_tag);
    for (; p < limit && got == 1; p++) {
        bc_progress(p);
        if (p > 0) {
            which ^= 1;
            got = dec_next(dp, which, &dus);
            if (got != 1) {
                break;
            }
        }
        if (n_dec < MAX_REC) {
            g_dec_us[n_dec++] = dus;
        }
        const int idx = read_index(which, &m);
        if (idx != p) {
            if (cell_errors++ == 0) {
                first_bad = p;
                first_bad_read = idx;
            }
        }
        const int64_t t_p = (int64_t)p * 44100 * m.fps_den / m.fps_num;
        const uint64_t wait0 = now_us();
        while (aout_played(&g_ma.out) + 368 < t_p) {
            if (now_us() - wait0 > 2000000) { // the audio clock stopped: do not hang
                clock_stalls++;
                break;
            }
            sceKernelDelayThread(1000);
        }
        if (aout_played(&g_ma.out) > t_p + frame_samples) {
            late++;
            continue; // past its slot: dropped
        }
        char osd[96];
        snprintf(osd, sizeof(osd), "%s%s %4d/%d dec %2u.%u ms late %d bad %d", PATH_TAG, rate, p, limit,
                 (unsigned)(dus / 1000), (unsigned)((dus / 100) % 10), late, cell_errors);
        show_frame(g_frame[which], (shown & 1) ? OFF_FB1 : OFF_FB0, osd);
        sceDisplayWaitVblankStart();
        const int64_t flip = aout_played(&g_ma.out);
        shown++;
        if (n_off < MAX_REC) {
            g_off_us[n_off++] = (int32_t)((flip - t_p) * 1000000 / 44100); // + = picture after its time
        }
        if (p % m.beep_every == 0 && p / m.beep_every < 64) {
            g_beep_flip[p / m.beep_every] = flip;
        }
        if ((p & 15) == 0) {
            exit_checkpoint();
        }
    }
    bc_stage("%s.loop_done(frame %d)", g_tag, p);
    g_ma.stop = 1;
    if (th >= 0) {
        SceUInt timeout = 2 * 1000 * 1000;
        res_hex("audio_thread_end_rc", (uint32_t)sceKernelWaitThreadEnd(th, &timeout));
        sceKernelDeleteThread(th);
    }

    res_int("pictures", dp->pictures);
    res_int("decode_calls", dp->calls);
    res_int("decode_errors", dp->errors);
    res_hex("decode_first_error", (uint32_t)dp->first_error);
    res_int("frames_reached", p);
    res_int("cell_errors", cell_errors);
    res_int("first_bad_frame", first_bad);
    res_int("first_bad_read", first_bad_read);
    res_int("shown", shown);
    res_int("late_dropped", late);
    res_int("audio_clock_stalls", clock_stalls);
    res_summary("decode_us", g_dec_us, n_dec, NULL);
#ifndef BENCH_VIDEO_NAL
    res_int("put_us_max", dp->put_us_max);
#endif
    res_signed("frame_av_offset_us", g_off_us, n_off);
    // Beep (audio) vs white box (video): positive = picture after the sound.
    const int beeps = (limit + m.beep_every - 1) / m.beep_every;
    int n_beep = 0, beep_bad = 0;
    int64_t worst = 0;
    for (int k = 0; k < beeps && k < g_ma.onsets.count && k < 64; k++) {
        if (g_beep_flip[k] < 0) {
            continue;
        }
        const int64_t off_us = (g_beep_flip[k] - g_ma.onsets.at[k]) * 1000000 / 44100;
        if (k < 8) {
            char kk[40];
            snprintf(kk, sizeof(kk), "beep%d.av_us", k);
            res_int(kk, off_us);
        }
        worst = (off_us < 0 ? -off_us : off_us) > (worst < 0 ? -worst : worst) ? off_us : worst;
        beep_bad += off_us > 40000 || off_us < -40000;
        n_beep++;
    }
    res_int("beeps_expected", beeps);
    res_int("beeps_heard", g_ma.onsets.count);
    res_int("beep_av_worst_us", worst);
    res_int("audio.late", g_ma.out.late);
    res_int("audio.underruns", g_ma.out.underruns);
    res_int("audio.decode_errors", g_ma.raw.decode_errors);

    const int expect = limit;
    const int accepted =
        dp->errors == 0 && cell_errors == 0 && p >= expect - 1 && dp->pictures >= expect - 1 && clock_stalls == 0;
    res_verdict("accepted", accepted, PATH_ACCEPTED);
    res_verdict("no_dropped_frames", accepted && late == 0, "video: no late frames");
    res_verdict("av_sync", accepted && n_beep >= 2 && n_beep == beeps && beep_bad == 0,
                "video: beep within 40 ms of the white box");
    res_flush(); // measurements are on the card before the teardown
    dec_close(dp);
    movie_audio_close();
    bc_stage("%s.closed", g_tag);
    mr.played = 1;
    mr.ok = accepted;
    ui_repaint();
    return mr;
}

void video_suite(int owner_check) {
    res_prefix("video.");
    res_str("path", PATH_NAME);
    P = media_params();
    if (!P) {
        res_error("video: media missing");
        return;
    }
    res_prefix("video.%s.", PATH_TAG);
    const int mrc = video_modules();
    res_hex("modules_rc", (uint32_t)mrc);
    if (mrc != 0) {
        char why[96];
        snprintf(why, sizeof(why), "skipped: modules did not load (rc 0x%08x)%s", (unsigned)mrc,
                 g_env.emulator ? " - PPSSPP has no flash0:/kd/mpeg_vsh.prx" : "");
        res_str("status", why);
        ui_status("Video path %s: %s", PATH_TAG, why);
        res_flush();
        return;
    }
    bc_stage("video.%s.sceMpegInit", PATH_TAG);
    res_hex("mpeg_init_rc", (uint32_t)sceMpegInit());
    bc_stage("video.%s.ge_and_frames", PATH_TAG);
    ge_init();
    for (int i = 0; i < 2; i++) {
        if (!g_frame[i]) {
            g_frame[i] = memalign(64, FRAME_BYTES);
        }
        if (!g_frame[i]) {
            res_error("video: out of memory for frame buffers");
            return;
        }
        memset(g_frame[i], 0, FRAME_BYTES);
        sceKernelDcacheWritebackInvalidateRange(g_frame[i], FRAME_BYTES);
    }
    clock_apply(&CLOCKS[1]); // movies play at 333 MHz (PLAN.md)
    res_flush();
    res_prefix("video.%s.", PATH_TAG);
    probe_decoder("mov30");
    exit_checkpoint();
    int all_ok = 1;
    for (int replay = 0; replay < 3; replay++) {
        all_ok = 1;
        const MovieResult a = play_movie("mov30");
        exit_checkpoint();
        const MovieResult b = play_movie("mov25");
        all_ok = a.ok && b.ok;
        res_prefix("video.%s.", PATH_TAG);
        if (!owner_check) {
            break;
        }
        if (g_env.smoke) {
            res_str("owner_check", "skipped: smoke mode (no viewer)");
            break;
        }
        ui_prompt("Both movies smooth, beep on each white box?");
        ui_prompt("CIRCLE yes  CROSS no  TRIANGLE replay (60 s)");
        const uint32_t btn = ui_wait_button(PSP_CTRL_CIRCLE | PSP_CTRL_CROSS | PSP_CTRL_TRIANGLE, 60 * 1000);
        if (btn == PSP_CTRL_TRIANGLE) {
            continue;
        }
        res_str("owner_check",
                btn == PSP_CTRL_CIRCLE ? "smooth and in sync" : (btn == PSP_CTRL_CROSS ? "not ok" : "no answer"));
        break;
    }
    res_prefix("video.%s.", PATH_TAG);
    res_int("all_accepted", all_ok);
    res_flush();
    bc_stage("video.%s.sceMpegFinish", PATH_TAG);
    sceMpegFinish();
    clock_apply(&CLOCKS[0]);
    res_flush();
}
