<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Architecture

Status: Stage 2 design, for the red-team attack. Owner of this file: the design wave.
Every module and mechanism named here has an ADR in `adr/`; the module table is the
machine-readable `spec/modules.toml` (this file explains it, the manifest is the authority).
Number citations follow the convention in `README.md` («Citations»). The properties this
architecture must keep are catalogued with their enforcement in `invariants.md` (INV-ARCH-*,
INV-MEM-*, INV-TIME-* in particular).

## 1. Two programs, one boundary

| Program | Runs on | Language | Knows about BGI | Licence |
|---|---|---|---|---|
| **Utsusemi** runtime (`engine/`) | PSP-3000, and the Mac as a host build for tests and the trace oracle | C11, PSPSDK, sceGu | nothing | MIT |
| Converter (`converter/`) | the Mac | Python + two C extensions (the front end's decoders, the back end's VAG encoder) | only its `bgi` front end | MIT |
| Reference tools (`tools/patches/openbgi/`) | the Mac | patches to OpenBGI | yes | GPL-2.0 (development tool, never shipped) |

The boundary is the **package**: the converter writes it, the runtime reads it, and both sides
use code generated from the same specs (`spec/bytecode.toml`, `spec/formats.toml`,
`spec/errors.toml`, `spec/vram.toml`). The runtime executes only the meaning-level script language
(ADR-0002); every BGI-specific fact (command meanings, curve shapes, auto-mode constants,
projection distance, the effect gate) is either compiled away by the converter or shipped as
data in the package header (ADR-0003). This is what keeps the runtime reusable without any
work for other games now (PLAN.md «Переиспользование»; no ops for Director or Artemis,
ADR-0014).

Spec files live in `spec/` at the repository root: they are inputs of code generators, not
documents.

## 2. Runtime layers

Lower layers never call upper ones. A module may use modules of a lower layer freely (subject
to the manifest's `deps` list) and a module of its own layer only when the manifest lists the
edge explicitly. The dependency checker (`tools/lint.py deps`, `style.md` rule `A-DEP-1`)
parses every `#include "…"` of `engine/src/**` and fails on any edge not in the manifest and on
any cycle.

<!-- gen:layers -->
| Layer | Name | Modules | May include PSPSDK headers |
|---|---|---|---|
| 0 | core | `base`, `mem`, `gen` | no (host-compilable, pure) |
| 1 | platform | `sys`, `io`, `gpu`, `snd`, `mpeg`, `pad`, `dlg` | yes (only layer that does) |
| 2 | services | `diag`, `pack`, `loader`, `cache`, `vram` | no |
| 3 | subsystems | `vm`, `scene`, `render`, `fx`, `text`, `audio`, `video`, `save` | no |
| 4 | orchestration | `play`, `ui` | no |
| 5 | application | `app` | no |
<!-- /gen:layers -->

Two explicit exemptions to "only layer 1 touches the PSP", each checked by `lint.py`: `base`
may hold VFPU inline assembly in `base/psp/vfpu.c` beside its portable C twin
`base/host/vfpu.c` (T-HW-REG compares them bit for bit); and the macro-generated globals
`PSP_MODULE_INFO`, `PSP_MAIN_THREAD_*` and `PSP_HEAP_SIZE_KB` live in `sys/psp/module_info.c`.
Ownership inside layer 1: data-cache maintenance, system parameters and module loads belong to
`sys`; utility dialogs to `dlg`; the last-resort debug text screen to `gpu`.

Layer 1 has two implementations behind one header each: `engine/src/<m>/psp/` (the PSP) and
`engine/src/<m>/host/` (macOS: real files, a virtual clock, a GPU that records every call
for tests, null audio and MPEG, a scripted pad). The
host implementation exists because two present users need it: the host unit tests of layers
0–4, and the trace oracle, which runs the real `vm`, `scene` and `play` on the Mac under a
virtual clock (ADR-0063). Nothing else may be host-specific.

`vm` and `scene` are deliberately pure (layer-0 dependencies only) although they sit in layer
3: the interpreter and the scene model carry most of the game logic and must be testable and
traceable without any platform.

## 3. Runtime modules

One module = one directory `engine/src/<name>/`, public header `<name>.h`, public symbols
`us_<name>_*` (style rule `C-NAME-1`). Three modules list public headers of their own besides or
instead of it, as their manifest `exemption` states: `gen` one header per spec (`us_ops.h`, …), `base` the
vocabulary every module uses under the names the design gives it (`us_compiler.h`, `us_errors.h`
generated from `spec/errors.toml`, `us_assert.h` for `US_ASSERT`, `us_serial.h` for the save writer
interface), `mem` the device buffer `us_dma_buf_t` (`us_dma.h`); their names carry the project prefix
`us_`/`US_` alone. RAM budgets are per module, from `spec/modules.toml`
(`ram_bytes`); the generated table in `docs/generated/modules.md` sums them.

<!-- gen:modules -->
| Module | Layer | Single responsibility | Why it exists (ADR) |
|---|---|---|---|
| `base` | 0 | integer/fixed-point math, CRC32, curve-table evaluation, us_err_t with the error codes generated from spec/errors.toml, the compiler macros, US_ASSERT, panic hook, the save writer interface (us_serial_*) | shared vocabulary without platform; ADR-0053 |
| `mem` | 0 | boot arenas, the block pool of 64 KiB blocks, SPSC rings, the us_dma_buf_t type | no general heap after boot; ADR-0039 |
| `gen` | 0 | code generated from spec/*.toml: op codes and the validating decoder, format structs and readers, the VRAM map, arena sizes, module parameters and the thread table, the cost model's blur parameters, the Check 3 program's thresholds (never edited by hand; the error codes are generated into base) | one source for both programs; ADR-0045, ADR-0046 |
| `sys` | 1 | threads, time, power/exit callbacks, clock, power lock and tick, volatile memory, data-cache writeback/invalidate for us_dma_buf_t, system parameters and module loads (sceUtilityGetSystemParam*, sceUtilityLoadModule) | single owner of kernel objects; ADR-0040, ADR-0052, ADR-0006 |
| `io` | 1 | file open/read, chunked async reads, reopen after resume, Memory Stick presence | single owner of `sceIo*`; ADR-0028 |
| `gpu` | 1 | GE init (dither off), display lists and their size, frame-buffer swap, vblank, the GE completion fence, the overlay slot between the fence and the swap (the system dialog's update), texture binding with flush/sync by origin, the draws (sprites, batches of sprites in one vertex array, rotated quads cut to the target, fills, copies) and the draw state of the passes (blend, logic operation, modulation and texel addition, palettes, scissor, the alpha alias), the last-resort debug text screen (pspDebugScreen) | single owner of `sceGu*`/`sceDisplay*`; ADR-0016, ADR-0041 |
| `snd` | 1 | SRC output channel, sceAudiocodec MP3 contexts, SAS core | single owner of audio firmware; ADR-0008, ADR-0027 |
| `mpeg` | 1 | sceMpeg PSMF decode: the module loads, the ring buffer fed through a callback, the AVC decoder into RGBA 8888 frames, the teardown; firmware results into us_err_t with the raw code kept | single owner of the Media Engine video API; ADR-0010 |
| `pad` | 1 | controller sampling, confirm-button swap | ADR-0055 |
| `dlg` | 1 | savedata and message utility dialogs, per-frame update | ADR-0051 |
| `diag` | 2 | log ring, frame/op counters, breadcrumbs, crash record, watchdog logic | ADR-0054 |
| `pack` | 2 | pack files: header validation, asset id -> (pack, offset, size, meta) | ADR-0056, ADR-0025 |
| `loader` | 2 | loader thread: deadline-ordered queue, reads of at most 64 KiB, completions | ADR-0022, ADR-0028 |
| `cache` | 2 | RAM residency of pictures on the block pool: pins, LRU, block release after the GE fence, residency stalls | ADR-0022, ADR-0057 |
| `vram` | 2 | static VRAM map and its Check 3 branch | ADR-0042, ADR-0029 |
| `vm` | 3 | bytecode interpreter: decode, control flow, variables, call stack, wait state and the virtual clock; the script arena of unit blocks | ADR-0002, ADR-0045, ADR-0017, ADR-0018, ADR-0085 |
| `scene` | 3 | scene model: background, objects, camera, effects, window, tweens, staged batches | ADR-0043, ADR-0044, ADR-0019, ADR-0078, ADR-0079, ADR-0086 |
| `render` | 3 | draws the scene with the GE: pass order, camera, tiles, rotated quads, sways and scrolls, snapshot, dst-alpha owner, cross-fades by the unit's pair table, masked pictures through the coverage band, the diffusion's variants and warp | ADR-0012, ADR-0041, ADR-0004 |
| `fx` | 3 | full-frame passes (rule alpha, composites, filters, blur, magnify, move transitions, particles, rain) | ADR-0011, ADR-0029, ADR-0030, ADR-0013, ADR-0065 |
| `text` | 3 | glyph atlases, page drawing (pages live in unit blocks), typewriter reveal, backlog ring | ADR-0034, ADR-0047, ADR-0049, ADR-0048 |
| `audio` | 3 | mixer thread body (layout R), streams, SAS clips, routing by format, loops, ramps, audio clock, resume | ADR-0008, ADR-0009, ADR-0023, ADR-0024, ADR-0027 |
| `video` | 3 | PSMF movie playback on the main thread: the stream fed from the loader, frames shown at the vblank nearest their time on the audio clock, skip, end and error paths | ADR-0010, ADR-0074, ADR-0035 |
| `save` | 3 | frames, checksums and stores the game and system save records (keyed by stable ids) whose sections the owning modules write through the `base` writer; slot metadata, generations, icon | ADR-0017, ADR-0050, ADR-0051, ADR-0075 |
| `play` | 4 | reading session: op handlers, normal/auto/skip, waits, preload, residency gating; the session's saves (capture at each resumable op, a load's resume) and the seen registry | ADR-0031, ADR-0069, ADR-0022 |
| `ui` | 4 | menus and screens, input mapping, choice overlay, error screen | ADR-0055, ADR-0068, ADR-0076, ADR-0082 |
| `app` | 5 | `main`, boot order, thread start, top-level state machine, frame loop, HOME/sleep orchestration | ADR-0040, ADR-0052, ADR-0038 |
<!-- /gen:modules -->

Allowed same-layer edges (all in the manifest; the checker rejects any other): layer 0 `mem → base`, `gen → base`, `mem → gen` (the generated parameters); layer 1 every platform module `→ sys`; layer 2 `loader → pack`, `cache → pack`, `cache → loader`, `cache → diag` (the residency stalls it counts); layer 3 `render → scene`, `render → fx`, `render → text`, `fx → scene`, `text → scene` (everything that draws reads the pure scene model), `video → audio` (the movie's sound is a mixer stream); layer 4 `play → ui` (the `CHOICE` and `MENU` ops open a `ui` screen; `ui` never calls `play`, `app` wires the title to a new session). `render` draws the `ui` layer through a draw callback that `app` registers at boot, so there is no upward edge.

## 4. Converter modules

The converter is a Python package with three parts plus generated code (ADR-0058): `utsusemi`
(`converter/src/utsusemi/`, `reconciliation.md` R-14).

| Package | Responsibility | Depends on |
|---|---|---|
| `utsusemi.common` | external tool runner with pinned-version check, hashing, the digest of the code a definition reaches (the incremental cache's encoder versions), deterministic JSON, errors | — |
| `utsusemi.gen` | generated from specs: op encoder, format packers, error codes | — |
| `utsusemi.bgi` | the BGI front end: archives, layers, pictures, sounds, BF_Movie, movies, scenarios, census and analysis tools, reference-player driver, EN/JP alignment, the game profile, lowering BGI commands to IR | `common`, `gen`, `ir` (types only) |
| `utsusemi.bgi._native` | C extension: DSC, CompressedBG v1/v2, BF_Movie frames, Ogg page walk | CPython |
| `utsusemi.ir` | engine-neutral middle: IR model, virtual-clock timeline, shots and framing, stored scale, layout and pagination, audio routing, cross-fade classification, diffusion variants, preload plan, frame-cost checks, budgets; everything it needs about the target comes through its own `ir.target.TargetFacts` protocol | `common`, `gen` |
| `utsusemi.psp` | PSP back end: `TargetFacts` implementation, textures (tiles with gutters, swizzle, lossless T8), VAG ADPCM, MP3 with frame index, H.264 + PSMF, font atlases, bytecode encoder, pack writer (streamed to disk), manifest | `common`, `gen`, `ir` |
| `utsusemi.psp._native` | C extension: the VAG ADPCM encoder's search | CPython |
| `utsusemi.cli` | the command line (`--json` on every command) | all |

Rule: `ir` and `psp` never import `bgi`; `bgi` imports `ir` only for its types (the lowering
emits IR); `ir` never imports `psp` — `psp` hands its facts in through `TargetFacts`, and the
CLI wires the passes in the order of `subsystems/converter.md` §3. Checked by
`tools/lint.py deps` from the same manifest (`A-DEP-2`).

## 5. Threads and priorities

PSP user threads: a lower number is a higher priority. Values in **bold** are proven on the
PSP by Stage 0 code (`bench/src/runtime.c:90`, `:955`; `bench/src/systest.c:701-706`;
`bench/src/audiotest.c:690-693`); the others are chosen here.

<!-- gen:threads -->
| Thread | Priority | Stack | Module (body) | Wakes | May block on | Never |
|---|---|---|---|---|---|---|
| `us_wdog` | **0x10** | 4 KiB | `diag` | every 500 ms | sleep | touch GE, allocate |
| `us_cb` | **0x11** | 4 KiB | `sys` | callbacks (exit, power) | `sceKernelSleepThreadCB` | anything but setting flags |
| `us_audio` | **0x12** | 16 KiB | `audio` | each 1024-sample grain (23.2 ms at 44.1 kHz) | SRC output, `sceAudiocodecDecode` | file IO, waiting for main |
| `us_loader` | **0x18** | 8 KiB | `loader` | a request on either ring (main, audio), a completion, resume | `sceIoRead`, `sceIoOpen` (boot excepted, every open — including the reopen after resume — is here) | per-byte CPU work beyond cache maintenance |
| `us_main` | 0x20 | 256 KiB | `app` → `play`, `render`, `ui` | vblank | vblank, GE sync, a residency stall (clocks held) | file IO after boot |
<!-- /gen:threads -->

The savedata utility's own threads (firmware-owned; the PSPSDK's `psputility.h` names them: graphics, access or
file IO, font, sound) run at one of two sets (`dlg`). A request the player waits for (a dialog up, or the clocks held)
keeps the Stage 0 values that worked on the PSP, above every runtime thread: graphics 0x11
[s:modules:runtime.dlg.params.utility_graphics_priority=0x11], access 0x13
[s:modules:runtime.dlg.params.utility_access_priority=0x13], font 0x12
[s:modules:runtime.dlg.params.utility_font_priority=0x12], sound 0x10
[s:modules:runtime.dlg.params.utility_sound_priority=0x10] (`bench/src/systest.c:125-128`). The safe point's save of
the system record, which plays on (`subsystems/system.md` §1), runs the same order below every thread of the table:
graphics 0x22 [s:modules:runtime.dlg.params.utility_background_graphics_priority=0x22], access 0x24
[s:modules:runtime.dlg.params.utility_background_access_priority=0x24], font 0x23
[s:modules:runtime.dlg.params.utility_background_font_priority=0x23], sound 0x21
[s:modules:runtime.dlg.params.utility_background_sound_priority=0x21]. At the first set its threads preempted `us_main`
and every frame phase ran slower for as long as it worked (Check 3's opening runs on the PSP); at the second it takes
only the CPU the runtime's threads leave: per frame its vblanks' time less the run times of main, the loader and audio,
which main's wait for the vblank and the GE leaves every frame, so the save ends, later where main is busy (its bound:
`subsystems/system.md` §1). The value stays within the user range a thread ran at on the PSP (Stage 0's idle counter at
the lowest user priority, `bench/src/avsys.c:108`, counted
[r:audio:audio.mix.333.idle_per_s=23584110] times a second at 333 MHz [r:bench:clock.333.cpu_mhz=333] while nothing
else ran); the PSP probe of ruling LR-225 showed that the utility takes a set below main's: every background save
ended.

The loader reads a preload whose deadline leaves time below `us_main`, at 0x21
[s:modules:runtime.loader.params.preload_priority=0x21], and everything else at its own 0x18: a card read is its own
CPU on the PSP, so a burst of preloads above main took main's frames (lane CPUFRAME, ruling LR-269; when it rises:
`subsystems/resources.md` §3).

There is **no video thread**: decoding a movie frame is a synchronous ME call of 4.2 ms p50 [r:check2:video.a30.decode_us.p50=4183]
[r:check2:video.a30.decode_us.p50=4183] while the scene is hidden, so the main loop drives the movie
and the loader feeds its ring buffer (ADR-0074).

Communication between threads uses only `mem` SPSC rings — one ring per producer/consumer
pair: main → audio (commands), main → loader and audio → loader (requests), loader → main
(completions) — and the few single-writer fields documented in `subsystems/*.md` with
`// owner: <thread>` annotations (style rule `C-THR-2`). No mutexes on the frame path.
newlib is called only from `us_main` (C-THR-4), which is what lets the EBOOT link without the
pthread library (ADR-0089).

## 6. Frame lifecycle

Display: 59.94 Hz [s:modules:runtime.gpu.params.vblank_hz=59.94], 16.68 ms per vblank [s:modules:runtime.gpu.params.vblank_ms=16.68]. The GE draws frame N−1 while the CPU builds frame N
(double display lists, one frame of latency; ADR-0041).

<!-- gen:frame-phases -->
| # | Phase (main thread) | Module | CPU budget at 333 MHz | Notes |
|---|---|---|---|---|
| 1 | heartbeat, pad sample | `diag`, `pad` | 0.1 ms | watchdog progress |
| 2 | install completed loads | `loader`, `cache` | 0.2 ms | pointer swaps only |
| 3 | VM step | `play`, `vm` | 1.5 ms (skip mode: 4.0 ms) | runs until a wait, an op cap or the budget |
| 4 | apply a pending commit batch (render.md §3.1); advance tweens, timers, shakes, sways, quakes | `scene` | 0.5 ms | Δt = vblanks elapsed (normally one; none while the clocks are held: residency stall, dialog, suspend) |
| 5 | fx's per-frame CPU work: the lights' and the rain's update | `fx` | 3.0 ms | the live lights and streaks (render.md §8); the GE composes moving masked sprites and cross-fades (ruling W4-R23) |
| 6 | request residency for the new state; build the display list (or keep the last frame on a stall) | `render`, `fx`, `text`, `ui`, `cache` | 1.5 ms (+ 0.2 ms opaque-cell culling) |  |
| 7 | wait GE(N−1) done, set its frame buffer to show from the next vblank, wait for that vblank, kick list N | `gpu` | — |  |
|  | **total CPU** |  | **7.0 ms** (+ audio thread ≈ 5 % [r:audio:audio.mix.r.333.load_permille=51]) |  |
<!-- /gen:frame-phases -->

GE budget: p99 ≤ 14.0 ms per frame [s:cost-model:budget.ge_frame_p99_ms=14.0] (PLAN.md «Бюджеты»), leaving headroom under 16.68 ms [s:modules:runtime.gpu.params.vblank_ms=16.68] for
the RAM contention of audio DMA (+2.1 % [s:cost-model:sas_contention.min_pct=2.1] to +6.0 % [s:cost-model:sas_contention.max_pct=6.0] measured at 333 MHz [r:bench:clock.333.cpu_mhz=333], see `subsystems/render.md` §6). The
GE pass order and per-pass costs are in `subsystems/render.md`.

## 7. Shared GPU resources: ownership by rule

| Resource | Owner | Rule | Enforced by |
|---|---|---|---|
| Frame buffers FB0/FB1 | `render` (via `gpu`) | only `render` sets the draw buffer | lint: `sceGu*` only in `gpu`; the `gpu` API only from modules whose manifest `deps` list it (`render`, `fx`, `text`, `video`, `ui`, `app` for init) |
| Destination alpha byte of the back buffer | **one owner per frame**: a full-screen rule transition (`COMMIT_RULE`) or a background rule (`BG_RULE`) | a newer owner forces the older to its end (render.md §3.2) — deterministic, never fatal; the alias pass runs first and nothing writes alpha afterwards; masked sprites never use dst-alpha | construction (the forced-end rule in `scene`); T-RENDER-REC |
| VRAM regions R1 (SNAP), R2 (blur bands, or the coverage band of the GE composites), R3 (magnify + filter band) | `vram`: one static allocation | every effect has its own space, R2 time-shared by the passes using it, each within its pass, so any combination fits; only SNAP lives across frames | construction (`spec/vram.toml`, T-SPEC) |
| Cache blocks sampled by the GE | `cache` | a block is reused only after the GE has completed the last display list that samples it | the `gpu` completion fence (render.md §11); T-RENDER-REC |
| Display list memory | `render` | ping-pong, never written while the GE reads it | `gpu` asserts on list reuse before sync |
| Texture cache (GE) and data cache | `gpu`, `sys` | `us_gpu_tex_bind(tex, origin)` issues `TEXFLUSH` or `TEXSYNC` by origin; `us_sys_dma_to_device` / `_from_device` on every `us_dma_buf_t` handed between the CPU and a device, both directions | the binder and the buffer type are the only paths (`lint.py api`); T-HW-REG (Stage 0 B7/B8: stale texels without sync/flush [r:bench:b8.333.no_texflush.bad_pixels=64512]) |

## 8. Boot and memory

Boot order (`app`): `sys` (callbacks, clock 333/333/166 [r:bench:clock.333.cpu_mhz=333] [r:bench:clock.333.bus_mhz=166], ADR-0006) → `mem` (each module arena a
partition-2 allocation of its manifest size, carved as its module comes up) → `diag` (watchdog armed, its thread
started: the boot is watched) → `gpu` (splash) → `pack` (starts `io`: the first file IO is pack's, C-THR-3; open
packs, validate, read the script directory's header: `arena_floor`, `pool_floor_blocks`) → every other arena, the `vm` script arena of `arena_floor` and the script
directory → `loader` → `cache` pool = the planned pool (the budget's, ruling LR-301) from the largest free block
left, which must reach `pool_floor_blocks` (else `US_E_MEM_BUDGET`; the arenas come first because the pool comes from
what is left, the loader first because the cache's
reads go through it) → `snd`/`audio` → `video` and `fx`'s particles over the shared media arena → `save` → the
session (`vm`, `scene`, `text` with its atlases) → the save sections (play's, audio's, fx's) → `ui` (its config
section) → the system data's autoload over the first frames (a dialog gpu's overlay drives) → seal → `ui` title.
PARAM.SFO carries `MEMSIZE=1`
(system.md §5). After `us_mem_seal()` any arena allocation is a fatal `US_E_MEM_SEALED`
(ADR-0039).

The RAM table (per module, summing to the measured application RAM) is in
`subsystems/resources.md` §5; the VRAM map in `subsystems/render.md` §4.

## 9. Top-level state machine (`app`)

`BOOT → TITLE ⇄ {PLAY, MENU, GALLERY, CONFIG} → …`; overlays at any state: `DIALOG` (system
utility running), `SUSPENDED` (power callback), `ERROR` (fatal screen), `EXITING` (HOME →
exit callback). Transitions and what each module does in them are in `subsystems/system.md`.
