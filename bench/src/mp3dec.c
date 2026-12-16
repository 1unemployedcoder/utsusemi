// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "mp3dec.h"

#include <string.h>

#include <pspaudiocodec.h>
#include <pspkernel.h>

#include "bench.h"

// ---- sceAudiocodec -------------------------------------------------------------------------

int mp3c_open(Mp3Codec *c) {
    memset(c->ctx, 0, sizeof(c->ctx));
    c->edram = c->inited = 0;
    c->stage = 1;
    int rc = sceAudiocodecCheckNeedMem(c->ctx, PSP_CODEC_MP3);
    if (rc < 0) {
        return rc;
    }
    c->stage = 2;
    rc = sceAudiocodecGetEDRAM(c->ctx, PSP_CODEC_MP3);
    if (rc < 0) {
        return rc;
    }
    c->edram = 1;
    c->stage = 3;
    rc = sceAudiocodecInit(c->ctx, PSP_CODEC_MP3);
    if (rc < 0) {
        sceAudiocodecReleaseEDRAM(c->ctx);
        c->edram = 0;
        return rc;
    }
    c->inited = 1;
    c->stage = 0;
    return 0;
}

int mp3c_reset(Mp3Codec *c) {
    return sceAudiocodecInit(c->ctx, PSP_CODEC_MP3);
}

int mp3c_decode(Mp3Codec *c, const uint8_t *frame, int bytes) {
    if (!c->inited || bytes <= 0 || bytes > (int)sizeof(c->in)) {
        return -1;
    }
    // The ME reads the input and writes the output by DMA: input written back from the
    // cache, output lines dropped so a later eviction cannot overwrite decoded samples.
    memcpy(c->in, frame, (size_t)bytes);
    sceKernelDcacheWritebackRange(c->in, ((unsigned)bytes + 63u) & ~63u);
    sceKernelDcacheWritebackInvalidateRange(c->out, sizeof(c->out));
    c->ctx[6] = (unsigned long)c->in;
    c->ctx[7] = (unsigned long)bytes;
    c->ctx[8] = (unsigned long)c->out;
    c->ctx[9] = sizeof(c->out);
    c->ctx[10] = (unsigned long)bytes;
    const int rc = sceAudiocodecDecode(c->ctx, PSP_CODEC_MP3);
    sceKernelDcacheInvalidateRange(c->out, sizeof(c->out));
    return rc < 0 ? rc : MP3_SPF;
}

void mp3c_close(Mp3Codec *c) {
    if (c->edram) {
        sceAudiocodecReleaseEDRAM(c->ctx);
    }
    c->edram = c->inited = 0;
}

// ---- RawStream ------------------------------------------------------------------------------

void raw_init(RawStream *s, Mp3Codec *c, const uint8_t *data, const Mp3Index *ix, int prime) {
    memset(s, 0, sizeof(*s));
    s->c = c;
    s->data = data;
    s->ix = ix;
    s->prime = prime;
}

static int raw_decode(RawStream *s, int f) {
    const int rc = mp3c_decode(s->c, s->data + s->ix->offset[f], s->ix->size[f]);
    if (rc < 0) {
        if (s->decode_errors++ == 0) {
            s->first_error = rc;
        }
        memset(s->c->out, 0, sizeof(s->c->out));
    }
    return rc;
}

int raw_seek(RawStream *s, int64_t target) {
    const uint64_t t0 = now_us();
    const SeekPlan p = seek_plan(target, MP3_SPF, s->prime);
    if (p.frame >= s->ix->count) {
        s->ended = 1;
        return -1;
    }
    if (s->reset_on_seek) {
        mp3c_reset(s->c);
    }
    for (int f = p.prime_from; f < p.frame; f++) {
        raw_decode(s, f);
    }
    raw_decode(s, p.frame);
    s->next_frame = p.frame + 1;
    s->pcm_len = MP3_SPF;
    s->pcm_pos = p.skip;
    s->pos = target;
    s->ended = 0;
    const uint32_t us = (uint32_t)(now_us() - t0);
    if (us > s->max_seek_us) {
        s->max_seek_us = us;
    }
    return 0;
}

int raw_read(RawStream *s, int16_t *dst, int frames) {
    int done = 0;
    while (done < frames) {
        if (s->loop_end > 0 && s->pos >= s->loop_end) {
            s->seeks++;
            if (raw_seek(s, s->loop_start) != 0) {
                break;
            }
        }
        if (s->pcm_pos >= s->pcm_len) {
            if (s->next_frame >= s->ix->count) {
                s->ended = 1;
                break;
            }
            raw_decode(s, s->next_frame++);
            s->pcm_len = MP3_SPF;
            s->pcm_pos = 0;
        }
        int n = frames - done;
        if (n > s->pcm_len - s->pcm_pos) {
            n = s->pcm_len - s->pcm_pos;
        }
        if (s->loop_end > 0 && n > s->loop_end - s->pos) {
            n = (int)(s->loop_end - s->pos);
        }
        memcpy(dst + 2 * done, s->c->out + 2 * s->pcm_pos, (size_t)n * 4);
        s->pcm_pos += n;
        s->pos += n;
        done += n;
    }
    return done;
}

// ---- sceMp3 -----------------------------------------------------------------------------------

static int mp3lib_feed(Mp3Lib *m) {
    SceUChar8 *dst = NULL;
    SceInt32 towrite = 0, srcpos = 0;
    const int rc = sceMp3GetInfoToAddStreamData(m->handle, &dst, &towrite, &srcpos);
    if (rc < 0) {
        return rc;
    }
    int n = 0;
    if (srcpos >= 0 && (uint32_t)srcpos < m->size && towrite > 0) {
        n = towrite;
        if ((uint32_t)srcpos + (uint32_t)n > m->size) {
            n = (int)(m->size - (uint32_t)srcpos);
        }
        memcpy(dst, m->data + srcpos, (size_t)n);
        sceKernelDcacheWritebackRange(dst, ((unsigned)n + 63u) & ~63u);
    }
    m->feeds++;
    return sceMp3NotifyAddStreamData(m->handle, n);
}

int mp3lib_open(Mp3Lib *m, const uint8_t *data, uint32_t size, uint32_t start, uint32_t end, int loops) {
    m->data = data;
    m->size = size;
    m->feeds = 0;
    m->first_error = 0;
    memset(&m->arg, 0, sizeof(m->arg));
    m->arg.mp3StreamStart = start;
    m->arg.mp3StreamEnd = end;
    m->arg.mp3Buf = m->buf;
    m->arg.mp3BufSize = sizeof(m->buf);
    m->arg.pcmBuf = (SceUChar8 *)m->pcm;
    m->arg.pcmBufSize = sizeof(m->pcm);
    m->handle = sceMp3ReserveMp3Handle(&m->arg);
    if (m->handle < 0) {
        return m->handle;
    }
    int rc = mp3lib_feed(m);
    if (rc >= 0) {
        rc = sceMp3Init(m->handle);
    }
    if (rc >= 0) {
        rc = sceMp3SetLoopNum(m->handle, loops);
    }
    if (rc < 0) {
        sceMp3ReleaseMp3Handle(m->handle);
        m->handle = -1;
        return rc;
    }
    return m->handle;
}

int mp3lib_decode(Mp3Lib *m, int16_t **pcm) {
    if (sceMp3CheckStreamDataNeeded(m->handle) > 0) {
        const int rc = mp3lib_feed(m);
        if (rc < 0) {
            if (!m->first_error) {
                m->first_error = rc;
            }
            return rc;
        }
    }
    SceShort16 *out = NULL;
    const int bytes = sceMp3Decode(m->handle, &out);
    if (bytes < 0) {
        if (!m->first_error) {
            m->first_error = bytes;
        }
        return bytes;
    }
    *pcm = (int16_t *)out;
    return bytes / 4;
}

void mp3lib_close(Mp3Lib *m) {
    if (m->handle >= 0) {
        sceMp3ReleaseMp3Handle(m->handle);
        m->handle = -1;
    }
}
