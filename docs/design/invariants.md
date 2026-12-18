<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Invariants

The properties the design depends on, each precise enough to be falsified, with the **one**
module that establishes it, how it is enforced (the earliest stage that can catch it wins),
what a release build does if it is violated anyway, and the test that proves it
(`testing.md`). Referenced from `architecture.md` and every subsystem document.

Enforcement stages, earliest first: **construction** (types, structure, generated code — a
violation cannot be written), **gate** (`make check` fails), **converter** (the package build
fails), **runtime** (a check in release builds, with its error class), **debug** (an assertion
in debug builds only), **hardware** (only a PSP run can show it).

Traceability is generated and checked (T-TRACE-INV): `tools/gendocs.py` reads this file into
`docs/generated/invariants.md`; every test that proves an invariant names its ID in a comment
(`// INV-GPU-1`, `# INV-SCR-2`); the gate fails when an invariant has no test naming it, or a
test names an ID that does not exist.

An invariant whose enforcement is weaker than it should be is marked **GAP**; the findings are
listed at the end.

## Layering and architecture

| ID | Statement | Owner | Enforced | Release on violation | Test |
|---|---|---|---|---|---|
| INV-ARCH-1 | No file under `engine/` or `converter/src/utsusemi/{ir,psp}` names BGI vocabulary or reads a BGI format; every BGI constant reaches the runtime as package data or as op values | `tools.lint` (A-BGI-1, A-DEP-2) | gate | n/a (build time) | T-LINT. **GAP**: an op whose semantics copies a BGI quirk is not machine-detectable; review against ADR-0002 |
| INV-ARCH-2 | The runtime include graph ⊆ `spec/modules.toml` `deps`; no edge to a higher layer; no cycle | `tools.lint` (A-DEP-1) | gate | n/a | T-LINT |
| INV-ARCH-3 | Each firmware API family is called from exactly one layer-1 module, with the two exemptions of architecture.md §2 | `tools.lint` (C-MOD-2) | gate | n/a | T-LINT |
| INV-ARCH-4 | Every module, op and mechanism names an ADR that exists, and every ADR names what it governs | `tools.lint` (A-ADR-1) | gate | n/a | T-LINT, T-SPEC |

## Data and identity

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-DATA-1 | The repository contains no game byte and no game text | `tools.lint` (G-DATA-1) | gate; data-check searches every profile string in all game texts | n/a | T-LINT, T-UNIT-PY, T-DATA-ALIGN |
| INV-DATA-2 | Every reference in the package resolves to an asset of the right class (asset operands, text ids, unit ids, labels inside their unit, ids inside asset headers and unit tables) | `psp.pack` | converter: the pack writer re-reads the package with the generated decoders; runtime: class vs operand type in the decoder, range in `pack` | fatal `US_E_VM_BAD_OP` / `US_E_PACK_ASSET` with the site key | T-SYNTH-PKG, T-CODEC, T-DATA-CONVERT |
| INV-DATA-3 | Nothing that outlives a build stores a per-build id: saves, the seen registry and the backlog hold site keys (no `sub`, no table index), asset keys, curve keys and canvas-unit values; a save made with one build restores an identical state digest in a build that changes layout, stored scales, curve order and helper ops | `save` | construction (`[save.*]` has no field for an id); gate: cross-build test | an unknown key → `US_E_SAVE_REVISION`, never a wrong state | T-SAVE-XBUILD |
| INV-DATA-4 | The publishable profile holds only identifiers, keyed hashes, offsets, coordinates and our words, and nothing in the repository lets anyone derive the hash key | `bgi.profile` | construction (schemas without a text field; key derived from unpublished bytes); gate: schema tests and the key test | n/a | T-UNIT-PY, T-DATA-ALIGN |
| INV-DATA-5 | Every instruction decodes: known opcode, exact operand count, enums in range, labels inside the unit, variable indices inside `[limits]` | `gen` | construction (generated encoder); converter: decode-back; runtime: validating decoder | fatal `US_E_VM_BAD_OP` / `US_E_VM_BAD_HEADER` | T-CODEC, T-SYNTH-PKG |
| INV-DATA-6 | Every census command maps to ops or to a conscious refusal (<!-- gen:count:coverage.commands -->137<!-- /gen:count:coverage.commands -->/137 [s1:jp/census/census.json#totals.distinct_commands=137]) | `bgi.lower` | gate (coverage tokens = the profile's judgement tokens); data-check (= the census) | n/a | T-SPEC, T-DATA-CENSUS |
| INV-DATA-7 | An asset key identifies exactly one content: (archive, entry, content hash) for source assets, (kind, parameters, source keys) for derived ones; a shadowed entry resolves to the one BGI loads | `bgi` | converter (duplicate keys or a shadowed entry referenced fail the build) | n/a | T-UNIT-PY, T-DATA-CONVERT |
| INV-DATA-8 | The b5c9493c052f25d7 cross-file alignment yields the verified counts (712 lines [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#files.b5c9493c052f25d7.counts.msg.jp_units=712]; 712 line hashes [s1:facts.json#kohd.af_hashes_in_extra=712] and 516 [s1:facts.json#kohd.af_voices_in_extra=516] of 516 [s1:facts.json#kohd.af_voiced=516] voices found in `extra`; paired 516 by voice [s1:facts.json#kohd.af_paired_by_voice=516] and 196 by line hash [s1:facts.json#kohd.af_paired_by_hash=196], 712 with KoHD English [s1:facts.json#kohd.af_with_english=712]) | `bgi.align` | data-check | n/a | T-DATA-ALIGN |

## Memory

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-MEM-1 | After boot nothing allocates: no heap call exists in the runtime, and arena allocation after `us_mem_seal()` is impossible | `mem` | gate (`lint.py ban`, C-MEM-1); runtime check | fatal `US_E_MEM_SEALED` | T-UNIT-C, T-SMOKE |
| INV-MEM-2 | The VRAM regions are disjoint and inside 2 MiB [s:vram:meta.total_bytes=2097152], every effect has its own space but R2, which the passes using it time-share, each within its pass (pass 4's coverage composites and pass 8's blur, ruling W4-R23), and only SNAP lives across frames | `vram` | construction (`spec/vram.toml`); gate (T-SPEC) | n/a | T-SPEC, T-RENDER-REC |
| INV-MEM-3 | At every frame the pinned pictures plus the planned in-flight preloads fit `pool_floor_blocks` | `ir.preload` | converter; runtime pool check | fatal `US_E_MEM_POOL` (should be unreachable) | T-DATA-CONVERT, T-HW-PERF |
| INV-MEM-4 | Code image ≤ 2 MiB; every arena of the manifest plus the script arena floor plus the pool floor fit the RAM at boot | `app` | gate (generated budget, ELF size after link, each runtime EBOOT's image leaving the planned pool: `tools/psp.mk`); runtime boot check | fatal `US_E_MEM_BUDGET` at boot | T-SPEC, T-SMOKE |
| INV-MEM-5 | No thread stack overflows | `sys` | gate (`lint.py stack` with external budgets); runtime high-water marks | n/a (logged) | T-LINT, T-HW-PERF |
| INV-MEM-6 | Every asset fits its slot: a tile in one block (payload + gutters), a clip in its granules within the clip region, a unit block within the script arena floor | `psp.pack` | converter | n/a | T-SYNTH-PKG, T-DATA-CONVERT |

## GPU

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-GPU-1 | At most one destination-alpha owner per frame; a newer owner forces the older to its end | `scene` | construction (forced-end rule, render.md §3.2) | n/a (never fatal) | T-RENDER-REC, T-SB01 |
| INV-GPU-2 | In a rule frame the alias alpha pass precedes every colour draw, and nothing writes alpha after it | `render` | construction (fixed pass table) | n/a | T-RENDER-REC, T-HW-REG |
| INV-GPU-3 | Dither is off for the whole session | `gpu` | construction (the only GE init path); gate (`lint.py api`) | n/a | T-HW-REG |
| INV-GPU-4 | Every buffer shared between the CPU and a device is synchronised in the direction of use (writeback before a device reads, invalidate before the CPU reads), and every texture written in the frame is flushed or synced before it is sampled | `sys` | construction (`us_dma_buf_t`, `us_gpu_tex_bind`); gate (`lint.py api`) | wrong pixels/samples | T-HW-REG. **GAP**: PPSSPP does not model cache staleness, so only the PSP can catch a miss |
| INV-GPU-5 | The transition snapshot holds the scene band before effects and before the window band | `render` | construction (pass order) | n/a | T-RENDER-REC, T-PIX |
| INV-GPU-6 | No draw minifies a texture below ½ of its variant; magnification happens only beyond native resolution | `ir.scale` | converter (scale pass over every frame); debug log in `render` | slight aliasing (logged) | T-DATA-CONVERT |
| INV-GPU-7 | No GE pass samples the buffer it renders into (blur bands alternate, the filter band and magnify read copies, SNAP is a copy), but branch A of the colour filter, whose tiles ADR-0029 filters in place (exact on the PSP alone, its texture cache keeping a tile across the three palette passes) | `fx` | construction (static allocation, render.md §7–§8) | n/a | T-RENDER-REC |
| INV-GPU-8 | No VRAM content other than SNAP during a transition is needed by a later frame | `vram` | construction | after sleep or a dialog at worst a transition jumps to its end | T-RENDER-REC, T-HW-SYS |
| INV-GPU-9 | A cache block is reused only after the GE has completed the last display list that samples it | `cache` | construction (fence stamp per block) | n/a | T-RENDER-REC (models list lifetimes, critic SB-07) |

## Timing

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-TIME-1 | No file IO on `us_main` after boot (resume reopen included) and no blocking call on `us_audio` except output and decode | `loader` | gate (`lint.py api`, `lint.py thr`); runtime: a `US_ASSERT` in `io` (the main thread after the seal) | fatal `US_E_ASSERT` | T-LINT, T-UNIT-C, T-SMOKE |
| INV-TIME-2 | A stream refill waits at most one 64 KiB chunk read [s:modules:runtime.io.params.chunk_bytes=65536], and a ring asks for a refill while it holds ≥ 8 s of audio [s:modules:runtime.audio.params.ring_refill_below_s=8] | `loader` | construction (priority classes, chunking, separate rings; a refill posted while a preload reads below main raises the loader to its own priority); gate (scheduling test with a slow fake `io`) | an underrun plays silence, counted | T-UNIT-C, T-HW-PERF |
| INV-TIME-3 | Every frame's GE work ≤ 14.0 ms p99 [s:cost-model:budget.ge_frame_p99_ms=14.0]; on a missed vblank the previous frame is shown again, time advances by the vblanks elapsed, the miss is counted; logic is never skipped | `ir.cost` | converter (cost model over op-ordered active sets, remedies of render.md §6); hardware counters | a stutter, counted | T-DATA-CONVERT, T-HW-PERF, Check 3 item 3. **GAP until Check 3**: the synthetic worst frame is estimated over budget; the remedies are specified |
| INV-TIME-4 | One VM step stays within its op cap and time budget | `vm` | construction (`us_vm_run(op_cap, budget_us)`); gate | the step yields | T-UNIT-C |
| INV-TIME-5 | A mixer grain is processed in less than its 23.2 ms [s:modules:runtime.audio.params.grain_ms=23.2] | `audio` | hardware ([r:audio:audio.mix.r.333.proc_us.p99=5898] µs measured) | an underrun, counted | T-HW-PERF |
| INV-TIME-6 | A sway's strip costs the main thread no double-word sum and no division a row (a row the screen's edge cuts takes its texture coordinate by the reciprocal of its width, divided out once while that width stays): each screen row's span in each tile column from single-word sums of the row's skew and the tile's edge (each split into whole sixteenths and the rest), the strips handed to the GE in runs as they are made, a culling grid read only where a layer above covers the tile's rows (render.md §8) | `render` | construction (`render_draw.c`); gate (host work counters) | a CPU-long frame: the previous frame is shown again, the miss counted | T-UNIT-C, T-HW-PERF |
| INV-IO-1 | Every `PRELOAD`'s planned load completes before its deadline under the planning throughput, and in-flight bytes never exceed the free pool | `ir.preload` | converter | a residency stall (logged) | T-DATA-CONVERT, T-HW-PERF |

## Script semantics

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-SCR-1 | A staged change is never drawn before the commit that applies it | `scene` | construction (batch apart from the live state) | n/a | T-RENDER-REC, T-PIX |
| INV-SCR-2 | Skip mode reaches the same state as normal play at every CHOICE and unit end, under the relation of script.md §10 (committed target state; music channels by asset, target volume, playing) | `play` | construction (audio fades collapsed in skip); gate and data-check | n/a | T-SKIP-EQ, T-SB02 |
| INV-SCR-3 | Load restores the state at save time under the relation of script.md §10, except the line's voice and the particle/rain fields | `save` | gate | n/a | T-SAVE-RT, T-SAVE-XBUILD |
| INV-SCR-4 | Given the package, choices, input policy and seed, the host and PPSSPP produce identical traces (site key, op, frame) | `play` | construction (one time rule, computed voice ends, no wall clock in layers 0–4) | n/a | T-HOSTRUN, T-SMOKE |
| INV-SCR-5 | Each source command yields at most one resumable op; saves happen only at resumable ops | `bgi.lower` | converter; runtime (the save menu is enabled only at resumable waits) | n/a | T-UNIT-PY, T-SAVE-RT |
| INV-SCR-6 | No register is live across a waiting op | `bgi.lower` | converter (liveness over the IR) | n/a | T-UNIT-PY, T-SAVE-RT |
| INV-SCR-7 | The time operand of a visual op is zero exactly when skipping, or when the player can act and effects are off in the config and `force_effects` is off | `play` | construction (one function computes it) | n/a | T-UNIT-C |
| INV-SCR-8 | Input reaches the VM only with `player_control` on and no menu, backlog or dialog open (the auto toggle, the player's setting, whatever `player_control`); a click during a non-clickable wait is discarded | `play` | construction | n/a | T-UNIT-C |
| INV-SCR-9 | A residency stall commits the step's side effects once, never draws a missing asset, and holds the clocks until delivery | `play` | construction (script.md §8) | n/a | T-STALL |
| INV-SCR-10 | A commit draws the old state and copies SNAP in frame k and applies the batch (camera included) in frame k + 1; a commit during a transition forces it to its end first | `scene` | construction (render.md §3.1) | n/a | T-RENDER-REC, T-SB01 |
| INV-SCR-11 | Every BGI command that blocks is followed by a `WAIT_FX` (or carries its op's own wait), so the op order — and with it every effect overlap — matches BGI's | `bgi.lower` | converter (from `blocks` in the coverage map); gate (coverage map check) | n/a | T-SPEC, T-TRACE |
| INV-SCR-12 | A menu or choice drawn from the copy's art (ruling LR-261) is drawn only from pictures resident that frame: until all of a screen's are, the last frame stays on screen for at most `runtime.ui.params.art.wait_frames` frames and then the menu is its provisional list, and the choice is drawn as nothing and takes no press; a choice is its pictures only when every option has one the cache takes, its texts otherwise | `ui` | construction (ui.md §2) | the provisional list, the texts | T-UNIT-C |
| INV-SCR-13 | The gallery offers a CG entry only once one of its pictures was shown by an original command of the game (that command's bit set in the seen registry, ADR-0075), a scene replay only once its global flag is set, and its viewer shows only an entry's pictures so seen, in the list's order; the title shows its Extra button only once the gallery's global flag is set (ui.md §2 Gallery) | `ui` | construction (the definition's per-picture command bits, the converter's from the lowered units) | a locked entry drawn as its frame alone, no press taken | T-UNIT-C |

## Text

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-TXT-1 | Every backlog entry replays exactly the voice assets its line's messages took, in their order (none, one or more), each found by key after any re-layout | `text` | construction (entries hold MSG site key + voice asset keys) | n/a | T-UNIT-C, T-SAVE-XBUILD |
| INV-TXT-2 | A message the layout split over pages shows each page and ends on its last, its one voice not restarted; in auto mode each page but the last waits its share of its reading unit's auto wait on the one cadence (a message without wait borrowing the next waiting message's, which gives the time the shares took back) and at least its own text's auto delay once typed (the excess added time, which nothing gives back; all of the hold where no auto wait follows before the player's wait), so the runtime and the timeline turn its pages and end the unit at the same µs (text.md §5, rulings LR-87, LR-94, LR-98) | `play` | construction (play_msg.c and `ir.messages` on the one cadence) | n/a | T-HOSTRUN, T-UNIT-C, T-UNIT-PY |

## Audio

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-AUD-1 | Loops are sample-exact: a stream plays loop_start..loop_end−1 then loop_start with no gap or repeated sample; a SAS loop decodes identically on every pass | `audio` | gate (seek plan with a fake decoder; VAG fixed-point test) | n/a | T-UNIT-C, T-UNIT-PY, T-HW-REG |
| INV-AUD-2 | The voice end auto mode uses is `start + duration` on the session clock everywhere; the SAS end flag agrees within one grain on the PSP | `audio` | construction; hardware | auto advances by the computed end regardless | T-HW-REG |
| INV-AUD-3 | At every frame at most the measured number of streams decode (5 [s:modules:runtime.audio.params.stream_decoders_max=5], Check 3 item 10's) — skip mode by collapsing fades, normal play by the degrade rule (the lowest-gain tail stops); SAS ≤ 32 voices [s:modules:runtime.snd.params.sas_voices=32] | `audio` | construction; converter lists degrade sites | a fade tail cut short (logged) | T-DATA-CONVERT, T-SB02 |
| INV-AUD-4 | All PCM in the package is 44.1 kHz [s:formats:meta.pcm_rate_hz=44100] | `psp.pack` | converter; runtime assert | fatal `US_E_ASSERT` | T-SYNTH-PKG |
| INV-AUD-5 | A line's voice starts no later than one grain after its `VOICE_PLAY` and not after its MSG starts typing | `audio` | construction | n/a | T-HW-PERF |
| INV-AUD-6 | A SAS volume ramp whose time allows it steps by at most 1/64 of full scale per grain [s:modules:runtime.audio.params.sas_volume_step_den=64]; a ramp such steps could not finish in its time steps once per grain by its own share, and an instant change applies at once, so neither ends late (ruling W4-R8: 10 [s1:ir/timeline.json#route.normal.steep_ramps=10] steep ramps at 2 [s1:ir/timeline.json#route.normal.steep_ramp_sites=2] sites and 26 [s1:ir/timeline.json#route.normal.instant_changes=26] instant changes at 7 [s1:ir/timeline.json#route.normal.instant_sites=7] sites in normal play); fade-outs are ADSR releases, and a play's fade-ins from silence are ADSR attacks (ruling W4-R7; every one, Check 3 item 7c, ruling LR-148); stream ramps are per sample | `audio` | construction | n/a | T-UNIT-C, Check 3 item 7c |

## System

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-SYS-1 | A power loss or card removal during an autosave leaves the previous or the new record loadable, and "newest" means the higher generation | `save` | construction (A/B + generation + CRC) | the older record is loaded | T-UNIT-C, T-HW-SYS. **GAP**: an interrupted manual overwrite loses that slot (detected, reported) |
| INV-SYS-2 | After sleep the session continues: same scene, audio at its recorded sample, reads without error | `app` | hardware | depends; the Stage 0 pattern survived ([r:check2:sys.sleep.survives_sleep=pass]) | T-HW-SYS, Check 3 item 6 |
| INV-SYS-3 | A removed Memory Stick shows the retry screen within 1 s [s:modules:runtime.loader.params.card_removed_notice_s=1] of the first failed read; the same card resumes the session; another package is a fatal mismatch | `loader` | gate (error path with a fake `io`); hardware | retry screen / `US_E_PACK_MISMATCH` | T-UNIT-C, T-HW-SYS |
| INV-SYS-4 | The exit path after HOME waits for nothing but a save write already in flight | `app` | construction | n/a | T-HW-SYS. **GAP**: the firmware's deadline is UNVERIFIED |
| INV-SYS-5 | A main-loop stall of 10 s [s:modules:runtime.diag.params.watchdog_timeout_s=10] awake time ends in a crash record and a return to the XMB | `diag` | construction; gate (watchdog logic test) | crash record, exit | T-UNIT-C, T-HW-SYS |
| INV-SYS-6 | While a system dialog runs, frames keep coming at 60 fps [s:modules:runtime.app.params.frame_rate_fps=60] with the clocks held | `app` | construction | n/a | T-HW-SYS |
| INV-SYS-7 | The display never dims or auto-sleeps while the game plays by itself (auto, skip, movie) | `app` | construction (power tick) | n/a | T-HW-SYS |
| INV-SYS-8 | A save of another format version or JP revision is refused with a message, never read in part | `save` | construction (the format and section versions checked before any section is read; every section checked, its keys looked up, before any is applied) | `US_E_SAVE_REVISION` | T-UNIT-C |
| INV-SYS-9 | The clock is 333/333/166 [r:bench:clock.333.cpu_mhz=333] [r:bench:clock.333.bus_mhz=166] after boot and after every resume (re-asserted and read back) | `sys` | construction; runtime read-back | a logged notice | T-HW-SYS |
| INV-SYS-10 | A run the program ends itself (HOME's quit; a test entry's own end, `us_app_quit`: the frame-counter build's scripted QUIT and its end after a direct session) hands the PSP back only through the exit path: when it leaves, the mixer's thread has returned, the loader has parked with every file closed and the GE has drained, so no thread of the program is inside a firmware call; started from the XMB it then exits, and a link run (PSPLink's `ld`) never exits but gives everything back and unloads itself (`engine/tests/psp/linkend.h`, ruling LR-257: PSPLink's reset on exit suspends every user thread where it stands and reboots from the card, and a loader left reading the card then left PSPLink silent, ruling LR-256) | `app` | construction (the exit path); gate (the host tests of both entry ends and of the link run's way; the PPSSPP smoke's `quiet` and `link` rows and its link run's unload through PSPLink's `ld` in the emulator, `tools/slice.py hwcheck`) | n/a | T-UNIT-C, T-HW-PERF |
| INV-SYS-11 | Each utility run of the safe point's save of the system record starts only in a frame `play` calls still for the next `still_horizon_frames` vblanks (its utility's start-up costs a frame the screen then does not show), or when something waits for the request, or after `still_wait_frames` frames; each start counted by why (system.md §1, ruling LR-296) | `save` | construction (`us_save_still`, app's word); host tests (the start only on the word, the bound and the urge counted; at the loop, the frames from the start through the horizon one picture by the host model); hostrun's `stillcheck` on real sessions (no frame called still changes within the horizon) | the start at the bound, counted | T-UNIT-C, T-HW-PERF |

## Converter and provenance

| ID | Statement | Owner | Enforced | Release | Test |
|---|---|---|---|---|---|
| INV-CONV-1 | The same inputs give byte-identical packs, whatever the hash seed | `common` | gate (`lint.py det`, synthetic double build); data-check | n/a | T-REPRO-SYNTH, T-REPRO |
| INV-CONV-2 | A build records every input and refuses an external tool whose version differs from the pin | `common` | construction (`common.run`); gate | the build stops | T-UNIT-PY |
| INV-CONV-3 | Every page fits its text area and every positioned text fits the screen | `ir.layout` | converter | n/a | T-DATA-CONVERT |
| INV-CONV-4 | A T8 picture decodes to exactly its 8888 source | `psp.texture` | construction; converter (decode-back) | n/a | T-UNIT-PY |
| INV-CONV-5 | The decoder of CompressedBG pictures and BF_Movie frames keeps its exact output on every game file (the R-1 rewrite equalled the decoder it replaced) | `bgi._native` | every data-check (the decode digest of each copy, from its inventory, against the game profile's `decode.json`: `align --check`); the rewrite against the old decoder once | n/a | T-DECODE-ID |
| INV-CONV-6 | Every message shows the page its layout put it on, on every path through its unit (both sides of every branch, the skip-only ones among them): a page is bound, it reveals within that page and not below what the page shows, and every path brings it the same page state (ruling LR-245) | `ir.layout` | converter (`ir.pageflow.check` on every laid-out unit) | n/a | T-UNIT-PY, T-DATA-CONVERT |
| INV-PROV-1 | No runtime or converter code is derived from GPL sources; GPL source pointers appear only in the analysis notes and the provenance records | `tools.lint` (L-CR-2, L-CR-5) | process (L-CR-1) + gate for the pointers | n/a | T-LINT. **GAP**: derivation itself is not machine-checkable |
| INV-PROV-2 | The EBOOT links no LGPL object (no `libpthread`/`libpthreadglue` in the link map) | `tools.lint` (C-THR-4) | gate (`lint.py link`) | n/a | T-LINT |

## Findings against this design (from the GAP marks)

1. INV-ARCH-1: semantic leakage of BGI quirks into op semantics can only be reviewed.
2. INV-GPU-4: cache-coherency mistakes are invisible in PPSSPP; T-HW-REG must run after every
   change to `gpu`, `fx`, `render`, `audio`, `snd`, `sys`.
3. INV-TIME-3: the synthetic worst stacked frame is estimated above budget; Check 3 item 3 on the
   real worst frames sets the constants, the remedies apply in both branches.
4. INV-SYS-1: an interrupted overwrite of a manual slot loses that slot.
5. INV-SYS-4: the firmware's exit deadline is unknown.
6. INV-PROV-1: clean-room provenance is a process, not a check.
