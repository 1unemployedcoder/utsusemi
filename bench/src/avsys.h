// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Shared PSP-side helpers of the A/V and system benches: AV module loading, the SAS mixer
// used for voice/SE, the idle-loop CPU load counter, and audio output channels with an
// underrun check and a played-sample clock.
#ifndef BENCH_AVSYS_H
#define BENCH_AVSYS_H

#include <stdint.h>

// sceUtilityLoadModule with the rc recorded as load_<name>_rc under the current prefix;
// "already loaded" counts as success. Returns 0 or the error.
int av_load_module(int id, const char *name);

// ---- SAS ---------------------------------------------------------------------------------
int avsas_init(int grain);
// loop: honour the VAG loop flags. vol: 0..0x1000 per side. Envelope: linear modes, instant
// attack, held at the maximum (decay and sustain rate 0), ~1024-sample release on key-off.
int avsas_voice(int voice, const uint8_t *adpcm, int bytes, int loop, int vol);
int avsas_key_on(int voice);
int avsas_key_off(int voice);
int avsas_mix(int16_t *out);        // __sceSasCore: one grain into out
int avsas_mix_into(int16_t *inout); // __sceSasCoreWithMix: adds the voices to inout
uint32_t avsas_end_flags(void);
int avsas_envelope(int voice);

// ---- CPU load: a lowest-priority thread counts while the measured work runs ------------
void cpuload_init(void);
// Runs the idle counter for ms milliseconds (the caller's thread sleeps) and returns the
// count per second.
uint64_t cpuload_measure(int ms);

// ---- audio output ---------------------------------------------------------------------------
// One output channel: either a normal sceAudio channel or the SRC channel (sceAudioSRC*),
// 44.1 kHz stereo, `grain` samples per buffer, double-buffered by the caller.
typedef struct {
    int src; // 1 = SRC channel
    int ch;  // normal channel number
    int grain;
    int ok;
    volatile uint32_t submitted; // samples handed to the hardware
    uint32_t underruns;          // normal channel: it had run dry (rest length 0) when the next buffer came
    uint32_t late;               // the caller took longer than one buffer between two writes
    uint32_t outputs;
    uint64_t last_return_us;
    uint32_t max_gap_us; // longest time between a write returning and the next write
    int first_error;
} AudioOut;
int aout_open(AudioOut *o, int src, int grain);
// Blocks until the buffer is accepted. A blocking write returns when the previous buffer
// has been consumed, so taking longer than one buffer before the next write leaves the
// channel dry ("late"); a normal channel also reports rest length 0 ("underruns"). The SRC
// channel has no rest-length query, so only "late" applies to it.
int aout_write(AudioOut *o, const int16_t *buf);
// Normal channel: samples actually played so far (submitted minus still queued).
int64_t aout_played(const AudioOut *o);
void aout_close(AudioOut *o);

#endif
