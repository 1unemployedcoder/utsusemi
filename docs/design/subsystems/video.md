<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Video

Modules: runtime `video`, `mpeg` (platform); converter `psp.h264`, `psp.psmf`. ADRs: 0010,
0035, 0074.
Invariants: INV-TIME-1, INV-SYS-2 (`invariants.md`).

## 1. Material

Five movies, MPEG-1 1280×960 [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].width=1280] [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].height=960] 25 fps [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].fps=25.0] with MP2 audio, 21 minutes in total [s1:facts.json#jp.movies_total_s=1264.9] (PLAN.md Stage 1
inventory), played full screen over a hidden scene by 0x1bf (5 calls [s1:jp/census/commands.json#0x1bf.calls_in_game=5]). Each is converted to
H.264 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272] in PSMF (our muxer, path A: accepted by the Media Engine on the PSP, 900 [r:check2:video.a30.shown=900] and 750 [r:check2:video.a25.frames_in_file=750]
frames without a loss [r:check2:video.a30.no_dropped_frames=pass], [r:check2:video.a25.no_dropped_frames=pass])
plus an MP3 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128] stereo audio stream played through the mixer (`subsystems/audio.md`).

Encoder settings (Stage 0; `psp.movie`, which `tools/gen_media.py` runs for the Stage 0 movies): x264 Main ≤ 2.1 [s:modules:converter.psp.params.h264_level_max=2.1], no B-frames, ref 1 [s:modules:converter.psp.params.h264_ref_frames=1], AUD,
SPS/PPS per IDR, NAL HRD, every AU < 64 KiB [s:modules:converter.psp.params.psmf_au_max_bytes=65535] (the largest value the PSMF AU table's size field holds, 65 535 [s:modules:converter.psp.params.psmf_au_max_bytes=65535],
`converter/src/utsusemi/psp/psmf.py` header). The bitrate starts at 1000 kbit/s [s:modules:converter.psp.params.h264_kbps_start=1000] (the Stage 0 rate); Check 3 item 5
decodes the five real conversions on the PSP and picks the rate per movie.

Aspect (ADR-0035, adjudication H12): 4:3 → 16:9 needs a choice per movie — crop a 1280×725 [s:modules:converter.psp.params.movie_crop_rows=725]
band (scaled 3/8 [s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8] to 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272]), stretch the whole frame to the screen, or fit 960 [s:bytecode:canvas.source_height=960] rows to 272 [s:vram:meta.screen[1]=272] (362×272 [s:modules:converter.psp.params.movie_fit_width=362] with bars).
The owner's decision (ruling LR-144, PLAN.md): every movie is cropped by default, the band at the frame's middle;
where the crop cuts something (credits), he moves that movie's band or stretches it at the framing review (its movies'
tab; `framing.json`), and fit stays on offer. The converter makes all three (`ir.plan.Aspect`, `bgi.sources.movie_filter`;
`[asset.movie].crop` records which).

## 2. Player (`video`, main thread; ADR-0074)

- No dedicated thread: one ME decode takes 4.2 ms p50 [r:check2:video.a30.decode_us.p50=4183], 5.6–6.1 ms p99
  [r:check2:video.a30.decode_us.p99=5607], [r:check2:video.a25.decode_us.p99=6084], against 40 ms [s1:facts.json#jp.movie_frame_ms=40] per frame
  at 25 fps [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].fps=25.0], and the scene is not drawn meanwhile.
- Memory: ring buffer 1 101 824 B [r:check2:video.a.probe.ringbuffer_bytes=1101824] + 65 536 B
  [r:check2:video.a.probe.mpeg_mem_bytes=65536] + two decoded RGBA frames (512×272×4 [s:vram:meta.stride_px=512] [s:vram:meta.screen[1]=272]) + the staged
  chunks [s:modules:runtime.video.params.staged_chunks=2] of the stream between the loader and the ring (the track is
  audio's, which reads its own header, frame index and frames) + the PSMF header
  [s:modules:runtime.video.params.header_bytes=2048], kept from the movie's first read for a restart after a sleep, in the media arena, which `video` shares with `fx` (the particles and the rain never run during a movie,
  `spec/modules.toml` `[meta.shared]`) and never with the picture cache, so the scene's textures
  are still resident when the movie ends (no reload, no visible loading). Decoded frames are
  invalidated in the data cache before the CPU or the copy touches them (INV-GPU-4).
- Source: the JP copy's MPEG-1 1280×960 [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].width=1280] [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].height=960] at its own 25 fps [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].fps=25.0]; the encode keeps 25 fps [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].fps=25.0].
- Music during a movie: the runtime does nothing to the music channels on `MOVIE`; the lowering
  emits the `MUS_*` ops around it that the reference trace shows. The movie's audio stream counts
  against the decoder limit (audio.md §2), which the converter checks.
- The loader reads the movie in ≤ 64 KiB chunks [s:modules:runtime.io.params.chunk_bytes=65536] (stream class
  priority, due when the ring would run dry); the main thread copies their packets into the ring through `mpeg`'s
  feed, which `sceMpegRingbufferPut` calls (no file IO on the main thread).
- Each decoded frame is drawn into the back buffer by the GE as a RAM texture (1:1, in strips; the bind flushes the
  texture cache), shown at the vblank nearest to `frame / fps` on the **audio clock** (samples of the movie's stream
  played: audio counts them in grains, so each reading bounds when the track's first sample played on the system
  clock, `engine/src/video/README.md`); a drawn frame shows two vblanks later (ADR-0041), a frame whose slot has gone
  is passed over. The first picture is decoded before the track is played, and the clock starts at the audio clock's
  sample at which the track's first sample sounded (audio answers it: the grain that first mixed it, however late the
  track's header and first frames landed), when that picture is drawn: picture and sound start together, the picture
  at most its two vblanks of latency, a vblank and a grain after the sound (ruling LR-42). Stage 0 measured A/V within one frame: |offset| p99 14.6 / 16.3 ms
  [r:check2:video.a30.frame_av_offset_us.abs_p99=14648], [r:check2:video.a25.frame_av_offset_us.abs_p99=16326].
- Skip: `MOVIE.skip` always / if_seen (seen-movie bitset in the system save) / never; HOME
  always works.
- Sleep during a movie: the PSMF has a pack group per IDR (analysis note A-7 §3.3), and the feed notes each
  group's first pack and first frame as it copies them into the ring. At the suspend the movie keeps the last group at
  or before the frame it drew and closes its decoder (the Media Engine loses its state); on resume the decoder is
  re-created over the kept PSMF header and playback restarts from that group, its IDR picture decoded first; once
  audio has resumed, the old track stops and the track is played again from the group's frame time (the matching
  sample, the seek of audio.md §4), and the picture waits for its first sample as at a start. A firmware error in the frame
  before the suspend (a call the sleep cut) is held for that frame and dropped by the suspend; without one it ends the
  movie (§3).

## 3. Errors

`US_E_VIDEO_DECODE`: the movie ends, the script continues, the error is logged. A movie is
never a fatal error.
