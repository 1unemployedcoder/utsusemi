<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Code provenance and licence

Owner decisions (2026-11-28): licence «MIT везде» — the whole repository under MIT except
`tools/patches/openbgi/`, which stays GPL-2.0-only as a development tool; engine name
Utsusemi. The licence choice was brought to the owner and decided (PLAN.md Stage 2 table row
"Происхождение кода и лицензия").

Sources: **own** (written by this project), **mit:<project>** (MIT code reused, with its
notice), **facts:<source>** (own code written from format facts or observed behaviour of a
named source, no code taken), **gpl-tool** (GPL code that stays a separately run tool).

## 1. Existing code

| Path | Source | Notes | Rule that keeps it so |
|---|---|---|---|
| `bench/src/*.c`, `bench/tests/*` | own; facts: pspautotests (call orders, savedata codes), PPSSPP (HLE behaviour) | comments cite the facts (`systest.c:41-60`, `videotest.c:257-284`); **P-3**: not yet audited line by line like the converter — audit before publication | L-CR-1/2, `lint.py prov` |
| `tools/gen_media.py`, `tools/sfo.py`, `converter/src/utsusemi/psp/h264.py`, `converter/src/utsusemi/psp/vag.py`, `converter/src/utsusemi/psp/_native.c` (the VAG encoder, written from `vag.py`'s pure-Python encoder, byte for byte) | own | | L-CR-2 |
| `converter/src/utsusemi/psp/psmf.py` | facts: analysis note A-7 (the reference PSMF's layout, pspautotests `test.pmf` recorded on hardware; the Stage 0 files the PSP decoded; the MPEG-2 Systems standard) | **P-2** closed by R-17 (wave 2): rewritten clean from the note; it reproduces the reference outside the SCR fields and the Stage 0 hardware files exactly | L-CR-1, L-CR-2 |
| `tools/*.sh`, `Makefile` | own | | — |
| `tools/patches/openbgi/0001-0006` | gpl-tool (derivatives of OpenBGI, GPL-2.0-only) | each patch header names upstream and the licence | L-CR-4: no path from `engine/` or `converter/` into them |
| `tools/tpix_ref.py`, `tools/tpix_route.py` | own (the reference player runs as an external program only; the points file is the grammar patch 0005 reads) | T-PIX's reference side: the points from the IR units, the reference's frames | L-CR-4 |
| `converter/src/utsusemi/bgi/_native_dct.c` (the DCT codec: CompressedBG v2, the streamed BF_Movie; the weight-built trees with `build_wtree`) | facts: GARbro `ImageCBG.cs` (MIT) and analysis note A-6 | MIT. **P-1** closed by R-1 (wave 2): rewritten clean from the note (the file it replaced, split out of `_native.c` by the tooling wave, was derived from OpenBGI `src/base/cbg2.c`, GPL-2.0, main-loop audit 2026-11-28), accepted by T-DECODE-ID | L-CR-1, L-CR-2 |
| `converter/src/utsusemi/bgi/_native.c` (DSC, CompressedBG v1, Ogg pages, the shared helpers, the module glue) and `_native.h` (what the two files share) | facts: GARbro `ArcBGI.cs`, `ImageCBG.cs` (MIT), OpenBGI format docs | MIT since the split; the header names its facts | L-CR-2 |
| `arc.py`, `layers.py`, `picture.py`, `sound.py`, `bfmovie.py`, `movie.py`, `scenario.py` | own; facts: GARbro (MIT), OpenBGI's format documentation | `scenario.py` operand counts are facts (R-22) | L-CR-2 |
| `census.py`, `openbgi.py`, `player.py`, `evidence.py`, `commands.py` | own (OpenBGI run as an external program only) | | L-CR-4 |
| `fold.py` | own | the same folding algorithm as `tools/patches/openbgi/0003` (`tracejl.c`); both are this project's own work, the patch is GPL only because it modifies OpenBGI | — |
| `align.py` (with `align_units.py`, `align_dp.py`), `ui.py`, `channels.py`, `inventory.py`, `profile.py` | own | | — |
| `converter/src/utsusemi/common/`, `converter/src/utsusemi/cli/` | own (external programs only through `common.run`) | | P-SUB-1 |
| `converter/src/utsusemi/bgi/profiles/subahibi/` | own data (identifiers, hashes, offsets, our words) | publishability: `profile.md` | INV-DATA-4 |
| `converter/tests/*` | own, synthetic data | | INV-DATA-1 |
| `engine/src/mpeg/mpeg.c`, `engine/src/mpeg/mpeg_port.h`, `engine/src/mpeg/psp/mpeg_psp.c` (the Media Engine's video calls, from the bench's path A) | own; facts of `bench/src/videotest.c` path A (ruling LR-1: path A may be reused; nothing of path B), which decoded every frame of both Stage 0 movies on the PSP [r:check2:video.a30.no_dropped_frames=pass] [r:check2:video.a25.no_dropped_frames=pass]: (1) the call order of the user-mode PSMF decode, from pspautotests' `video/pmf_simple` and `video/mpeg/basic.c` read as behaviour (L-CR-3; the P-3 audit); (2) `sceMpegGetAvcAu`'s `0x80618001` when the ring holds no whole access unit, which is not an error (the caller feeds more): the bench's own constant, its provenance line naming pspautotests and PPSSPP without a file (the P-3 audit did not trace it further); on the PSP the bench counted every other failing code as an error and counted none [r:check2:video.a30.decode_errors=0] [r:check2:video.a25.decode_errors=0]; (3) the firmware's ring structure is PSPSDK's `SceMpegRingbuffer` and one more word after it, the caller's `$gp`, which `sceMpegRingbufferConstruct` stores there (pspautotests' `video/mpeg/shared.h` structure, dumped on a PSP), so the engine's structure has room for that word; (4) every call takes the handle by pointer, `sceMpegUnRegistStream` too (PF-3) | rewritten in the engine's style from those facts; each file's provenance line names path A | L-CR-2 |
| `engine/src/gpu/psp/gpu_psp.c`, `engine/src/sys/psp/sys_psp.c`, `engine/src/pad/psp/pad_psp.c` (the engine's PSP ports that follow a PSPSDK sample) | own; facts: PSPSDK's headers and BSD samples (§2's PSPSDK row): `samples/gu/blit` (the GE init sequence: draw and display buffers, offset, viewport, scissor) and `samples/gu/doublelist` (two display lists: build one with `GU_SEND`, sync the other, swap, send) for gpu; `samples/controller/basic` (the callbacks thread; the pad's sampling set-up) for sys and pad | written from the samples' call sequences, no code copied; each file's provenance line names its sample (P-3 audit, ruling LR-1) | L-CR-2 |

## 2. Planned code

| Path | Source | Notes |
|---|---|---|
| `engine/src/**` (all modules) | own, clean room from this design (L-CR-1) | PPSSPP and OpenBGI may be read only in a separate analysis step that produces a fact note |
| `engine/src/gen/**`, `engine/src/base/us_errors.{h,c}`, `converter/.../gen/**` | own (generated from our specs) | |
| PSPSDK, newlib, libcglue (linked into the EBOOT) | third-party, permissive (PSPSDK's BSD-style licence; newlib's BSD-style notices) | the release ships their notices from `third-party-licenses/` (§3): `pspsdk/LICENSE` (libcglue ships in PSPSDK's own library folder with no notice of its own) and `newlib/COPYING.NEWLIB`, both byte-equal to the files in the pinned PSPDEV release asset (`tools/versions.toml`; the asset's SHA-256 checked, the installed toolchain's files equal to it, 2026-11-29) |
| libgcc (psp-gcc's runtime support library, linked into every EBOOT) | GPL-3.0 with the GCC Runtime Library Exception 3.1 | the exception lets target code compiled by GCC that links libgcc be conveyed under terms of our choice; no notice obligation. PSPDEV ships no copy of the exception text (no `COPYING.RUNTIME`); its GCC headers state the grant (`lib/gcc/psp/<version>/include/stdarg.h` header comment: "additional permissions described in the GCC Runtime Library Exception, version 3.1") |
| pthread-embedded (`libpthread.a`, `libpthreadglue.a`, LGPL-2.1) | **not linked** (ADR-0089) | psp-gcc's default `*lib` spec adds `-lpthreadglue -lpthread`, and `libcglue`'s `__libcglue_init` calls `__libpthreadglue_init` → `pthread_init` (critic report C-20: link map of a minimal EBOOT; `psp-create-license-directory` lists pthread-embedded). The engine links with an explicit library list without them and provides a no-op `__libpthreadglue_init`; newlib is used only from `us_main` (C-THR-4), so its locks need no pthreads. The gate checks the link map (`lint.py link`, INV-PROV-2). If the tooling wave finds this impossible, the binary carries LGPL-2.1 code: the obligations (licence text and notice, the library's source or a pointer to it, and the means to relink — met by our published source and build) are listed, and the choice goes to the owner (README.ru Q8) |
| `converter/src/utsusemi/ir/**`, `psp/**` | own | |
| `bgi/lower.py` and the new BGI modules | own, from the census and judgements (our own work) | |
| `psp/target.py` (glyph metrics, wave 3) and `psp/atlas.py` (wave 5) → FreeType via the pinned wheel `freetype-py`, GPOS kerning via `fontTools` | FreeType runs on the Mac only (FTL/GPL dual licence, the wheel's binding is permissive; the wheel bundles the library); fontTools (MIT) reads the faces' GPOS kerning, which FreeType does not; no FreeType code in the runtime | both pinned in `converter/uv.lock` |
| The player's bundle (`tools/bundle.py`): CPython with Tk and what its build links (python-build-standalone, `tools/versions.toml` `[player_python]`), fontTools, freetype-py (its wheel carries FreeType and HarfBuzz), NumPy (`converter/uv.lock`) | third-party, permissive (PSF-2.0, MIT, BSD, FTL, Tcl/Tk's, OpenSSL's Apache-2.0 and others; NumPy's Windows wheel carries GCC's Fortran runtime under its exception) | fetched at their SHA-256 when a bundle is made, never stored in the repository; the bundle's `licenses/` holds every text: CPython's and its libraries' from the same release's full archive, the packages' from their wheels, FreeType's and HarfBuzz's from `third-party-licenses/` (the wheel lacks them) |
| External tools at convert time: lame (LGPL), x264 (GPL), ffmpeg (LGPL/GPL build) | run as separate programs; their outputs are not covered by their licences; nothing linked | `common.run` only |
| Fonts | SIL OFL 1.1 (owner's choice of faces, Q1); until that choice at the Stage 3 slice the provisional faces of decision D2 of wave 3: `NotoSans-Regular.ttf` (Noto Sans, release `NotoSans-v2.015`, `tools/versions.toml` `[font_latin]`) and `NotoSansJP-Regular.otf` (Noto Sans JP, the CJK subset OTF of Noto Sans CJK release `Sans2.004`, `[font_cjk]`), with their bold weights `NotoSans-Bold.ttf` (`[font_latin_bold]`) and `NotoSansJP-Bold.otf` (`[font_cjk_bold]`) from the same releases (ruling W3-R7) | not stored in the repository (size rule G-DATA-1); fetched by `tools/setup.sh --install` from the pinned URL into `.tools/fonts/` and checked against the SHA-256 in `tools/versions.toml`; the converter refuses a font whose hash differs (`psp.target`); each face's own licence file is kept as a third-party notice in `third-party-licenses/noto-sans/` and `third-party-licenses/noto-sans-jp/` and ships with the font pack (§3) |
| `bgi/cascade.py`, `bgi/faces.py` (the face hints, wave 4) and the face cascade `lbpcascade_animeface.xml` | the evaluator own code from the published multi-block LBP cascade method and the cascade file's documented XML format, no OpenCV code copied (ruling W4-R4); the cascade (nagadomi, commit `4433ab1`, `tools/versions.toml` `[face_cascade]`) MIT, its licence text in the file's own header | the cascade is not stored in the repository: `tools/setup.sh --install` fetches it from the pinned URL into `.tools/faces/` and checks its SHA-256; the converter refuses a file whose hash differs (`bgi.faces`); it runs on the Mac only and never ships in a package, so no notice travels; were it ever vendored, its MIT notice would go to `LICENSES/` per REUSE |
| `engine/hwtest/` (the Check 3 program and the hardware regression EBOOT) | own, from the bench patterns; the owner's pages draw the PSPSDK debug font (libpspdebug's `msx`, BSD) as the bench's did; the card's free space from the Memory Stick's capacity devctl as the pspdev community documents the device (its answers' layout, no code); PSPSDK `pspgu.h` (BSD) for the blend factors and TFX_ADD the probes check | |

## 3. Repository licence layout (for publication)

- `LICENSE` (MIT) at the root; `LICENSES/MIT.txt`, `LICENSES/GPL-2.0-only.txt` (REUSE layout: the
  licences of this repository's files). The fonts are fetched, not stored (§2), so no file of the
  repository is under the OFL and its text is a third-party notice (next bullet), not a `LICENSES/` file.
- The notices of the third-party code the EBOOT links live in `third-party-licenses/<library>/`
  under their original file names (PSPDEV's `psp-create-license-directory` layout), and the fonts'
  licence files in `third-party-licenses/<face>/LICENSE` (the name REUSE leaves alone), not in
  `LICENSES/`: REUSE treats every file in `LICENSES/` as the licence text of files in the
  repository, so a notice that covers no file there fails `reuse lint` (as a bad or unused
  licence). A release ships the folder next to the EBOOT.
- Every file: SPDX identifier + copyright line (G-SPDX-1); `reuse lint` in the gate.
- Copyright holder line: "The Utsusemi Authors", with an `AUTHORS` file naming the owner (owner's
  decision 2026-11-29, choice «The Utsusemi Authors»).

## 4. Rules that keep provenance clean

GPL source pointers (file paths with or without lines) appear only in `analysis/` (the notes
the clean-room process works from), here (§5) and in `reconciliation.md` (which record what must
not be used) — rule L-CR-5.


L-CR-1 (clean room, not machine-checkable — enforced by agent briefs and review), L-CR-2
(provenance line per file, `lint.py prov`), L-CR-3 (pspautotests never vendored), L-CR-4 (no
path into the GPL tool), G-SPDX-1 (`reuse lint`), and `spec/modules.toml` `source`/`licence` per
module checked against the files (`lint.py prov`).

## 5. Facts learned from GPL sources (L-CR-5)

Code and implementer-facing documents state these facts where they use them and cite the row;
the GPL source that taught each fact is named only here. A row records where a fact was learned,
not code to read: L-CR-1 applies to every rewrite.

| Row | Fact, as the citing file uses it | Learned from | Cited by |
|---|---|---|---|
| PF-1 | the CompressedBG v2 and streamed BF_Movie behaviours (v2 sample clamp, AC magnitude bits past the block, per-column band bitmap, BF_Movie alpha forms, the v2 tree-building tie rule), re-derived as format facts and checked on the game files in analysis note A-6 (P-1, closed by R-1) | OpenBGI `src/base/cbg2.c` (`BuildTree`), `src/base/bfmovie.c` | `docs/design/analysis/A-6.md` |
| PF-2 | PPSSPP checks the savedata key only for `secureVersion` 2 [s:modules:runtime.dlg.params.savedata_keyed_secure_versions[0]=2] and 3 [s:modules:runtime.dlg.params.savedata_keyed_secure_versions[1]=3] | PPSSPP `Core/Dialog/SavedataParam.cpp` (`SavedataParam::Save`) | `bench/src/systest.c` |
| PF-3 | PPSSPP reads the `sceMpeg` handle through the pointer passed, so a handle passed by value is "bad mpeg handle" | PPSSPP `Core/HLE/sceMpeg.cpp` (`getMpegCtx`) | `bench/src/videotest.c`, `engine/src/mpeg/psp/mpeg_psp.c`, `engine/src/mpeg/README.md` |
| PF-4 | PPSSPP leaves `sceMpegGetAvcNalAu` unimplemented | PPSSPP `Core/HLE/sceMpeg.cpp` | `tools/check.sh` |
| PF-5 | the PSMF fields the muxer writes and the parser checks, and what PPSSPP's reader requires of them, re-derived in analysis note A-7 from the reference file, the Stage 0 hardware files and the MPEG-2 Systems standard (P-2, closed by R-17) | PPSSPP `Core/HLE/scePsmf.cpp`, `Core/HLE/sceMpeg.cpp` | `docs/design/analysis/A-7.md` |
| PF-6 | the inline operand count of each base token and the base-token mnemonics (the counts are verified by the census's two independent argument counts, R-22) | OpenBGI `src/scn/scnfile.c` (`Scn_OperandCount`), `scntok.c` | `converter/src/utsusemi/bgi/scenario.py` |
| PF-7 | the trace's folding, its entry record, the file name of an entered scenario state and the choice-policy rules | the trace writer `src/vm/tracejl.c` that patch 0003 adds to OpenBGI (this project's own work, GPL-2.0-only as part of the patch) | `converter/src/utsusemi/bgi/fold.py`, `player.py`, `converter/tests/test_fold.py` |
| PF-8 | the styled text output (instant, wait at end), the colour filter kinds, the effector modes (displacement, horizontal blur; analysis notes A-3, A-4) | OpenBGI `src/vm/ops_gfx2.c` (`Opcode_Gfx2_TextOutStyled`), `src/gfx/filter.c`, `src/gfx/effector.c` | `converter/src/utsusemi/bgi/profiles/subahibi/judgements/` |
| PF-9 | PPSSPP's file utilities define `_POSIX_SOURCE`, which hides parts of the Darwin namespace (build flag only) | PPSSPP `FileUtil.cpp` | `tools/build-ppsspp-headless.sh` |
| PF-10 | on the PSP the frame-buffer alpha byte is the stencil: ordinary drawing does not write it (PLAN.md «Архитектура», rule transitions) | PPSSPP `GPU/Software/DrawPixel.cpp` (the stencil write path; lines 709–763 at the version read before Stage 0) | `PLAN.md` |
| PF-12 | the `sceAudiocodec` MP3 calls: a context of `65` `uint32_t` words, granule-aligned and zeroed before use; open = `CheckNeedMem` (codec `0x1002`), `GetEDRAM`, `Init`, with `ReleaseEDRAM` when `Init` fails and on close, and `Init` again resets an open decoder; per frame the context's words `6` (the frame's address), `7` and `10` (its bytes), `8` (the output's address) and `9` (the output's bytes, `0x1200`) are filled before `Decode`, which yields `1152` stereo samples; the Media Engine reads the frame and writes the output by DMA (write the frame back, invalidate the output). The P-3 audit's fact note (call order and ABI words only); on hardware, the Stage 0 rows of audio.md §1 | PMPlayer Advance `audiodecoder.c` (GPL-2.0+) | `engine/src/snd/snd.c`, `engine/src/snd/psp/snd_psp.c`, `spec/modules.toml` `runtime.snd.params` |
| PF-13 | the GE's blend product of a colour byte `c` and a factor byte `f`, `((2c + 1)(2f + 1)) >> 10`, the sum saturated to a byte (the PSP confirmed it on every pixel of the Stage 0 destination-alpha composite, `bench_20261128_022825.txt` `b4.333.exact`) | PPSSPP `GPU/Software/DrawPixel.cpp` (the blend factor arithmetic), as `bench/src/pixmath.c` `ge_mul` computed it (the P-3 audit of the bench) | `engine/src/gpu/gpu.h`, `engine/src/render/render_cover.c`, `engine/tests/psp/fx/model.c`, `engine/tests/psp/gpu/main.c`, `engine/tests/test_render_cover.c` |
| PF-11 | firmware limits: sceMp3 at most two streams, ATRAC3plus at most three, SAS 32 voices [s:modules:runtime.snd.params.sas_voices=32] (PLAN.md «Архитектура», sound) | PPSSPP `Core/HLE` (the sceMp3, sceAtrac and sceSas modules) | `PLAN.md` |
