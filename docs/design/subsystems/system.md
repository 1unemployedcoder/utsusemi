<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# System behaviour: saves, HOME, sleep, Memory Stick, power, errors, watchdog, clock

Modules: `save`, `dlg`, `sys`, `io`, `loader`, `diag`, `app`, `ui`. ADRs: 0006, 0017, 0050,
0051, 0052, 0053, 0054, 0075.
Invariants: INV-SYS-1..9, INV-SCR-3, INV-DATA-3 (`invariants.md`).

Sony's Technical Requirements Checklist for PSP titles is not available to us; the behaviours
below are the ones the firmware's own utilities and commercial titles exhibit, each stated with
its own reason so none depends on an unseen document.

## 1. Saves (ADR-0050, ADR-0051)

| Kind | Savedata mode | Directory (gameName + saveName) | When | Contents |
|---|---|---|---|---|
| manual save / load | `AUTOSAVE` / `AUTOLOAD` (no dialog: the save screen, the copy's, is ours; our "Saving…"/"Loading…" indicator) | `USEM00001` + `S01`…`S64` [s:modules:runtime.save.params.slots=64] | the save screen (in-game menu's Save and Load, the title's Load) | `[save.game]` (≤ 32 KiB [s:formats:save.game.max_size=32768]) |
| quick save / load | `AUTOSAVE` / `AUTOLOAD` (no dialog, our "Saving…" indicator) | `USEM00001` + `QA`, `QB` (alternating) | in-game menu | `[save.game]` |
| back to the last choice | in RAM only | — | taken automatically at every `CHOICE` (by `play`, from the capture it takes at the op's start) | `[save.game]` |
| system data | `AUTOSAVE` / `AUTOLOAD` (no dialog; at a safe point while the reading goes on, our "Saving…" indicator) | `USEM00001` + `SYSA`, `SYSB` (alternating) | boot (load); on leaving the config, at `END`, on return to title, after a game save (it names the newest), every 5 min [s:modules:runtime.save.params.autosave_interval_min=5] of reading while dirty, and at the next safe point when the battery reports low — always at a MSG wait | `[save.system]` |

- **The safe point's save does not stop the reading.** The system record saved at a MSG wait (the interval, the low
  battery, a game save to name) writes while the session plays on: the owners write its record at the safe point (their
  state of that moment, into `save`'s own buffer, which only the utility reads until it ends), the automatic mode shows
  no dialog and draws nothing, so the frames, the clocks and the player's input go on through it; the notice
  says "Saving…" (the card must stay in). A change the session makes meanwhile leaves the record due again; one that
  fails gives back what it had due (§4: the next safe point retries). One request runs at a time: one the player makes
  meanwhile (from the in-game menu) waits for it under the busy screen, `END`'s save likewise, and HOME's exit drops
  a request not yet started (INV-SYS-4). Every other request holds the clocks (§2). A stop at every such save would
  be a visible pause every few minutes that the original never makes.
- **It runs in the session's idle time.** Every utility run of that save (the reads of its pair it needs first too)
  starts the utility's threads below every runtime thread (`architecture.md` §5): at the Stage 0 priorities, above
  main, they preempted the frame for as long as they worked, every phase slower. So it takes only the CPU main, the
  loader and audio leave, which main's wait for the vblank and the GE leaves in every frame, and it ends: a save that
  needs C of the utility's CPU ends within the frames whose CPU left adds up to C after its start, plus its card time
  [d: frames = the least n with the sum over its first n frames of (vblanks · vblank period − main, loader and audio run
  times) ≥ C]; where main is busy that is later than at the Stage 0 priorities, and a request that waits for it waits
  that long. Every other request (a dialog up, or the clocks held, where the player waits for it) keeps the Stage 0
  priorities. The PSP probe measured both sets on the same session (ruling LR-225): below main the misses after each
  save's start nearly vanished, and every save ended.
- **Its start is spread over frames.** Every such save still missed its start frame on main's own run time (ruling
  LR-225); the cause was `dlg` asking the firmware for the system's language and confirm button at every utility start,
  each time most of a frame (ruling LR-229: the start's cost moved with those queries, not with the utility's start), so
  `dlg` reads them once at boot (neither can change while the program runs). The safe point's frame carries the owners'
  writing of the record alone (the state of that moment: what is saved does not move); the next frame seals it and
  starts the utility. The record is byte for byte the one the same state's save the player waits for writes. The PSP
  probe measures the start frames and the save's frames against the run before (UNVERIFIED until it has run).
- **Its utility starts on a still frame** (ruling LR-296, INV-SYS-11). On the PSP each utility start costs one frame:
  its start-up keeps main off the CPU for a burst longer than a frame, and the hand-over it delays lies a few frames
  after the start (lane SAVEKICK's reading of lane CPUFRAME's PSP windows, which refuted a block in the utility's
  per-frame update; the horizon's spec value carries the numbers). That frame is invisible when the screen does not
  change, so each utility run of this save (the reads of its pair too) starts only in a frame whose picture `play`
  guarantees for the next [s:modules:runtime.save.params.still_horizon_frames=8] vblanks (`us_play_still`: a MSG's
  wait whose typing has ended and which holds the session beyond them, by its auto advance's earliest return, an auto
  page turn or the player's confirm; nothing of the scene, its full-screen effects or the window's text moving, no
  deferred change, no skip), with no screen of `ui`, overlay of `app` or movie up (`app`'s word to `save` each frame,
  `us_save_still`). Something waiting for the request (the player's request under its busy screen, `app`'s own, the
  exit) starts it at once; else it waits at most [s:modules:runtime.save.params.still_wait_frames=600] frames and then
  starts anyway; each start is counted by why (`us_save_starts`; the frame-counter build's `ustart` rows). In auto mode
  the wait between two lines is such a stretch, from the typing's end to the auto advance (the host's measure of it and
  of how soon a due save finds one are in the bound's spec value). Skip mode never stills a frame (`us_play_still` is
  false while skipping), so a save made while skipping starts at the bound unless the skip stops first (skip-read at a
  line not seen, a choice). The "Saving…" notice shows from the safe point, through the wait. The host proves the word,
  never assumes it: its plan run models each frame's picture (`engine/tests/us_test_still.h`: the scene's views, the
  display list's GE calls by role, the window's text sprites) and reports every frame `play` called still whose
  picture changed within the horizon (`stillcheck`; none over the CPUFRAME window's session, while seeded errors in the
  word each showed changes). The hardware judge classes a dropped vblank whose screen did not move by that model as
  `still`, apart from the visible ones (`tools/slicekit/hw.py`).
- Parameters proven on the PSP (check2): secure version 0 [r:check2:sys.save.secure_version=0] with a fixed 16-byte game key [s:modules:runtime.dlg.params.game_key_bytes=16],
  product-code-shaped game name, upper-case save names, ICON0 144×80 [r:check2:sys.save.icon0_w=144] [r:check2:sys.save.icon0_h=80] stored-deflate PNG; auto and
  dialog round trips byte-identical ([r:check2:sys.save.auto_roundtrip=pass],
  [r:check2:sys.save.dialog_roundtrip=pass], [r:check2:sys.save.files_ok=pass]). Without the key
  every save failed with 0x80110388 (`bench/src/systest.c:41-60`).
- ICON0 = the scene as it was when the menu opened (read from VRAM through the uncached mirror,
  scaled to 144×80 [r:check2:sys.save.icon0_w=144] [r:check2:sys.save.icon0_h=80]); title = the game's name (`US_APP_GAME_TITLE`; no load
  request carries one, so a save made under another title loads); subtitle = the scene name; detail = comment,
  in-game date, play time. The scene name and the comment are the save list's strings (`formats.toml`
  `[text.strings]`: the text the `SAVE_INFO` ops set, UTF-8, keyed by the op's site), which ui finds by the site
  keys of play's info, so after a load too (ruling LR-74). The icon's look is Check 3 item 7e.
- **Generations** (INV-SYS-1): every record carries a `generation` taken from a counter in the
  system data that every save write of any kind increments. Quick save writes the older of QA/QB;
  quick load and system-data load take the valid record (magic, version, size, CRC32) with the
  higher generation (each record's header holds its size, so a load reads the record by it, whatever
  length the utility reports). So loading an old manual save, playing and quick-saving makes that quick save the
  newest (critic SB-10). Before it writes, a pair's save reads the saves of its pair the session
  has not seen and takes the next generation above every one it knows: the counter on the card
  lags the newest quick save when the power went before the system data followed it, and a
  generation given twice would make the pick ambiguous; a save of the pair the utility cannot read
  is not written over. A power loss mid-write loses at most that write. A manual slot
  interrupted while being overwritten is lost (its CRC fails and it is reported
  `US_E_SAVE_CORRUPT`); the save screen shows it as holding a save, so the next save there asks first.
- **The slot index** (the owner's decision of 2026-12-12: the copy's save screen, not the system's list). `save`
  keeps what each manual slot holds (`[save.system]` `slots`, its own section, optional so a system record of a
  build before it still loads): empty, valid with its generation, or unreadable (a save there whose record did not
  pass, never written over blind), the local time this build wrote it at (`sys`: the firmware's local clock) and its
  writer's info (ui's: the SAVE_INFO sites of the scene and the comment, which the screen's panel shows). The time and
  the info travel in the save too (`[save.game]` `slot`, save's own, optional): every read of a slot (the scan, a
  load, a snapshot) gives the index back what the save carries, so a slot learnt by a read, or one whose system record
  never followed its save (HOME saves nothing), is listed with its date (the owner's pass of 2026-12-18 saw a slot
  with none); a save of a build before that section is listed with no date. Every read and write of a slot corrects
  its entry. A system record without the index (an older build's, or none at all) leaves
  it unknown: the save screen's first opening reads every slot once (`US_SAVE_SLOT_SCAN`, one automatic load each,
  under "Loading…"; its time on the PSP UNVERIFIED, ruling LR-56's "many frames" per load) and the system record keeps
  the result from its next save. A save written to a slot just before a power loss, its system record not yet
  written, is in the index as it was before: the screen then shows the slot's old state until a read of it.
- **The snapshot.** The panel of the slot under the cursor shows its ICON0 (the frame on screen when the menu opened,
  at ICON0's size), read back by an automatic load of the slot with the utility's ICON0 buffer set (`US_SAVE_SLOT_ICON`; that
  the firmware fills it in the automatic load mode is UNVERIFIED on the PSP, PPSSPP does), checked to be the form this
  build writes (any other is no snapshot) and unpacked into an 8888 texture ui draws scaled. A request the player makes
  while a snapshot is read waits for it.
- **The list dialogs** (`LISTSAVE`, `LISTLOAD`) stay in `dlg` only for Check 3's items 6 and 7 (`engine/hwtest`): no path of
  the runtime opens a dialog of the system's.
- Keys, not ids (ADR-0017): positions are site keys, assets asset keys, curves curve keys,
  scales canvas units; a save from another JP revision is refused with `US_E_SAVE_REVISION`; a
  record whose `version` this build cannot read is refused with the same message class, never
  read in part (INV-SYS-8).
- Save is allowed only at a resumable op and when `MODE save_allowed` / `load_allowed` permit (each permits until a
  `MODE` sets it off, as `skip_allowed` does). A save taken in a resumable op's wait stores the state as of that op's
  start and resumes by running the op again (bytecode `resumable`), so `play` captures its sections (`position`,
  `scene`, `info`) at each resumable op's start and a save copies the capture; an op whose capture fails (an asset
  no unit block of its call stack keys, a return point whose `CALL` has no site, more state than the capture holds)
  offers no save. The converter rules out the first two (ruling LR-35): every `CALL` has a site keying its return
  point (`[key.site]` kind `CALL`), and each unit's key table keys every asset that may be live at its resumable sites,
  what its callers or a returned callee started included (`ir.saves`, a may-analysis over every path).
- Each section of the record is written and read by its owning module through the `base`
  writer interface (`[save.game].sections`); `save` only frames, checksums and stores it. The frame
  stores each section under a stable id (FNV-1a 32 of its `formats.toml` name) with its owner's
  layout version and its length; a load reads every section frame before any section, then lets
  every owner check its section, its keys looked up, before any owner applies one (INV-SYS-8).
- Continue (the title's) loads the newest game record (ruling LR-56: one automatic load takes many frames, so a scan
  of every save would hold the player for seconds). The system record names the newest game save, its slot and
  generation (`[save.system]` `newest`, `save`'s own): a game save that completes names itself, the system record
  following at the next safe point; Continue reads the save named and loads it when it is valid and of that
  generation. When none is named, or the one named is missing, broken or of another generation (a save written over
  it before its system record followed), `save` reads QA, QB and every manual slot and loads the valid record with
  the higher generation (INV-SYS-1), which it names. A newer save written to another slot just before a power loss,
  its system record not yet written, is not seen: Continue then loads the save before it, and the newer one stays
  in its slot for Load and Quick load. Check 3 item 11 measures one automatic load against T-PLAYALL's stall bound:
  within it (11A) Continue reads the save named when it is chosen; beyond it (11B) `save` reads that save while the
  title is shown, so choosing Continue applies a record already read.
- Restore (INV-SCR-3) is exact except the line's voice (restarts from its beginning) and the
  particle/rain fields (restart from their parameters) — ADR-0050. The session's sections need the call stack's unit
  blocks to look up their site offsets and asset keys, which are not resident when a record is read, so a game load
  runs in stages (ruling LR-35), every one before any section is applied (INV-SYS-8): every owner checks its section's
  structure and each site key's file and revision in the script directory; then the load's prepare (`play`'s,
  registered with `save`) reads the record's call stack into the script arena through the loader with the clocks held
  (a residency stall, script.md §8) over the running session's blocks, whose VM and scene state stay in RAM, and looks
  every key of the position, the scene, the info and the audio sections up in them. A key that fails refuses the load
  with `US_E_SAVE_REVISION` once the running session's blocks are read back where they were (the blocks the levels
  read ahead too), and that session runs on as if no load had been tried; else every section is applied, the
  session resumes in the blocks the prepare read, reads in the tracks the scene runs, and restores the scene and the
  session. The window's page is rebuilt from the ops before the resume op (text.md §6), and a load restarts the line's
  voice, its timing moved by the time from its play to the resume op's start. The backlog's entries come back as keys
  (text.md §6) and are found again in their units' blocks when the backlog view opens, the view waiting meanwhile. At a resume from
  sleep whose VRAM did not survive (§3, 6B) `us_play_transition_finish` ends a running transition at its end state;
  the session's timing runs on as it would have.

## 2. System dialogs

While a savedata or message dialog runs, the frame loop keeps running at 60 fps [s:modules:runtime.app.params.frame_rate_fps=60]: the scene is
redrawn from RAM each frame with the clocks held (no effect advances, the VM does not step), and
`sceUtility*Update` draws the dialog over it (INV-SYS-6). The automatic save of the system record at a safe point
has no dialog and holds nothing (§1): its update runs at the same point of the frame while the session plays on. No transition can be running (saves
happen only at resumable waits), and no VRAM region has to survive the dialog (render.md §4).
Every savedata utility, with its dialog or without (the automatic saves and loads), needs volatile memory: in
Check 3's third PSP run the save list did not open while the program held it. So `dlg` hands it to the firmware
before it starts the utility, whoever holds it, and it is locked again once the utility has shut down (unless a
suspend still needs it, §3); its contents count as lost (`sys` `us_sys_volatile_release`, `us_sys_volatile_retake`).

## 3. HOME, sleep and resume (ADR-0052, ADR-0027)

**HOME.** The exit callback (thread `us_cb`) only sets `EXITING`. The main loop, at the next
frame boundary: if a save write is in flight, it lets the utility finish (one 32 KiB write [s:formats:save.game.max_size=32768]); it
stops audio, has the loader close files, and calls `sceKernelExitGame`. Nothing is saved on exit.
Whether pad input reaches the game while the HOME menu is shown, and the firmware's deadline for
the exit callback, are UNVERIFIED; Stage 3's manual scenario checks the first.

**Suspend** (main at the frame boundary after `PSP_POWER_CB_SUSPENDING`; events observed on the
PSP: [r:check2:sys.sleep.suspends=1], [r:check2:sys.sleep.resumes=1]):
1. audio stops after its grain and records positions (audio.md §8);
2. the loader finishes its chunk (the read holds `scePowerLock`) and closes every descriptor;
3. the GE list in flight finishes; the clocks are held;
4. volatile memory, if held: whatever kept data there drops it, and the lock is released (branch 6B's
   order, whatever item 6 answers for its contents): the PSP-3000 does not suspend while the application
   holds it, it powers off (Check 3's second and fourth PSP runs, recorded by item 6; with it released the
   fourth run's PSP slept and resumed). A suspend and its resume seen at one frame boundary (main slept
   through the suspend) count what it held as lost too.

**Resume** (`PSP_POWER_CB_RESUME_COMPLETE`), the clocks still held until step 6:
1. `sys` re-asserts 333/333/166 MHz [r:bench:clock.333.cpu_mhz=333] [r:bench:clock.333.bus_mhz=166] and reads it back (INV-SYS-9);
2. the **loader thread** reopens the descriptors it closed (the packs share `runtime.io.params.open_files_max`,
   resources.md §3; the rest reopen at their next read), and checks every pack's header and the package id
   (a different card is `US_E_PACK_MISMATCH`) — main never does file IO after boot (INV-TIME-1);
3. audio re-creates codec contexts, re-inits SAS, refills and re-seeks the streams;
4. volatile memory the suspend released is locked again as the reopen settles, unless a savedata
   utility still runs (§2; it then follows the utility's end); its contents are lost, so whatever used it
   refills on demand;
5. VRAM — 6A (preserved): a running transition continues; 6B: it jumps to its end (its SNAP is
   gone); everything else is rebuilt every frame anyway (INV-GPU-8);
6. a movie restarts from the last IDR at or before its frame; the clocks resume.
Check 3 item 6 decides 6A/6B for VRAM; volatile memory is released before every suspend (step 4); the stream survived
sleep in Stage 0 ([r:check2:sys.sleep.survives_sleep=pass]).

## 4. Memory Stick removal

A read error makes `io` (on the loader thread) query the medium. Removed → `US_E_IO_MS_REMOVED`
retry screen within one second of the first failed read ("Insert the Memory Stick and press
{confirm}"); audio paused, clocks held. On {confirm} with a medium present, the loader reopens
the packs, checks the package id, and resumes the stalled requests (INV-SYS-3). During a save
the system dialog reports its own error; our autosaves report `US_E_SAVE_FAILED` and retry at the
next safe point.

## 5. Boot, memory size, clock, power

- **PARAM.SFO `MEMSIZE=1`**: ARK-4 then gives the maximum extra RAM, which is what the budget
  uses ([r:mem1:mem.app_ram_estimate=53460924]; `bench/README.md`, "Why two memory titles").
- **Boot**: a splash (the title logo from the UI pack) within one second while the packs open
  and the script directory loads; then the title screen.
- **Clock** (ADR-0006): `scePowerSetClockFrequency(333, 333, 166)` at boot and after every
  resume, read back ([r:check2:clock.333.as_requested=1] on the owner's PSP). If the firmware
  ignores it (an ARK-4 clock override), a one-time notice names the setting and the session
  continues (the frame budget is then not guaranteed; logged).
- **Power tick**: during auto mode, skip, movies and any stretch without input the main loop
  calls `scePowerTick(PSP_POWER_TICK_DISPLAY)` every 10 s [s:modules:runtime.sys.params.power_tick_period_s=10], so the screen never dims or sleeps
  while the game plays by itself (INV-SYS-7).
- **HOLD**: the firmware stops reporting buttons while HOLD is on; the game does nothing
  special (auto mode continues).
- **Low battery**: the firmware warns; the game saves system data at the next safe point; a
  forced suspend is handled as in §3.

## 6. Errors and the error screen (ADR-0053)

- Codes and messages: `spec/errors.toml` (severity retry / recover / fatal); `{confirm}` in a
  message is replaced by the glyph of the system's confirm button.
- Retry: a screen with the message; {confirm} retries the failed action.
- Recover: a short message in the UI (e.g. save failed), play continues.
- Fatal: the error screen drawn by `ui` with the pinned body atlas (if the font pack itself is
  unreadable, `gpu`'s debug text screen): message, code, site key if any, "press {confirm} to
  quit"; a crash record is appended to `ms0:/PSP/GAME/<title>/crash.txt` (code, site key,
  breadcrumbs, frame count, last 32 log lines [s:modules:runtime.diag.params.crash_log_lines=32]); then `sceKernelExitGame`.
- Firmware result codes are logged raw next to ours and never shown alone.
- The end record: every session's end, and the program's by HOME's quit or a fatal error, leaves one
  record of why it ended (the script's END, the root level's return, the player's title from the
  in-game menu, HOME, a fatal error with its code and the raw firmware code logged beside it), where
  (the unit the session started at, or a loaded record; the unit, word and file of its last op; the
  newest message's site; the scene's SAVE_INFO site) and when (the scene time, the play time, the
  suspends and resumes since boot), and diag's log holds each session's start and end beside the
  other notices. The product appends it as one line of key=value fields to
  `ms0:/PSP/GAME/<title>/perf.txt`; `diag`'s watchdog thread writes the line at its next wake, so
  the main thread waits for no card (C-THR-3), and the exit after HOME waits until it is written.
  The frame-counter build (T-HW-PERF) writes its `perf.txt` with the counters and the record's
  fields one a line instead, and diag's newest log lines in `diag.txt` beside it.

## 7. Watchdog (ADR-0054)

Thread `us_wdog` (0x10, the highest of the program, as in the bench): main writes a heartbeat
each frame and breadcrumbs (module, stage, site key) before risky calls; time asleep or inside a
system dialog's own wait does not count. No progress for 10 s [s:modules:runtime.diag.params.watchdog_timeout_s=10] of awake time → write the crash
record (`US_E_WATCHDOG`) and `sceKernelExitGame`. The bench's longest stall in a full owner run
was 344 ms [r:check2:watchdog.max_stall_ms=344]; the longest planned main-thread operation is the
boot load of the script directory, so 10 s [s:modules:runtime.diag.params.watchdog_timeout_s=10] cannot fire on a healthy run. The watchdog stays in
release builds.
