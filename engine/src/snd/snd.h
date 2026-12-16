// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK headers (BSD: pspsascore.h, pspaudiocodec.h, pspaudio.h) for the firmware's ranges;
// one MP3 frame is 1152 samples per channel (ISO/IEC 11172-3, Layer III).
// The single owner of the audio firmware (ADR-0008, ADR-0027; style.md C-MOD-2): the SRC output channel
// the mixer plays its grains on, the sceAudiocodec MP3 decoders the streams decode on, and the SAS core
// that plays the clips. snd knows nothing of streams, clips or ramps (that is `audio`): it opens what the
// firmware needs at boot, re-creates it after a resume, and keeps every buffer it hands to the firmware
// coherent by construction (C-MEM-2, INV-GPU-4): what a device reads is written back here, what it wrote is
// invalidated here. Two implementations behind this header: snd/psp/ (the firmware) and snd/host/ (macOS:
// null audio with switches and records for the host tests, snd/host/snd_host.h); snd.c is the logic both
// share.

#ifndef US_SND_H
#define US_SND_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

// A SAS voice's full volume, per side (PSPSDK PSP_SAS_VOLUME_MAX; snd/psp/ asserts the equality).
#define US_SND_VOLUME_MAX 0x1000u

// The full height of a SAS voice's ADSR envelope (PSPSDK PSP_SAS_ENVELOPE_HEIGHT_MAX).
#define US_SND_ENVELOPE_MAX 0x40000000u

// The samples per channel one MP3 frame decodes to.
#define US_SND_MP3_SAMPLES 1152u

// What one decode writes: US_SND_MP3_SAMPLES stereo 16-bit samples, the codec context's output size; a whole
// number of DMA granules, so consecutive frames stay on granules.
#define US_SND_MP3_PCM_BYTES 0x1200u

// ---- boot and resume -------------------------------------------------------------------------------

// Starts the audio firmware at boot: loads the avcodec and sascore modules (sys), takes the SAS core and
// one codec context per stream decoder (spec/modules.toml runtime.audio.params.stream_decoders_max) from
// `arena` (snd's, of runtime.snd.ram_bytes), initialises the SAS core (runtime.snd.params.sas_voices voices,
// the mixer's grain and rate of runtime.audio.params), opens every MP3 decoder and reserves the SRC output
// channel for stereo grains of the mixer's grain. Errors: US_E_MODULE_LOAD, US_E_MEM_BUDGET or
// US_E_MEM_SEALED (the arena), US_E_CODEC_INIT (the firmware refused a decoder, the SAS core or the
// channel; raw code kept, us_snd_last_firmware_code). All fatal at boot. Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_snd_init(us_mem_arena_t *arena);

// Re-creates what a sleep invalidated (ADR-0027, audio.md section 8): closes and reopens every MP3 decoder
// and re-initialises the SAS core (every voice silent and free again). The SRC channel survives a sleep
// (Stage 0) and stays. Errors: US_E_CODEC_INIT (raw code kept). Resume, main, while the audio thread is
// stopped.
US_THREADS(main)
US_MUST_CHECK us_err_t us_snd_resume(void);

// Ends what us_snd_init started, for a program that unloads itself instead of exiting (the Check 3 program's link
// run, which PSPLink's `ld` started: the runtime leaves by us_sys_exit, which ends everything, and never calls it):
// every decoder's Media Engine memory given back and the SRC channel released, so that the next program finds them
// free. The channel refuses while its last grain still plays: asked again every millisecond for up to two grains.
// Only what is held is released: after a failed boot, or a second time, it asks the firmware nothing more. The
// mixer's thread must have returned (us_audio_halted). Errors: US_E_CODEC_INIT when the channel stays held (raw
// code kept); the decoders are released either way. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_snd_term(void);

// The raw result of the last firmware call snd judged a failure (0 when none): logged next to our code,
// never shown alone (system.md section 6). The latest of any thread's failures. Any thread.
US_THREADS(any)
int32_t us_snd_last_firmware_code(void);

// ---- the SRC output channel ------------------------------------------------------------------------

// Plays one grain: the mixer's grain of stereo 16-bit samples at `offset` (a multiple of US_DMA_ALIGN) in
// `buf`. Writes the range back first (the audio hardware reads it by DMA), then blocks until the channel
// takes it, which is when the grain before it has been consumed. Errors: US_E_AUDIO_DECODE (the firmware
// refused the grain; raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_out_write(const us_dma_buf_t *buf, uint32_t offset);

// ---- MP3 decoders (sceAudiocodec, one per stream decoder) ------------------------------------------

// Resets decoder `decoder` (below runtime.audio.params.stream_decoders_max) to the state a freshly opened one
// has, before a stream starts or seeks on it. Errors: US_E_AUDIO_DECODE (raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_mp3_reset(uint32_t decoder);

// Decodes the MP3 frame of `bytes` bytes at `offset` in `in` on decoder `decoder` into the
// US_SND_MP3_PCM_BYTES at `pcm_offset` (a multiple of US_DMA_ALIGN) of `pcm`. The frame's granules are
// written back before (the Media Engine reads them by DMA; what shares those granules is written back too,
// harmlessly), and the PCM range is invalidated after, so the CPU reads what the decoder wrote. The CPU
// must not write that PCM range (a dirty line could be written back over the decoder's samples): it only
// reads it after this call. Decoding starts from a stream's first frame or after a reset: a frame may need
// the frames before it (the bit reservoir). Errors: US_E_AUDIO_DECODE (raw code kept); the PCM range is
// invalidated either way. Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_mp3_decode(uint32_t decoder, const us_dma_buf_t *in, uint32_t offset, uint32_t bytes,
                                         const us_dma_buf_t *pcm, uint32_t pcm_offset);

// ---- the SAS core ----------------------------------------------------------------------------------

// How a voice starts.
typedef struct us_snd_voice_t {
    us_dma_buf_t adpcm;      // the clip's buffer; its VAG blocks start at its first byte
    uint32_t bytes;          // the blocks' length: whole ADPCM blocks (formats asset.clip), within `adpcm`
    bool loop;               // follow the clip's loop flags (a looping clip, audio.md section 4)
    uint32_t left;           // the left side's volume, 0..US_SND_VOLUME_MAX
    uint32_t right;          // the right side's volume, 0..US_SND_VOLUME_MAX
    uint32_t attack_samples; // 0: full height at once; else a linear rise over this many samples (audio.md 6)
} us_snd_voice_t;

// Starts SAS voice `voice` (below runtime.snd.params.sas_voices) playing `v` from its first block at unity
// pitch: writes the blocks back (the SAS reads them by DMA, audio.md section 5), sets the voice, its
// volume, a linear envelope that rises over `v->attack_samples`, holds at full height and falls at once on a
// key-off, and keys it on; it sounds from the next us_snd_sas_mix. The voice's buffer must stay unchanged
// while it plays. Errors: US_E_AUDIO_DECODE (the firmware refused a call; raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_voice_start(uint32_t voice, const us_snd_voice_t *v);

// Sets a playing voice's volume per side (0..US_SND_VOLUME_MAX); it applies from the next us_snd_sas_mix.
// Errors: US_E_AUDIO_DECODE (raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_voice_volume(uint32_t voice, uint32_t left, uint32_t right);

// Keys voice `voice` off: its envelope falls linearly from where it is to silence over `release_samples`
// samples (0: at once), the fade-out of audio.md section 6, and the voice ends there. Errors:
// US_E_AUDIO_DECODE (raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_voice_stop(uint32_t voice, uint32_t release_samples);

// Bit v set: voice v has ended (its clip ran out, or its release reached silence). The firmware refreshes
// the flags in us_snd_sas_mix. Audio.
US_THREADS(audio)
uint32_t us_snd_voice_ended(void);

// The envelope height of voice `voice` into `*height` (0..US_SND_ENVELOPE_MAX), as of the last
// us_snd_sas_mix. Errors: US_E_AUDIO_DECODE (raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_voice_envelope(uint32_t voice, uint32_t *height);

// The per-grain call: adds every playing voice to the grain of stereo 16-bit samples at `offset` (a multiple
// of US_DMA_ALIGN) in `buf`, the mixer's streams already in it (__sceSasCoreWithMix), and advances the voices
// by one grain. The grain is written back first, so a SAS that reads it by DMA sees the streams; afterwards
// it goes to us_snd_out_write, and the CPU writes the whole grain anew before the next call (a CPU read
// would need the range written back and invalidated). Errors: US_E_AUDIO_DECODE (raw code kept). Audio.
US_THREADS(audio)
US_MUST_CHECK us_err_t us_snd_sas_mix(const us_dma_buf_t *buf, uint32_t offset);

#endif // US_SND_H
