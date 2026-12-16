// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// snd's private seam between the logic both platforms share (snd.c) and the platform itself: every
// function here is implemented twice, by snd/psp/snd_psp.c on the firmware (one firmware call each) and by
// snd/host/snd_host.c on macOS. Results are the firmware's raw codes (negative: an error); snd.c turns them
// into us_err_t and keeps the last failing one. Not a public header: only snd includes it.

#ifndef US_SND_PORT_H
#define US_SND_PORT_H

#include "snd/snd.h"

// ---- the SRC channel -------------------------------------------------------------------------------

// Reserves the SRC channel for stereo buffers of `grain` samples at `rate_hz`; its result code.
US_THREADS(main)
int32_t us_snd_port_src_reserve(uint32_t grain, uint32_t rate_hz);

// Releases the SRC channel; its result code (the firmware refuses while the channel still plays a buffer).
US_THREADS(main)
int32_t us_snd_port_src_release(void);

// Outputs one stereo buffer at full channel volume, blocking until the channel takes it; its result code.
US_THREADS(audio)
int32_t us_snd_port_src_output(const void *pcm);

// ---- sceAudiocodec MP3 (ctx: a zeroed, granule-aligned context of runtime.snd.params.mp3_context_bytes) -

// Asks the codec what an MP3 context needs; its result code.
US_THREADS(main)
int32_t us_snd_port_mp3_need_mem(void *ctx);

// Takes the context's Media Engine memory; its result code.
US_THREADS(main)
int32_t us_snd_port_mp3_edram_get(void *ctx);

// Initialises the MP3 decoder of the context (again: resets it); its result code.
US_THREADS(main, audio)
int32_t us_snd_port_mp3_init(void *ctx);

// Gives the context's Media Engine memory back; its result code.
US_THREADS(main)
int32_t us_snd_port_mp3_edram_release(void *ctx);

// Decodes the frame of `bytes` at `frame` into the US_SND_MP3_PCM_BYTES at `pcm`; its result code.
US_THREADS(audio)
int32_t us_snd_port_mp3_decode(void *ctx, const void *frame, uint32_t bytes, void *pcm);

// ---- the SAS core (core: a zeroed, granule-aligned region of runtime.snd.params.sas_core_bytes) ------

// Initialises the core for `voices` voices, stereo grains of `grain` samples at `rate_hz`; its result code.
US_THREADS(main)
int32_t us_snd_port_sas_init(void *core, uint32_t grain, uint32_t voices, uint32_t rate_hz);

// Sets the ADPCM blocks a voice plays (`loop`: follow their loop flags); its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_voice(void *core, uint32_t voice, const void *adpcm, uint32_t bytes, bool loop);

// Sets a voice's pitch to unity (the clip's own rate); its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_pitch(void *core, uint32_t voice);

// Sets a voice's dry volume per side (the effect sends stay 0); its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_volume(void *core, uint32_t voice, uint32_t left, uint32_t right);

// Makes every phase of a voice's envelope linear: attack and sustain rising, decay and release falling; its
// result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_linear(void *core, uint32_t voice);

// Sets all four envelope rates of a voice (decay and sustain 0: the envelope holds after its attack); its
// result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_rates(void *core, uint32_t voice, uint32_t attack, uint32_t release);

// Sets only a voice's release rate; its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_set_release(void *core, uint32_t voice, uint32_t release);

// Keys a voice on (its attack starts); its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_key_on(void *core, uint32_t voice);

// Keys a voice off (its release starts); its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_key_off(void *core, uint32_t voice);

// The voices' end flags (bit v: voice v has ended).
US_THREADS(audio)
uint32_t us_snd_port_sas_end_flags(void *core);

// A voice's envelope height (negative: an error code).
US_THREADS(audio)
int32_t us_snd_port_sas_envelope(void *core, uint32_t voice);

// Adds the voices to the stereo grain at `pcm` at full volume and advances them; its result code.
US_THREADS(audio)
int32_t us_snd_port_sas_mix(void *core, void *pcm);

#endif // US_SND_PORT_H
