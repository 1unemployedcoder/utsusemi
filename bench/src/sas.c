// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Background sceSasCore mix for "with SAS" runs: 8 looping low-level ADPCM (VAG) voices
// mixed by the Media Engine and played through an audio channel, so the GE shares the
// bus with audio the way the engine will. Each grain is counted so a result can prove
// the mixer really ran during a measurement.
#include <string.h>

#include <pspaudio.h>
#include <pspkernel.h>
#include <pspsascore.h>
#include <psputility.h>

#include "bench.h"

#define SAS_GRAIN  256
#define SAS_VOICES 8
#define VAG_BLOCKS 512 // 512 * 28 samples = 0.33 s loop

static SceSasCore g_sas __attribute__((aligned(64)));
static short g_out[2][SAS_GRAIN * 2] __attribute__((aligned(64)));
static uint8_t g_vag[VAG_BLOCKS * 16] __attribute__((aligned(64)));
static volatile int g_run;
static void sas_stop(void);
static volatile uint32_t g_grains;
static int g_ready;

static int sas_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    const int ch = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, SAS_GRAIN, PSP_AUDIO_FORMAT_STEREO);
    int buf = 0;
    for (;;) {
        if (!g_run || ch < 0) {
            sceKernelDelayThread(2000);
            continue;
        }
        short *out = g_out[buf];
        buf ^= 1;
        __sceSasCore(&g_sas, out);
        g_grains++;
        sceAudioOutputPannedBlocking(ch, PSP_AUDIO_VOLUME_MAX, PSP_AUDIO_VOLUME_MAX, out);
    }
    return 0;
}

void sas_init(void) {
    res_prefix("sas.");
    const int r1 = sceUtilityLoadModule(PSP_MODULE_AV_AVCODEC);
    const int r2 = sceUtilityLoadModule(PSP_MODULE_AV_SASCORE);
    res_hex("load_avcodec_rc", (uint32_t)r1);
    res_hex("load_sascore_rc", (uint32_t)r2);
    gen_vag_low(g_vag, VAG_BLOCKS, 0x5A5A1234u);
    sceKernelDcacheWritebackRange(g_vag, sizeof(g_vag));
    const int ri = __sceSasInit(&g_sas, SAS_GRAIN, 32, PSP_SAS_OUTPUTMODE_STEREO, 44100);
    res_hex("init_rc", (uint32_t)ri);
    int voice_err = 0;
    for (int v = 0; v < SAS_VOICES; v++) {
        int rc = __sceSasSetVoice(&g_sas, v, g_vag, (int)sizeof(g_vag), 1);
        rc |= __sceSasSetPitch(&g_sas, v, PSP_SAS_PITCH_BASE);
        rc |= __sceSasSetVolume(&g_sas, v, 0x400, 0x400, 0, 0);
        rc |= __sceSasSetADSR(&g_sas, v, PSP_SAS_ADSR_EVERYTHING, 0x40000000, 0, 0x7FFFFFFF, 0);
        rc |= __sceSasSetKeyOn(&g_sas, v);
        voice_err |= rc;
    }
    res_hex("voice_rc_or", (uint32_t)voice_err);
    const SceUID th = sceKernelCreateThread("bench_sas", sas_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    res_hex("thread_rc", (uint32_t)th);
    if (th >= 0) {
        sceKernelStartThread(th, 0, NULL);
    }
    g_ready = ri == 0 && th >= 0;
    res_int("ready", g_ready);
    exit_on_finish(sas_stop);
}

static void sas_stop(void) {
    g_run = 0;
}

void sas_set_running(int on) {
    if (!g_ready) {
        return;
    }
    g_run = on;
    // Let the mixer settle into its steady rhythm before anything is timed.
    sceKernelDelayThread(on ? 60 * 1000 : 20 * 1000);
}

uint32_t sas_grains(void) {
    return g_grains;
}
