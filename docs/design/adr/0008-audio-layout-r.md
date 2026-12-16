<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0008: Audio layout R — own MP3 frame decoding plus SAS in one mixer

Status: accepted (Stage 0; Stage 2 step one, H5; the decoder limit raised by Check 3 item ten, branch 10A, ruling LR-179) · Date: 2026-11-29 · Governs: `audio`, `snd` · Invariants: INV-AUD-1, INV-AUD-3, INV-TIME-5

## Context
`sceMp3` leaves a gap at loops; frame decoding through `sceAudiocodec` seeks sample-exactly and runs several streams at once (audio.md §1).

## Options
Layout S (`sceMp3` handles plus SAS on two channels); layout R (our streams mixed with `__sceSasCoreWithMix` into one channel); everything in SAS.

## Decision
Layout R, with the measured decoder concurrency as the limit: Check 3 item ten's, one more than Stage 0's; in skip mode fades collapse, in normal play a stream past the limit stops the lowest-gain fade tail (audio.md §2). The degrade rule stays as the guard of that limit; the one moment the traces seemed to need more plays its short loops as SAS clips, so no stream stops there.

## Reason
R loops sample-exactly at about half of S's CPU cost with no underruns; all-SAS would need block-granular loops and RAM for every long sound. The degrade rule is deterministic; the converter lists every stop it makes and fails the build where the stopped stream is not a fade tail. The extra decoder costs its ring and buffers in the audio arena, which the RAM budget's pool margin covers.

## Revisit if
MP3 voices become necessary (ADR-0009; item ten also decoded one stream more than the limit), or the pool's margin is needed back for pictures.
