<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Audio: layout R, routing by use, loops, ramps, resume

Modules: runtime `audio` (mixer thread body), `snd` (platform); converter `ir.route`,
`psp.vag`, `psp.mp3`. ADRs: 0008, 0009, 0023, 0024, 0027.
Invariants: INV-AUD-1..6, INV-TIME-2, INV-TIME-5, INV-SYS-2 (`invariants.md`).

## 1. Measured basis (Stage 0)

| Fact | Value |
|---|---|
| sceMp3 cannot loop seamlessly | [r:audio:audio.mp3lib.loop_seamless=fail], gap [r:audio:audio.mp3lib.loop_longest_silent_run=1021] samples |
| Our MP3 frame decoding (sceAudiocodec) seeks sample-exactly with 2 [s:modules:runtime.audio.params.mp3_priming_frames=2] priming frames | [r:audio:audio.raw.seek_aligned=pass], [r:audio:audio.raw.k2.bit_exact=1], seam [r:audio:audio.raw.seam_clean=pass] |
| Decoder delay (LAME 576 [s:formats:asset.stream.lame_delay_samples=576] + ISO 529 [s:formats:asset.stream.decoder_delay_samples=529]) | [r:audio:audio.raw.delay_measured=1105] samples |
| 4 [r:check2:audio.codec.n4.opened=4] MP3 contexts decode concurrently, bit-exact | [r:check2:audio.codec.four_concurrent=1], round max [r:check2:audio.codec.n4.round_us_max=11751] µs |
| Contexts that open at all | [r:audio:audio.limits.audiocodec.contexts=29] (check2: [r:check2:audio.codec.max_open=32]) |
| Layout R CPU at 333 MHz [r:audio:clock.333.cpu_mhz=333] | [r:audio:audio.mix.r.333.load_permille=51] ‰, no underruns [r:audio:audio.mix.r.333.bgm.underruns=0], per-grain p99 [r:audio:audio.mix.r.333.proc_us.p99=5898] µs |
| SAS loops seamlessly; voice end flag reliable | [r:audio:audio.sas.loop_seamless=pass], [r:audio:audio.mix.r.333.voice_end_flag=pass] |
| Codec context is lost in sleep; re-init works | [r:check2:sys.sleep.audio.old_context_probe_rc=0x00000480], [r:check2:sys.sleep.audio.reinit_rc=0x00000000] |

Not measured: the listening questions (`audio.listen.*=no answer`) → Check 3 item 7; five or six
concurrent decoders → Check 3 item 10.

## 2. Layout R (ADR-0008)

One SRC output channel, 44 100 Hz [s:modules:runtime.audio.params.mix_rate_hz=44100] stereo, grain 1024 samples [s:modules:runtime.audio.params.grain_samples=1024] (23.2 ms [s:modules:runtime.audio.params.grain_ms=23.2]), thread `us_audio`
priority 0x12. Per grain: apply queued commands from main (SPSC ring); each active **stream**
(MP3 on `sceAudiocodec`) decodes into its PCM FIFO until it holds ≥ 1024 samples [s:modules:runtime.audio.params.grain_samples=1024] (the PCM range
is invalidated in the data cache before the CPU reads it, INV-GPU-4); mix streams in int32 with
per-sample linear gain ramps (Q15), saturate to int16; `__sceSasCoreWithMix` adds the SAS voices
(clips); output, and advance the **audio clock** by 1024 samples [s:modules:runtime.audio.params.grain_samples=1024]. Latency from an op to sound:
at most one grain of command pickup plus the output buffer (≈ 46 ms [s:modules:runtime.audio.params.command_latency_ms=46], two grains).

**Decoder limit.** 5 streams [s:modules:runtime.audio.params.stream_decoders_max=5] decode at once: Check 3 item 10 decoded five contexts round-robin bit-exact with every round within its bound, the slowest 8.813 ms [r:check3_20261209_222153:c3.item10.n5.round_us_max=8813] (and six, 10.529 ms [r:check3_20261209_222153:c3.item10.n6.round_us_max=10529]; branch 10A, ruling LR-179), above Stage 0's four [r:check2:audio.codec.four_concurrent=1]. The fifth costs the audio arena its ring and its PCM FIFO with its header slot, 221 184 bytes [d: 196 608 + 18 432 + 6 144, to the 4 KiB of `frame_index_mix_bytes`], and snd one codec context; the RAM budget's picture pool keeps 439 [s1:ir/timeline.json#preload.pool_blocks=439] blocks, four fewer, within the working set's margin (resources.md §4). The traces seemed to need more at one
moment (`21876f9818f94fac:0x13368`; protocol A F5, critic C-19): there the original plays the BGM and one short looping
sound layered on four channels of the third group, five loops at full volume with no fade tail among them, in normal play
and in skip mode alike (`ir.route`, ruling W4-R7). A short loop is a SAS clip (§3), so at most
3 [s1:ir/timeline.json#route.normal.peak.streams=3] streams decode at once in normal play and
3 [s1:ir/timeline.json#route.skip.peak.streams=3] in skip mode. The rules for any other moment:
- in skip mode fades are collapsed (script.md §7), so skip needs only the playing channels;
- in normal play, when a stream must start with the limit already decoding, the stream with the lowest current gain
  (ties: by family, music, then sound effects, then a movie's track, as `ir.mixer` orders them; then the lowest
  channel) stops at once — deterministic, logged; the converter fails the build where that stream
  is not a fade tail and lists every site where a tail stops (INV-AUD-3; none:
  0 [s1:ir/timeline.json#route.normal.degrade_stops=0]);
- Check 3 item 10 measured 5 and 6 concurrent decoders [s:tests:check3.item10.decoders_tried[0]=5] [s:tests:check3.item10.decoders_tried[1]=6]: both passed, so the limit is 5 [s:tests:check3.item10.decoders_tried[0]=5] (10A); the degrade rule stays as its guard and stops nothing at the one known moment.

SAS: 32 voices [s:modules:runtime.snd.params.sas_voices=32]; peak demand in the traces far below that (skeptic report H5; `ir.route`: 7 [s1:ir/timeline.json#route.normal.peak.sas_voices=7] in normal play). The audio thread never touches
files: it asks the loader for stream refills through its own SPSC request ring (§5).

All PCM in the package is 44.1 kHz [s:formats:meta.pcm_rate_hz=44100] (the converter resamples a sound at another rate, `psp.pcm`), so the runtime never resamples.

## 3. Routing by use (ADR-0023, adjudication H3d)

| Use (op) | Length | Format | Runtime path |
|---|---|---|---|
| `MUS_PLAY` (any of the 3 groups [s:modules:runtime.audio.params.music_groups=3]) | any, but a looping sound ≤ 20 s [s:modules:converter.psp.params.se_clip_max_s=20] (next row) | MP3 CBR 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128] stereo (mono where the channels are equal) | stream |
| `MUS_PLAY` looping | ≤ 20 s [s:modules:converter.psp.params.se_clip_max_s=20] (21 [s1:ir/timeline.json#route.music_loops_as_clips=21] sounds) | ADPCM, loop body resampled to a multiple of 28 samples [s:formats:asset.clip.adpcm_block_samples=28] (§4); one loop-pool buffer per asset, shared by every voice playing it (a reference count) | SAS clip (ruling W4-R7: the original layers short loops on several channels, which as streams would exceed the decoders) |
| `SE_PLAY` one-shot | ≤ 20 s [s:modules:converter.psp.params.se_clip_max_s=20] | VAG ADPCM 44.1 kHz [s:formats:meta.pcm_rate_hz=44100], mono where equal, stereo as two clips | SAS clip |
| `SE_PLAY` one-shot | > 20 s [s:modules:converter.psp.params.se_clip_max_s=20] (74 [s1:facts.json#jp.se_over_10_s=74] SEs over ten seconds, 24 [s1:facts.json#jp.se_over_30_s=24] over half a minute; longest 293.7 s [s1:jp/inventory/entries.csv#se.duration_s.max=293.7]) | MP3 | stream (counts against the limit) |
| `SE_PLAY` looping | ≤ 20 s [s:modules:converter.psp.params.se_clip_max_s=20] | ADPCM, loop body resampled to a multiple of 28 samples [s:formats:asset.clip.adpcm_block_samples=28] (§4) | SAS clip |
| `SE_PLAY` looping | > 20 s [s:modules:converter.psp.params.se_clip_max_s=20] | MP3 | stream, sample-exact loop |
| `VOICE_PLAY` | ≤ 62.8 s (longest voice [s1:jp/inventory/entries.csv#voice.duration_s.max=62.8]) | ADPCM 44.1 kHz [s:formats:meta.pcm_rate_hz=44100] mono (6 [s1:repro/a/budget.json#voices.stereo=6] stereo voices as two clips) | SAS clip (ADR-0009) |
| movie audio | movie length | MP3 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128] stereo | stream (the movie's; counts against the limit) |

The 20 s threshold [s:modules:converter.psp.params.se_clip_max_s=20] is a converter parameter. Every sound is measured for "channels equal"
(side ≤ −60 dB [s:modules:converter.psp.params.mono_side_db_max=-60]) before being stored mono.

## 4. Loops and seeking

- **Streams**: LAME has no switch that disables the padding bit, so CBR 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128] frames at
  44.1 kHz [s:formats:meta.pcm_rate_hz=44100] are 417 bytes [s:modules:converter.psp.params.mp3_frame_bytes=417], one more when the padding bit is set (the Stage 0 parser handles both, `tools/gen_media.py:163-167`).
  Every stream asset therefore carries a **frame index**: one byte offset per 32 frames [s:formats:asset.stream.index_every_frames=32] plus a
  padding bitset (`[asset.stream].index_offset`); a seek to frame k reads the group offset and adds
  the frames before k in the group. Loops lay the ring out in decode order — after the frame
  containing `loop_end` the feeder continues from frame `loop_start_frame − 2`; the decoder
  discards the 2 priming frames [s:modules:runtime.audio.params.mp3_priming_frames=2] and the samples before `loop_start` (decoder delay included).
  Sample-exact ([r:audio:audio.raw.k2.bit_exact=1]). Resume uses the same seek. A seek that starts a stream past its
  first frames (a load's position, a resume, a movie's track) resets the decoder first, and a reset decoder holds no
  bit reservoir: the PSP's decoder refuses a frame whose main data starts in frames it has not decoded since (Stage 0,
  `bench/src/codectest.c`; PPSSPP's decoder tolerates it), so its priming frames may fail. Such a failure is no
  decode error: they are decoded only to be dropped, and the target frame decodes exact after them (Stage 0's reset
  seek with priming errors ignored, [r:audio:audio.raw.k2_reset.mismatch=0]; T-HW-REG's `reg.mp3.seek`). Taken for
  errors, the two of them stopped the stream (§9): the fourth PSP run's loop-seam sample was silent.
- **SAS clips** (ADR-0024, adjudication H3e): SAS loops jump on 28-sample [s:formats:asset.clip.adpcm_block_samples=28] blocks; most looping SEs
  have other loop lengths (skeptic report H3e). The converter: (1) pads the intro with ≤ 27 [s:formats:asset.clip.lead_samples_max=27] (one ADPCM block less one sample)
  samples of silence so the loop start sits on a block boundary, (2) resamples the loop body to
  the nearest multiple of 28 samples [s:formats:asset.clip.adpcm_block_samples=28] (pitch error ≤ 14/L [s:formats:asset.clip.loop_error_samples_max=14]: half a block over the loop length L), (3) encodes the loop-start block
  against the loop end's decoded history until it is a fixed point (`converter/src/utsusemi/psp/vag.py`).
- `SE_WAIT` on a channel whose sound loops would wait forever in BGI; the converter makes it a
  conversion error with the site (none is expected; if one exists, it is resolved with the
  owner's evidence, not guessed).

## 5. Memory: rings, slots, capacity

- **Stream rings**: 192 KiB [s:modules:runtime.audio.params.stream_ring_bytes=196608] per stream (3 chunks [s:modules:runtime.audio.params.stream_ring_chunks=3] of 64 KiB [s:modules:runtime.io.params.chunk_bytes=65536] ≈ 12 s [s:modules:runtime.audio.params.stream_ring_s=12] at 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128]). When ≥ 64 KiB [s:modules:runtime.io.params.chunk_bytes=65536] is
  free, the audio thread posts a refill on its own request ring to the loader (highest loader
  class, deadline = time until the ring runs dry); the loader serves it between two chunk reads
  of anything else, so the worst wait is one chunk read (p99 random-read latency
  [r:bench:ms.333.rand.sync.lat_us.p99=33271] µs) against ≥ 8 s [s:modules:runtime.audio.params.ring_refill_below_s=8] of buffered audio
  (INV-TIME-2). An empty ring plays silence and counts `US_E_AUDIO_UNDERRUN`.
- **Clips**: a first-fit allocator over 8 MiB [s:modules:runtime.audio.params.clip_region_bytes=7995392] in 64-byte granules
  [s:modules:runtime.audio.params.clip_granule_bytes=64] (the lowest free run of granules that holds the clip), because clips end out of
  order (ruling W4-R19: on the game's whole plan no play finds its clip unloaded, where a buddy allocator needed a larger
  region and a ring did worse; ruling LR-161 raised it: at Check 3's card speed the preload plan loads a
  scene's voices further ahead, and the region must hold them with the clips loaded beside them, the most the plan's
  sessions hold at once in a first fit, to the next whole pool block); the main thread allocates a clip's buffer from its `PRELOAD` once the clip's header has
  landed (it names the region and the channels) and frees it once the mixer no longer reads it (no play of its buffer
  tag still posted or sounding), both in the order of the ops, so the first fit sees the sequence of allocations and frees
  `ir.mixer` simulated (`play`'s journal); a clip played again while an earlier play of it still sounds shares that
  play's buffer, its plays counted, and the buffer goes when the last one ends (a one-shot as a loop: ruling LR-97); a
  play whose clip is not resident is a residency stall, counted; a
  1 MiB [s:modules:runtime.audio.params.loop_pool_bytes=1048576] loop pool for looping clips, one buffer per asset shared by its plays, first fit in the same granules; and a **reserved replay slot** of
  1 583 424 B [s:modules:runtime.audio.params.replay_slot_bytes=1583424] (the longest voice, 62.8 s [s1:facts.json#jp.voice_longest_s=62.8] × 25 200 B/s [s:formats:asset.clip.adpcm_bytes_per_s=25200] ≈ 1.58 MB [s1:facts.json#jp.voice_longest_adpcm_mb=1.58];
  exactly its 2 770 922 samples [s1:facts.json#jp.voice_longest_samples=2770922] in whole ADPCM blocks, rounded up to the 64-byte DMA granule [s:modules:runtime.mem.params.dma_align_bytes=64] (C-MEM-2; a buffer of its own, outside the clip allocator);
  derived in `spec/modules.toml`, recomputed by data-check) for backlog voice replay, so a
  replay never evicts or delays a planned clip (critic SB-11). ADPCM buffers are 64-byte aligned [s:modules:runtime.mem.params.dma_align_bytes=64]
  and written back before `__sceSasSetVoice` (the SAS reads them by DMA).
- **Capacity check** (converter, `ir.route` + `ir.preload`): the clip allocator and the loop
  pool are simulated over every timeline with the preload plan; an allocation failure at any
  frame fails the build with the site. The replay slot needs no check (one voice at a time).

## 6. Volumes and ramps

- Streams: per-sample linear ramps in the mixer.
- SAS clips: fade-outs use the voice's ADSR release in linear-decrease mode with the rate
  computed for the fade duration (smooth per sample); a play's fade-in from silence uses the ADSR attack in
  linear-increase mode with the rate computed for its duration (smooth per sample, ending on time: ruling W4-R7), every
  fade-in alike: Check 3 item 7c played a fade-in in per-grain steps and on the attack, and the owner heard the attack
  smoother (ruling LR-148; 217 [s1:ir/timeline.json#route.normal.attack_fade_ins=217] fade-ins at
  44 [s1:ir/timeline.json#route.normal.attack_sites=44] sites in normal play); every other volume change, a rise from
  silence of a clip already playing among them (its envelope's attack ran at its key-on, ruling LR-13),
  steps once per grain by its own share of the change: by at most 1/64 of full scale per grain
  [s:modules:runtime.audio.params.sas_volume_step_den=64] where its time allows that, by more where it does not, so it
  ends on time, and an instant change applies at once, as the original's does (INV-AUD-6; ruling W4-R8: a stretched
  change would be a timing error too; 10 [s1:ir/timeline.json#route.normal.steep_ramps=10] steep ramps at
  2 [s1:ir/timeline.json#route.normal.steep_ramp_sites=2] sites and
  26 [s1:ir/timeline.json#route.normal.instant_changes=26] instant changes at
  7 [s1:ir/timeline.json#route.normal.instant_sites=7] sites in normal play, all on the short music loops of §3, the
  four layers of §2's site among them). Check 3 item 7c's volume drop, the four layers lowered at once, sounded "just
  quieter" to the owner: those steps stay (INV-AUD-6).
- Masters from the config: music, SE, voice; per-character voice mute (`VOICE_PLAY.character`).
- Pan: SAS left/right volumes.
- Skip mode collapses fades (script.md §7).

## 7. Voices, auto mode and backlog replay

- A line's voice starts in the grain after its `VOICE_PLAY` (≤ 23.2 ms [s:modules:runtime.audio.params.grain_ms=23.2]), before or with the
  MSG that shows the line (INV-AUD-5).
- **Voice end** for auto mode is computed: `start + clip duration` on the VM's virtual clock,
  from its op's virtual start (script.md §5, §6). The SAS end flag must agree within
  one grain; T-HW-REG checks it (INV-AUD-2). The host build uses the same computation, so traces
  match.
- **Backlog replay** plays the entry's voices, one at a time, in the replay slot on voice channel 0 [s:modules:runtime.audio.params.backlog_voice_channel=0] — the channel
  the line voices use (BGI plays line voices on voice channel 0 [s:modules:converter.bgi.params.line_voice_channel=0]) — so a replay stops whatever
  voice is playing, including the current line's. Audio tells the backlog view whether the replay it asked last
  still sounds (`us_audio_replay_sounding`: read, or playing until its voice's end flag, not replaced or stopped), and
  the view asks the entry's next voice once it has not, the replay gap later (text.md §6). Closing the view stops the
  replay (`us_audio_replay_stop`: a replay still being read never plays). Opening the backlog pauses the VM; after it
  closes, nothing is restarted, and auto mode, if on, counts its delay from the close.

## 8. Suspend and resume (ADR-0027, adjudication H5-resume)

On `PSP_POWER_CB_SUSPENDING` main tells the audio thread to stop after its grain and record each
stream's sample position and each clip's block position. On resume, before the first decode:
release and re-create every `sceAudiocodec` context, re-init the SAS core, ask the loader (which
reopens the packs on its own thread, system.md §3) to refill each stream ring from its recorded
position, re-key every clip at its recorded block (a one-shot from the DMA granule at or before it; a looping clip
from its first block, the SAS learning a loop's start from the block that carries its flag), restart output. This removes the decode error
and the late buffer the Stage 0 sleep test saw when it re-initialised only after the first
failure ([r:check2:sys.sleep.audio.decode_errors=1], [r:check2:sys.sleep.audio.late=1]).

## 9. Errors

`US_E_CODEC_INIT` (fatal at boot), `US_E_AUDIO_DECODE` (stream re-created once, then muted;
logged; the priming frames after a reset may fail without counting, §4), `US_E_AUDIO_UNDERRUN` (counted). Never an
error screen during play.
