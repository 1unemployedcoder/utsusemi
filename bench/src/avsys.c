// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "avsys.h"

#include <stdio.h>
#include <string.h>

#include <pspaudio.h>
#include <pspkernel.h>
#include <pspsascore.h>
#include <psputility.h>

#include "bench.h"

#define SCE_KERNEL_ERROR_EXCLUSIVE_LOAD   0x80020139u
#define SCE_UTILITY_MODULE_ALREADY_LOADED 0x80111102u

int av_load_module(int id, const char *name) {
    const int rc = sceUtilityLoadModule(id);
    char k[48];
    snprintf(k, sizeof(k), "load_%s_rc", name);
    res_hex(k, (uint32_t)rc);
    if (rc >= 0 || (uint32_t)rc == SCE_KERNEL_ERROR_EXCLUSIVE_LOAD ||
        (uint32_t)rc == SCE_UTILITY_MODULE_ALREADY_LOADED) {
        return 0;
    }
    return rc;
}

// ---- SAS ---------------------------------------------------------------------------------

static SceSasCore g_core __attribute__((aligned(64)));

int avsas_init(int grain) {
    return __sceSasInit(&g_core, grain, PSP_SAS_VOICES_MAX, PSP_SAS_OUTPUTMODE_STEREO, PSP_SAS_SAMPLE_RATE);
}

int avsas_voice(int voice, const uint8_t *adpcm, int bytes, int loop, int vol) {
    sceKernelDcacheWritebackRange(adpcm, ((unsigned)bytes + 63u) & ~63u);
    int rc = __sceSasSetVoice(&g_core, voice, (void *)adpcm, bytes, loop);
    if (rc < 0) {
        return rc;
    }
    rc = __sceSasSetPitch(&g_core, voice, PSP_SAS_PITCH_BASE);
    if (rc >= 0) {
        rc = __sceSasSetVolume(&g_core, voice, vol, vol, 0, 0);
    }
    if (rc >= 0) {
        rc = __sceSasSetADSRmode(&g_core, voice, PSP_SAS_ADSR_EVERYTHING, PSP_SAS_ADSR_CURVE_MODE_LINEAR_INCREASE,
                                 PSP_SAS_ADSR_CURVE_MODE_LINEAR_DECREASE, PSP_SAS_ADSR_CURVE_MODE_LINEAR_INCREASE,
                                 PSP_SAS_ADSR_CURVE_MODE_LINEAR_DECREASE);
    }
    if (rc >= 0) {
        rc = __sceSasSetADSR(&g_core, voice, PSP_SAS_ADSR_EVERYTHING, PSP_SAS_ENVELOPE_HEIGHT_MAX, 0, 0, 0x00100000);
    }
    return rc;
}

int avsas_key_on(int voice) {
    return __sceSasSetKeyOn(&g_core, voice);
}

int avsas_key_off(int voice) {
    return __sceSasSetKeyOff(&g_core, voice);
}

int avsas_mix(int16_t *out) {
    const int rc = __sceSasCore(&g_core, out);
    return rc;
}

int avsas_mix_into(int16_t *inout) {
    return __sceSasCoreWithMix(&g_core, inout, PSP_SAS_VOLUME_MAX, PSP_SAS_VOLUME_MAX);
}

uint32_t avsas_end_flags(void) {
    return __sceSasGetEndFlag(&g_core);
}

int avsas_envelope(int voice) {
    return __sceSasGetEnvelopeHeight(&g_core, voice);
}

// ---- CPU load ------------------------------------------------------------------------------

static volatile uint32_t g_idle_count;
static volatile int g_idle_run;
static SceUID g_idle_thread = -1;

static int idle_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    for (;;) {
        sceKernelSleepThread();
        while (g_idle_run) {
            g_idle_count++;
        }
    }
    return 0;
}

void cpuload_init(void) {
    if (g_idle_thread >= 0) {
        return;
    }
    // 0x6F is the lowest user priority: the counter only runs when nothing else can.
    g_idle_thread = sceKernelCreateThread("bench_idle", idle_thread, 0x6F, 0x1000, PSP_THREAD_ATTR_USER, NULL);
    if (g_idle_thread >= 0) {
        sceKernelStartThread(g_idle_thread, 0, NULL);
    }
}

uint64_t cpuload_measure(int ms) {
    if (g_idle_thread < 0) {
        return 0;
    }
    const uint32_t c0 = g_idle_count;
    const uint64_t t0 = now_us();
    g_idle_run = 1;
    sceKernelWakeupThread(g_idle_thread);
    sceKernelDelayThread((SceUInt)ms * 1000);
    g_idle_run = 0;
    const uint64_t us = now_us() - t0;
    const uint32_t c1 = g_idle_count;
    return us ? (uint64_t)(c1 - c0) * 1000000ull / us : 0;
}

// ---- audio output ---------------------------------------------------------------------------

int aout_open(AudioOut *o, int src, int grain) {
    memset(o, 0, sizeof(*o));
    o->src = src;
    o->grain = grain;
    int rc;
    if (src) {
        rc = sceAudioSRCChReserve(grain, 44100, 2);
    } else {
        rc = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, grain, PSP_AUDIO_FORMAT_STEREO);
        o->ch = rc;
    }
    o->ok = rc >= 0;
    return rc;
}

int aout_write(AudioOut *o, const int16_t *buf) {
    if (!o->ok) {
        return -1;
    }
    const uint64_t t = now_us();
    if (o->outputs > 0) {
        const uint32_t gap = (uint32_t)(t - o->last_return_us);
        if (gap > o->max_gap_us) {
            o->max_gap_us = gap;
        }
        if ((uint64_t)gap * 44100ull > (uint64_t)o->grain * 1000000ull) {
            o->late++;
        }
        if (!o->src && sceAudioGetChannelRestLen(o->ch) == 0) {
            o->underruns++;
        }
    }
    const int rc = o->src
                       ? sceAudioSRCOutputBlocking(PSP_AUDIO_VOLUME_MAX, (void *)buf)
                       : sceAudioOutputPannedBlocking(o->ch, PSP_AUDIO_VOLUME_MAX, PSP_AUDIO_VOLUME_MAX, (void *)buf);
    o->last_return_us = now_us();
    if (rc < 0) {
        if (!o->first_error) {
            o->first_error = rc;
        }
        return rc;
    }
    o->submitted += (uint32_t)o->grain;
    o->outputs++;
    return rc;
}

int64_t aout_played(const AudioOut *o) {
    if (!o->ok || o->src) {
        return o->submitted;
    }
    const int rest = sceAudioGetChannelRestLen(o->ch);
    return (int64_t)o->submitted - (rest > 0 ? rest : 0);
}

void aout_close(AudioOut *o) {
    if (!o->ok) {
        return;
    }
    // Release fails while the last buffer still plays; give it up to 2 s.
    for (int i = 0; i < 2000; i++) {
        if ((o->src ? sceAudioSRCChRelease() : sceAudioChRelease(o->ch)) >= 0) {
            break;
        }
        sceKernelDelayThread(1000);
    }
    o->ok = 0;
}
