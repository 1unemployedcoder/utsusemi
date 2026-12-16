<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Resources: package, index, loader, cache, preload, budgets

Modules: runtime `pack`, `loader`, `cache`, `io`; converter `ir.preload`, `ir.budget`,
`psp.pack`. ADRs: 0022, 0025, 0028, 0056, 0057, 0085, 0087, 0090. Formats: `spec/formats.toml`.
Invariants: INV-DATA-2, INV-DATA-7, INV-IO-1, INV-MEM-3, INV-MEM-4, INV-MEM-6, INV-TIME-1,
INV-TIME-2 (`invariants.md`).

## 1. Measured IO (Stage 0, through the Photofast adapter)

| Fact | Value |
|---|---|
| sequential read, requests of `1024 * 1024` bytes (`bench/src/ms.c:208`) | [r:bench:ms.333.seq1m.sync.mibps=16.119] MiB/s |
| random reads of `64 * 1024` bytes plus up to `448 * 1024` (`bench/src/ms.c:119`) | [r:bench:ms.333.rand.sync.mibps=14.272] MiB/s, latency p50 [r:bench:ms.333.rand.sync.lat_us.p50=20402] µs, p99 [r:bench:ms.333.rand.sync.lat_us.p99=33271] µs |
| `open()` | p50 [r:bench:ms.333.open.open_us.p50=7439] µs |
| a read of `ALIGN_RAND` bytes right after open (`bench/src/ms.c:17`, `:169`) | p50 [r:bench:ms.333.open.read2k_us.p50=3798] µs, p99 [r:bench:ms.333.open.read2k_us.p99=6904] µs |
| write | [r:bench:ms.333.write.mibps=13.344] MiB/s |

Measured after Stage 0 on the owner's PSP-3000 (firmware `0x06060110`, ARK-4, 2026-12-07): the firmware lets a
program hold 10 [s:modules:runtime.io.params.firmware_open_files=10] descriptors open at once; the next `sceIoOpen` returns `0x80020320`. A probe build of
the Check 3 program opened one file on ms0 again and again before the package; PPSSPP refused none of the same
probe's opens, so only the PSP shows the limit (the Check 3 program's first run on it stopped at boot: the packs
held every descriptor and the results file could not open). Check 3's fourth run records the limit as the program read it
(10 [r:check3_20261207_212453:c3.io.firmware_open_files=10]); the value lives in `spec/modules.toml` with this provenance, and the host
port enforces it (§3).

Measured by Check 3 item 8 on the PSP (its fourth run, beside the real load; branch 8B, ruling LR-148): 64 KiB [s:formats:meta.block=65536] tile reads
at random sector-aligned offsets of a 1 GiB [s:tests:check3.item8.pack_file_bytes=1073741824] pack file run at
9.677 MiB/s [r:check3_20261207_212453:c3.item8.random.milli_mib_s=9677] (per read p50 6188 µs [r:check3_20261207_212453:c3.item8.random.read_us.p50=6188],
p99 7868 µs [r:check3_20261207_212453:c3.item8.random.read_us.p99=7868], max 37706 µs [r:check3_20261207_212453:c3.item8.random.read_us.max=37706]),
runs of 8 [s:tests:check3.item8.run_tiles=8] consecutive tiles at 13.015 MiB/s [r:check3_20261207_212453:c3.item8.run.milli_mib_s=13015]:
below Stage 0's random reads above, which read more per request. Planning throughput for the preload plan:
7.74 MiB/s [s:modules:converter.ir.params.preload_mib_s=7.74], the measured tile reads at a margin of
0.8 [s:modules:converter.ir.params.preload_margin=0.8], below 8 MiB/s [s:tests:check3.item8.rerun_below_mib_s=8], so the
working-set and preload checks ran again at it on the real package (check3.md item 8).

## 2. Package (ADR-0025, ADR-0056; adjudication H3f)

- One pack file per asset class (`script, text, font, ui, bg, cg, obj, fx, voice, se, music,
  movie`), split into parts above 1.875 GiB [s:formats:pack.part_max_bytes=2013265920]: a margin under the offset past
  which PPSSPP's file reads fail (ruling LR-64; the PSP's FAT32 allows 4 GiB − 1 per file
  [s:formats:meta.fat32_max_file=4294967295]), so the real package runs in the gate's stand-in. Voices are the only
  class over it, in two parts: 151 304 s of voice [s1:repro/a/budget.json#voices.seconds=151304.1]
  at 25 200 B/s [s:formats:asset.clip.adpcm_bytes_per_s=25200] (44.1 kHz [s:formats:meta.pcm_rate_hz=44100] ADPCM, 16 bytes [s:formats:asset.clip.adpcm_block_bytes=16] per 28 samples [s:formats:asset.clip.adpcm_block_samples=28]) in
  32 680 clips [s1:repro/a/budget.json#voices.clips=32680], 3.55 GiB [s1:repro/a/budget.json#voices.gib=3.55] as written (pass 10's budget, `ir.budget`).
- A change to one class re-copies only that class; no playthrough order is promised.
- Every pack: a 128-byte header [s:formats:pack.header.size=128] (magic, version, class, part, package id, CRCs), a dense index
  of 12-byte entries [s:formats:pack.index_entry.size=12] (sector offset, size, class meta), data aligned to 2048 bytes [s:formats:meta.sector=2048] (≤ 2 KB per
  asset [s:formats:meta.sector=2048]; with the packs' headers and indices 0.54 % [s1:repro/a/budget.json#card.padding_pct=0.54] of the package as written;
  unaligned speed was not measured).
- **Asset ids** (class 5 bits [s:formats:key.asset.class_bits=5] | index 27 bits [s:formats:key.asset.index_bits=27], dense per class, assigned by sorted asset key)
  exist only inside one build. **Asset keys** (ADR-0090) identify content across builds:
  `src:<archive>/<entry>:<content hash>` for source assets, `<kind>:<parameters>:<source keys>`
  for derived ones (variant-chain pictures, baked masks, flipbooks, diffusion variants, right-channel
  clips). The engine looks a name up only in the archives its command names - an archive pattern
  (`data02xxx.arc` for pictures, `data04xxx.arc` for voices, and so on) or one archive (the system
  pictures and programs, a movie's own archive) - in name order, the first entry of the name counting
  (measured on the project's reference engine - OpenBGI with this repository's patches, run as a black
  box - not on BGI itself, with archive names that differ only in their digits, as the copies' do; the
  profile records the rule, `converter/src/utsusemi/bgi/profiles/subahibi/archives.py`, and the converter
  refuses a group holding two names that differ only in case, which was not measured). The key is the
  entry the engine loads: the
  19 entries [s1:jp/inventory/inventory.json#totals.shadowed_entries=19] the JP copy holds behind an earlier archive or entry of every group that searches them, each
  with the content of the entry loaded instead [s1:jp/inventory/inventory.json#totals.shadowed_same_content=19], get no key and are not packed. Saves store keys; each unit block carries the keys
  of the assets it references.
- No compression (ADR-0057); the card has room: the package as written (each picture 8888, or T8 where its colours
  fit losslessly, R-8; voices ADPCM at 44.1 kHz [s:formats:meta.pcm_rate_hz=44100]) is 5.87 GiB [s1:repro/a/budget.json#card.total_gib=5.87] in
  13 pack files [s1:repro/a/budget.json#card.files=13], 11.3 % [s1:repro/a/budget.json#card.free_share_pct=11.3] of the card's 52 GiB free [s:modules:converter.ir.params.card_free_bytes=55834574848] (pass 10's
  budget, `ir.budget`, fails the build where the package does not fit).
- Integrity: header and index CRCs at boot; asset bytes are verified on the Mac against the
  build manifest (`tools/psp.sh verify`).

## 3. Loader (`loader`, thread `us_loader` 0x18; ADR-0022, ADR-0028)

- Two request rings, one per producer (main, audio). Every request's end is told where its requester
  names in the request, so nothing is routed between modules: a completion record on a ring the requester
  owns (the cache's pictures), or one more in a landing word only the loader writes, the requests naming
  one word read and counted in the order posted (a stream's refills). A full request ring refuses a post
  and the requester posts again later.
- Classes in strict priority: (1) stream refills — deadline = time until the ring runs dry;
  (2) needed now (a residency stall); (3) preload — deadline from `PRELOAD` (minimum reading
  time) mapped to the session clock. Earliest deadline first within a class.
- Every request is split into reads of ≤ 64 KiB [s:modules:runtime.io.params.chunk_bytes=65536] (adjudication H5-io); between two chunk reads
  the loader re-picks the queue head, so a refill waits at most one chunk read.
- The priority it reads at (lane CPUFRAME, ruling LR-269): a card read is the loader's own CPU on the PSP (its run
  time in a frame is the time its reads took), so a burst of preloads read above main took main's frames. A preload
  whose deadline leaves time is read below main, at 0x21 [s:modules:runtime.loader.params.preload_priority=0x21] (the
  value a thread below main ran at on the PSP: the background save's utility, ruling LR-225), in the CPU main leaves;
  the loader reads at its own 0x18 once the session time reaches the time it must start to land every preload due by
  that deadline at the plan's throughput, 8115 bytes a millisecond [s:modules:runtime.loader.params.preload_bytes_per_ms=8115],
  less a margin of 54386 µs [s:modules:runtime.loader.params.preload_due_margin_us=54386] (a vblank, since main tells
  the session clock and raises the loader once a frame, and the longest chunk read on the PSP, a chunk in
  flight). A refill, a read needed now and a promote raise it as they are posted, so a refill still waits one chunk
  read at most (INV-TIME-2); suspend and resume close and reopen the files at its own priority.
- Reads land directly in their destination (cache blocks, clip allocations, stream rings, the
  script arena), whole granules of a `us_dma_buf_t`, so nothing is staged; `io` writes each read's
  range back and drops it from the data cache (the CPU or a device may read it next, INV-GPU-4), and
  the loader posts the completion. No other CPU work.
- A destination block is handed to the loader only after the GE fence of the last display list
  that sampled it (render.md §11).
- Descriptors (ADR-0028): the packs share at most 6 [s:modules:runtime.io.params.open_files_max=6], the firmware's 10 [s:modules:runtime.io.params.firmware_open_files=10] (§1) less
  4 [s:modules:runtime.io.params.open_files_reserve=4] left to the rest of the program: a file the program writes (the Check 3 results, `perf.txt`: the frame-counter build's from main, the product's end record line from `diag`'s watchdog thread), the crash
  record's append on the fatal path, one the firmware opens on the program's behalf (a module load after boot's
  pack validation, the savedata utility; whether these draw on the same descriptors is not measured), and a
  held file (the Check 3 program's own test file, read beside the loader on another thread: `us_io_open_held`,
  never taken for a pack). `io` keeps every pack's path; a read whose pack has no descriptor reopens it
  (p50 [r:bench:ms.333.open.open_us.p50=7439] µs, §1), closing the least recently used, so pack and the loader never see the limit. The host port refuses
  an open past the firmware's limit with its code, so the host tests and the host runs meet it as the PSP does.
- Files: all packs opened at boot by main (allowed: boot); main asks for a suspend and a resume through a
  single-writer word rather than the ring, so a full ring never holds a resume back; on suspend the loader finishes its
  chunk and closes every descriptor (the Stage 0 reader did the same:
  [r:check2:sys.sleep.closes_on_suspend=1]); **on resume the loader thread reopens and seeks**
  ([r:check2:sys.sleep.reopens=2], 0 read errors after resume
  [r:check2:sys.sleep.read_errors_after_resume=0]) and checks the package id, while main holds
  the clocks; each read holds `scePowerLock` so a suspend never cuts a read in half
  (`bench/src/systest.c:523-530`).
- Errors: a failed read is retried 3 times [s:modules:runtime.io.params.read_retries=3], then `US_E_IO_READ` / `US_E_IO_MS_REMOVED`.

## 4. Cache (`cache`; ADR-0022, ADR-0057)

- A picture's head (its header, a T8's palette, its opaque-tile mask: the bytes before its first tile,
  at most one sector) lives in a slot of the cache's own table (`runtime.cache.params.pictures_max` slots,
  counted in the budget before the pool), its tiles in a chain of pool blocks; the loader reads both in one
  request.
- Pictures live in a pool of **64 KiB blocks** [s:formats:meta.block=65536]: one 8888 tile (128×128 texels [s:formats:meta.tile_8888.block_px=128]: 126×126 payload [s:formats:meta.tile_8888.payload_px=126]
  + 1-px gutter [s:formats:meta.tile_8888.gutter_px=1]) or one T8 tile (256×256 [s:formats:meta.tile_t8.block_px=256]: 254×254 payload [s:formats:meta.tile_t8.payload_px=254]) per block. Fixed blocks: no external
  fragmentation, O(1) allocation, one read per tile.
- Pool size: the planned pool, the budget's (below), which the converter's preload and working-set
  checks plan for, taken at boot from the largest free partition-2 block left after every other
  arena (each arena is its own allocation, so contiguity across arenas is never assumed); boot
  fails below the script header's `pool_floor_blocks`, the figure the converter's working-set
  check used. Ruling LR-301: the pool is never larger than the plan's, because blocks beyond it
  are only cache hits the plan never made, which set the product and the frame-counter build
  (whose image is larger) apart from the plan and from each other; every runtime EBOOT's link
  checks that its image leaves the planned pool by the budget's figures (`tools/psp.mk`).
- Residency: an asset is pinned while it is in the scene state (including the staged batch,
  SNAP's sources and every variant a frame draws) or in flight; unpinned assets are evicted
  least-recently-used first, after their GE fence. The runtime counts a picture as in the state while
  render needed it in this frame or the one before (the step's preloads run before this frame's needs,
  against the state the last frame drew); a `PRELOAD` with `pin_until_used` pins until the picture's next
  need, and its `release` (ruling W4-R16) cancels what of the read is still to come.
- `render` requests residency for the end-of-step state; `PRELOAD` requests ahead; a miss is a
  residency stall (script.md §8), never garbage.
- Volatile memory (4 MiB at 0x08400000, [r:mem1:mem.volatile_size=4194304]): the runtime does not use it and never
  locks it (ruling LR-149: no boot lock, no extra blocks; Check 3 item 6 found a locked partition switching the PSP
  off on sleep). `sys` keeps the release machinery for whoever holds it: it is handed to the firmware before every
  suspend and every savedata utility and locked again after them only where it was held (system.md §2 and §3).

## 5. RAM budget (authority: `spec/modules.toml`, generated into `docs/generated/modules.md`)

<!-- gen:ram-budget -->
| Item | Bytes | Source |
|---|---|---|
| application RAM (MEMSIZE=1) | 53 460 924 | [r:mem1:mem.app_ram_estimate=53460924] |
| code image (max) | 2 097 152 | `meta.code_image_max_bytes` |
| libc heap (newlib internals only) | 65 536 | `meta.libc_heap_bytes`, ADR-0039 |
| `sys`: threads, time, power/exit callbacks, clock, power lock and tick, volatile memory, data-cache writeback/invalidate for us_dma_buf_t, system parameters and module loads (sceUtilityGetSystemParam*, sceUtilityLoadModule) | 294 912 | `runtime.sys.ram_bytes` |
| `gpu`: GE init (dither off), display lists and their size, frame-buffer swap, vblank, the GE completion fence, the overlay slot between the fence and the swap (the system dialog's update), texture binding with flush/sync by origin, the draws (sprites, batches of sprites in one vertex array, rotated quads cut to the target, fills, copies) and the draw state of the passes (blend, logic operation, modulation and texel addition, palettes, scissor, the alpha alias), the last-resort debug text screen (pspDebugScreen) | 524 288 | `runtime.gpu.ram_bytes` |
| `snd`: SRC output channel, sceAudiocodec MP3 contexts, SAS core | 5248 | `runtime.snd.ram_bytes` |
| `diag`: log ring, frame/op counters, breadcrumbs, crash record, watchdog logic | 16 384 | `runtime.diag.ram_bytes` |
| `pack`: pack files: header validation, asset id -> (pack, offset, size, meta) | 524 288 | `runtime.pack.ram_bytes` |
| `loader`: loader thread: deadline-ordered queue, reads of at most 64 KiB, completions | 32 768 | `runtime.loader.ram_bytes` |
| `cache`: RAM residency of pictures on the block pool: pins, LRU, block release after the GE fence, residency stalls | 286 720 | `runtime.cache.ram_bytes` |
| `vm`: bytecode interpreter: decode, control flow, variables, call stack, wait state and the virtual clock; the script arena of unit blocks (estimate; the script header arena_floor rules per game) | 4 194 304 | `runtime.vm.ram_bytes` |
| `scene`: scene model: background, objects, camera, effects, window, tweens, staged batches | 65 536 | `runtime.scene.ram_bytes` |
| `text`: glyph atlases, page drawing (pages live in unit blocks), typewriter reveal, backlog ring | 1 736 704 | `runtime.text.ram_bytes` |
| `audio`: mixer thread body (layout R), streams, SAS clips, routing by format, loops, ramps, audio clock, resume | 11 790 656 | `runtime.audio.ram_bytes` |
| `save`: frames, checksums and stores the game and system save records (keyed by stable ids) whose sections the owning modules write through the `base` writer; slot metadata, generations, icon | 133 012 | `runtime.save.ram_bytes` |
| `play`: reading session: op handlers, normal/auto/skip, waits, preload, residency gating; the session's saves (capture at each resumable op, a load's resume) and the seen registry | 184 516 | `runtime.play.ram_bytes` |
| `ui`: menus and screens, input mapping, choice overlay, error screen | 1 102 848 | `runtime.ui.ram_bytes` |
| `shared:media` arena of `fx`, `video`: the particles never run during a movie; video's need is the larger | 2 414 592 | `meta.shared` |
| **sum before the pool** | **25 469 464** | the rows above |
| **picture pool** | **27 991 460 → 427 blocks** (the pool the boot takes: ruling LR-301) | application RAM − the sum, in blocks of `formats` `meta.block` |
<!-- /gen:ram-budget -->

Working set to fit, as built (`ir.residency`, `ir.preload`, wave 4, R-30): on the plan's sessions at each picture's stored scale and
variants as 8888, its crop chains and the per-frame span, the largest working set is
367 [s1:ir/timeline.json#preload.working_set.largest_blocks=367] blocks, a margin of
72 [s1:ir/timeline.json#preload.working_set.margin_blocks=72] blocks in the pool of
439 [s1:ir/timeline.json#preload.pool_blocks=439] blocks (the shared media arena sized by `video` since the GE composes cross-fades and moving masked
sprites, ruling W4-R23), with INV-MEM-3 holding at
every item (0 [s1:ir/timeline.json#preload.plan.inv_mem_3_violations=0] violations). INV-IO-1 holds at every item at
Check 3 item 8's planning throughput (check3.md item 8's 8B): no read is late (the loads queued ahead counted earliest
deadline first, below) and every use is loaded (0 [s1:ir/timeline.json#preload.plan.inv_io_1_violations=0] violations,
0 [s1:ir/timeline.json#preload.plan.inv_io_1_unloaded=0] uses no load serves, 0 [s1:ir/timeline.json#preload.plan.clip_preloads_without_room=0]
clip `PRELOAD`s without room). At that throughput the longer reads place the scene's voices' `PRELOAD`s earlier, so
the clip region holds more of them at once; ruling LR-161 sized it (audio.md §5) to the most the plan's sessions
hold, where the earlier region left voice plays read at their ops (rulings LR-148, LR-154, LR-158). Its cost is the
pool's: the blocks the larger region takes leave the margin above, the pinned and in-flight blocks staying within
the smaller pool at every item; on the PSP the boot takes exactly the planned pool (ruling LR-301), for which the
image and the script arena smaller than their budgets leave room. Pass 10's budget (`ir.budget`, R-7, R-8) measures the package as
written against those sizes: each of the 2 615 [s1:repro/a/budget.json#pictures.working_set_assets=2615] working-set pictures is stored in at
most the blocks pass 9 took it at (0 [s1:repro/a/budget.json#pictures.over_assumed=0] stored larger: one would fail the build; the alpha
crop and lossless T8 store 31 484 [s1:repro/a/budget.json#pictures.blocks=31484] of the 37 990 [s1:repro/a/budget.json#pictures.assumed_blocks=37990] blocks taken), so the working set checked here
bounds the real one at every frame; the font pack's 217 664 bytes [s1:repro/a/budget.json#font.bytes=217664] fit the text arena's atlas region of
1 572 864 [s:modules:runtime.text.params.atlas_bytes=1572864], and the script arena's floor is 4 114 432 bytes [s1:repro/a/budget.json#script.arena_floor=4114432] of
the 4 194 304 [s:modules:runtime.vm.params.arena_estimate_bytes=4194304] the RAM budget counts for it. The pool's margin is for preload and for the pictures stored above 3/8 [s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8] (ADR-0020); the
converter recomputes the working set per frame with real stored sizes, variants and the preload
plan, and fails the build when pinned + in-flight blocks exceed `pool_floor_blocks` at any
frame (INV-MEM-3). If the real figure does not fit, the remedy is a converter decision per site
(cropped high-resolution variant of the magnified region, or a later preload), never a runtime
surprise. The crop chain as built (`ir.scale`, `ir.draws`, `ir.crop`; ADR-0020, rulings W4-R16 and W4-R18 item 2): a
picture whose variants do not fit beside a frame's working set - one whose variant at its stored scale alone exceeds the
pool, and one pinned or preloading where pass 9 finds INV-MEM-3 broken, fed back to pass 6 through one round (ruling
W4-R19; a second round that names a picture the first did not fails the build) - stores each level of its usual chain
as the region the frames drawing from that level show (their union, widened by `converter.psp.params.resample_lobes`
texels at the level's scale, in the picture's own pixels), a level whose region is the whole picture staying whole;
derived key `crop:<x>,<y>,<w>,<h>,<halvings>:<key>`, `<halvings>` below the stored scale. A motion's frames between its
ends show what lies between the views at the ends of each level's stretch of it (a motion's end, or the frame at a
level boundary, at either end's position), and a shake's offset widens what its frames show; so a continuous zoom
draws, frame by frame, from the crop of the level it selects, and INV-GPU-6's check proves each level's region holds
what its frames show (the variant record carries its region: the packer's format, wave 5).

## 6. Preload plan (`ir.preload`; ADR-0022, adjudication H3c)

- For every asset use (pictures, clips, unit blocks before their `CALL`), the timeline gives the
  **minimum reading time** from each earlier op to the use (each message clicked through after
  its typing, waits honoured); the deadline is the least of it over every reading speed: a wait
  in between on a change started before the op, with a player's or a voice wait between them,
  counts nothing, since a slower reader may have let the change end (ruling LR-66, `ir.preload.Bounds`).
- `PRELOAD asset, deadline` is inserted at the latest op where
  `deadline ≥ 2 [s:modules:converter.ir.params.preload_read_factor=2] × (queued bytes ahead + asset bytes) / 7.74 MiB/s [s:modules:converter.ir.params.preload_mib_s=7.74] + 100 ms [s:modules:converter.ir.params.preload_slack_ms=100]`
  (queued ahead: every planned load due between there and the use, issued there or after, since the loader reads the
  one due first: ruling LR-154), and early enough
  that the bytes in flight never exceed the free pool (INV-IO-1). As built (`ir.preload`, wave 4): on every unit's
  sessions at the minimum reading time (callees first, choosers that together take every option of every choice, then
  the units holding a use no session planned or any item no session runs, and those calling them, from every state the
  replay enters them with, a session kept where it plans such a use or where the plan so far leaves a use on its path
  without its load, since another path's load of the same use does not serve it: rulings W4-R18, W4-R19, LR-109; on
  that clock a layer pins only the variants still ahead of its running motions, W4-R19's per-frame span; a rule
  transition's mask only until the transition ends, render drawing it only then, ruling LR-104; a diffusion's variants
  only at its full level, render.md section 8.1), a picture's use is where the working set first pins it (each variant its own asset; one the clock ended inside
  the item before is a use where an item pins it again, kept from there while the pool still holds it) and a clip's is
  its play (its buffer is the audio arena's: the mixer allocates it from its `PRELOAD`); every
  `PRELOAD` pins until its use (`pin_until_used`), and goes only in a unit whose run is still on the call stack at the
  use; an asset back soon after it left is kept (its `PRELOAD` where it left: it reads nothing); a pin whose use can
  no longer come is released explicitly (ruling W4-R16): `PRELOAD asset, 0, release` at the first op of every path from
  which no pinned use of the asset in that unit is reachable (its own control flow; a use inside a callee counts at its
  `CALL`; at the latest the unit's end), and the runtime unpins the asset there; a clip's `PRELOAD` goes only where the
  clip region has room on the planning run (this section's "never exceed the free pool", applied to the audio arena),
  room that leaves every earlier play its buffer (a play that finds none takes the last loads' first); a `PRELOAD`
  that finds none there goes to the first later op of its unit, before its play, where the region has room again, its
  deadline less the planning run's time between (the minimum reading's is no longer; ruling LR-154: room-aware), and a
  play left without one is a short use, counted with its site; what an op reads besides is a use too, so no op stalls on a read
  (rulings LR-34, LR-45): the header a voice's or a sound effect's play on a stream or a `MOVIE` reads its length
  from (play's head slots), the keyframe track of an `OBJ_TRACK` and the definition of a `MENU` unless play holds it
  already (its small slots), within play's slots at every op; the clip loads in use at once stay within the runtime's
  load entries (the mixer on the planning run); the loader is simulated earliest deadline first and
  every read must end by its deadline, every use must find its asset loaded, and pinned plus preloading blocks must fit
  the pool at every op (INV-MEM-3). Unit blocks (`ir.blocks`, rulings LR-7, LR-102): a callee's block is read onto the
  script arena's end the running unit's block is not at, above the blocks the level read ahead before (script.md
  section 2: a `CALL` enters its block where it lies and drops those read after it, those read before it parking under
  the callee; a return drops what the level holds), so its `PRELOAD` goes in the `CALL`'s lead-in (an item of the
  caller's unit from which every path reaches that `CALL` passing no other `CALL`, no `RET` or `END`) and, on a
  session, after the frame's previous `CALL`: at the latest such item where the rule above holds at the block's size,
  which the back end gives (the plan's hook, placed at the encoder's fixed point); where none does (a `CALL` right after
  a choice, a menu, a condition or another `CALL`), at the latest earlier item of the frame where it holds and that lies
  at or before the `PRELOAD` of every `CALL` it passes (the frame's walk goes on past the lead-in, the runs of the
  callees it entered skipped, to where any block fits or the frame's start), at one item the later-needed first; the
  earliest lead-in item where none does (the `CALL` stalls; none past the lead-in, where the block would only be held);
  where the walk reaches the frame's start with no such item, it goes on into the frame that entered it, from its
  `CALL` back, and the block is read there for the entered level (`PRELOAD_FOR`, script.md section 2, ruling LR-188).
  Such a `PRELOAD` is read on every path through its item, one that takes another branch too, until the level's next
  `CALL` or its return drops it; the blocks' reads are priced at the final sizes in the loader's queue (each session's
  loader run again with them and with the prefetch stack per frame, its passes over those items included: a read a
  `CALL` uses late for its deadline, or a picture's or clip's read they make late, fails the build), never in the pool
  (the arena floor holds them: `psp.pack.holding`), and a `CALL` whose block is not read by then is a residency stall,
  counted with its site, but before anything of the session is shown (no picture pinned, no message typed: the load
  phase below) a start's read, counted apart.
- Every session start - a root's, a unit's run as its own session, and at run time a save's load point - has a load
  phase (ruling W4-R16): before its first present it loads every asset whose use from the start comes sooner than its
  read allows (an extended start load, counted per session); late reads and short uses after that phase fail the build
  in every unit's run. The runtime's load phase generalises it to any load point: from a session's start or a load's
  resume to the first frame that shows something of the session drawn whole, its residency stalls are the start's
  reads, not stalls of normal reading (`play`, `cache`: not counted in diag's stalls).
- Skip compresses reading time to the IO limit; the residency stall rule keeps it correct. Skip mode takes no pin: a
  `PRELOAD` reads ahead unpinned (`play`), since the plan bounds the pins at its own pacing (INV-MEM-3) and in skip mode
  the uses a pin waits for may never come (the game's own tests of skip mode jump over them) while the reads fall
  behind; as it loads no clip ahead (`ir.mixer`'s skip run).
- Stage 3 criterion «Нет видимых загрузок»: zero residency stalls in normal reading, logged. The converter's side: on
  the minimum-reading sessions every use finds its load (`ir/timeline.json` `preload.plan.op_time_reads`, the uses no
  load serves by what they read, each a read at its op, fails the build).

## 7. VRAM

`subsystems/render.md` §4: one static allocation; every effect combination fits.
