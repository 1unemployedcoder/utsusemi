// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK headers (BSD: pspaudio.h, pspaudiocodec.h, pspsascore.h); the MP3 codec's context
// words (6 the frame's address, 7 and 10 its bytes, 8 the output's address, 9 the output's bytes) from the
// MP3 codec's facts (provenance.md PF-12); the SAS core in stereo output mode and the voices'
// dry volume with zero effect sends, as bench/src/avsys.c sets them (own; P-3 audit: clean).
// snd on the firmware (snd_port.h): one firmware call per function, our types in and the raw result out.

#include <pspaudio.h>
#include <pspaudiocodec.h>
#include <pspsascore.h>

#include "gen/us_budget.h"
#include "snd/snd_port.h"

// The firmware's values snd.h and the manifest restate.
_Static_assert(sizeof(SceSasCore) == US_BUDGET_SND_SAS_CORE_BYTES, "snd takes the SAS state from its arena");
_Static_assert(US_SND_VOLUME_MAX == PSP_SAS_VOLUME_MAX, "snd.h's full volume is the SAS's");
_Static_assert(US_SND_ENVELOPE_MAX == PSP_SAS_ENVELOPE_HEIGHT_MAX, "snd.h's envelope height is the SAS's");
_Static_assert(US_BUDGET_AUDIO_MIX_RATE_HZ == PSP_SAS_SAMPLE_RATE, "the SAS mixes at one rate only");
_Static_assert(US_BUDGET_SND_SAS_VOICES <= PSP_SAS_VOICES_MAX, "the SAS core has at most this many voices");

// The words of an MP3 context the CPU fills before each decode.
enum {
    CTX_FRAME = 6,       // the frame's address
    CTX_FRAME_BYTES = 7, // the frame's length in bytes
    CTX_PCM = 8,         // the output's address
    CTX_PCM_BYTES = 9,   // the output's length in bytes
    CTX_FRAME_SIZE = 10, // the frame's length again
};

// The SRC channel's channel count: stereo.
#define SRC_STEREO 2

int32_t us_snd_port_src_reserve(uint32_t grain, uint32_t rate_hz) {
    return sceAudioSRCChReserve((int)grain, (int)rate_hz, SRC_STEREO);
}

int32_t us_snd_port_src_release(void) {
    return sceAudioSRCChRelease();
}

int32_t us_snd_port_src_output(const void *pcm) {
    // the firmware's prototype takes a mutable buffer; it only reads it
    return sceAudioSRCOutputBlocking(PSP_AUDIO_VOLUME_MAX, (void *)pcm);
}

int32_t us_snd_port_mp3_need_mem(void *ctx) {
    return sceAudiocodecCheckNeedMem(ctx, PSP_CODEC_MP3);
}

int32_t us_snd_port_mp3_edram_get(void *ctx) {
    return sceAudiocodecGetEDRAM(ctx, PSP_CODEC_MP3);
}

int32_t us_snd_port_mp3_init(void *ctx) {
    return sceAudiocodecInit(ctx, PSP_CODEC_MP3);
}

int32_t us_snd_port_mp3_edram_release(void *ctx) {
    return sceAudiocodecReleaseEDRAM(ctx);
}

int32_t us_snd_port_mp3_decode(void *ctx, const void *frame, uint32_t bytes, void *pcm) {
    // the codec's prototypes take the context as unsigned long words, the width of uint32_t on psp-gcc
    unsigned long *w = ctx;
    w[CTX_FRAME] = (unsigned long)(uintptr_t)frame;
    w[CTX_FRAME_BYTES] = bytes;
    w[CTX_PCM] = (unsigned long)(uintptr_t)pcm;
    w[CTX_PCM_BYTES] = US_SND_MP3_PCM_BYTES;
    w[CTX_FRAME_SIZE] = bytes;
    return sceAudiocodecDecode(w, PSP_CODEC_MP3);
}

int32_t us_snd_port_sas_init(void *core, uint32_t grain, uint32_t voices, uint32_t rate_hz) {
    return __sceSasInit(core, (int)grain, (int)voices, PSP_SAS_OUTPUTMODE_STEREO, (int)rate_hz);
}

int32_t us_snd_port_sas_set_voice(void *core, uint32_t voice, const void *adpcm, uint32_t bytes, bool loop) {
    // the firmware's prototype takes a mutable buffer; the SAS only reads the blocks
    return __sceSasSetVoice(core, (int)voice, (void *)adpcm, (int)bytes, loop ? 1 : 0);
}

int32_t us_snd_port_sas_set_pitch(void *core, uint32_t voice) {
    return __sceSasSetPitch(core, (int)voice, PSP_SAS_PITCH_BASE);
}

int32_t us_snd_port_sas_set_volume(void *core, uint32_t voice, uint32_t left, uint32_t right) {
    return __sceSasSetVolume(core, (int)voice, (int)left, (int)right, 0, 0);
}

int32_t us_snd_port_sas_set_linear(void *core, uint32_t voice) {
    return __sceSasSetADSRmode(core, (int)voice, PSP_SAS_ADSR_EVERYTHING, PSP_SAS_ADSR_CURVE_MODE_LINEAR_INCREASE,
                               PSP_SAS_ADSR_CURVE_MODE_LINEAR_DECREASE, PSP_SAS_ADSR_CURVE_MODE_LINEAR_INCREASE,
                               PSP_SAS_ADSR_CURVE_MODE_LINEAR_DECREASE);
}

int32_t us_snd_port_sas_set_rates(void *core, uint32_t voice, uint32_t attack, uint32_t release) {
    return __sceSasSetADSR(core, (int)voice, PSP_SAS_ADSR_EVERYTHING, (int)attack, 0, 0, (int)release);
}

int32_t us_snd_port_sas_set_release(void *core, uint32_t voice, uint32_t release) {
    return __sceSasSetADSR(core, (int)voice, PSP_SAS_ADSR_RELEASE, 0, 0, 0, (int)release);
}

int32_t us_snd_port_sas_key_on(void *core, uint32_t voice) {
    return __sceSasSetKeyOn(core, (int)voice);
}

int32_t us_snd_port_sas_key_off(void *core, uint32_t voice) {
    return __sceSasSetKeyOff(core, (int)voice);
}

uint32_t us_snd_port_sas_end_flags(void *core) {
    return __sceSasGetEndFlag(core);
}

int32_t us_snd_port_sas_envelope(void *core, uint32_t voice) {
    return __sceSasGetEnvelopeHeight(core, (int)voice);
}

int32_t us_snd_port_sas_mix(void *core, void *pcm) {
    return __sceSasCoreWithMix(core, pcm, PSP_SAS_VOLUME_MAX, PSP_SAS_VOLUME_MAX);
}
