<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Script executor and bytecode

Modules: `vm` (interpreter, pure), `play` (op handlers, modes, waits), `gen` (decoders from
`spec/bytecode.toml`). ADRs: 0002, 0017, 0018, 0019, 0031, 0044, 0045, 0046, 0069, 0075, 0085,
0086, 0087.
Invariants: INV-DATA-3, INV-DATA-5, INV-SCR-1..10, INV-TIME-4 (`invariants.md`).

## 1. Language

Meaning-level ops ("show this page", "cross-fade this object", "commit through this mask"),
<!-- gen:count:ops -->73<!-- /gen:count:ops --> of them, defined in `spec/bytecode.toml`; the BGI census maps onto them <!-- gen:count:coverage.commands -->137<!-- /gen:count:coverage.commands -->/137 [s1:jp/census/census.json#totals.distinct_commands=137] in
`spec/bgi-coverage.toml` (<!-- gen:count:coverage.op -->107<!-- /gen:count:coverage.op --> lowered to ops, <!-- gen:count:coverage.folded -->17<!-- /gen:count:coverage.folded --> folded into other ops or the offline layout,
<!-- gen:count:coverage.data -->3<!-- /gen:count:coverage.data --> package data, <!-- gen:count:coverage.refused -->10<!-- /gen:count:coverage.refused --> refused with reasons; the base machine is compiled away). Control flow is
trivial in this game (jmp, jcc, no callfn [s1:jp/census/census.json#base_tokens]), so the VM is
a straight interpreter with no expression stack: conditions are `JUMP_IF a cmp b` over tagged
values (immediate, flag, work word, register, or a read-only system value such as "skipping").

## 2. Units: paged per scenario file (ADR-0085)

- One **unit** per source scenario file; library scenes (shared `_GM`-style scenes, PLAN.md
  step 2) are units reached by `CALL` (ADR-0018).
- The script pack has a small **resident directory** (header, file table, unit table, curve
  tables, auto-mode and speed tables) loaded at boot, and one **unit block** per unit: its
  bytecode, its site table, its text pages and glyphs, the keys of every asset it references,
  its cross-fade pair table and its diffusion variant table (`spec/formats.toml` `[unit.*]`).
- Unit blocks live in the **script arena**, whose blocks lie at its two ends, each end a stack that follows the call
  stack (ADR-0018): a push `CALL` enters the callee's block on its end and keeps the caller's, `RET` gives the space
  back; the converter emits `PRELOAD` of the callee's block ahead of each `CALL` (its deadline computed like any other
  asset), and the runtime reads it on the end the running unit's block is not at (its far end), above the blocks that
  end holds and above those the level read ahead before: a level's blocks read ahead are a stack of their own, in the
  order read (ruling LR-102's remedy). A `CALL` enters its callee's block where it was read and drops the level's
  blocks read after it; those read before it stay where they are, under it, until the callee returns; a return drops
  what the level still holds, and a level a tail or terminal call replaces or clears drops its blocks; a dropped block
  whose read is out keeps its space until play's cancel of it lands; a second `PRELOAD` of a block the level holds
  reads nothing (ruling LR-97); a `CALL` whose block no `PRELOAD` read waits for a stall's read on its far end. So the
  `PRELOAD` goes in the `CALL`'s lead-in where that admits the block (an item of the caller's unit from which every
  path reaches that `CALL` passing no other `CALL`, no `RET` or `END`: used there, it never parks), else earlier in the
  caller's frame, before the `PRELOAD` of every `CALL` it passes, so its block lies under theirs (a `CALL` right after
  a choice, a menu, a condition or another `CALL`; `ir.blocks`, resources.md §6). Where the caller's frame starts too
  soon before the `CALL` for any of its items to read the block (a level that calls right after its own entry, as the
  title script entered by a terminal `CALL`), the level that entered it reads the block for it: `PRELOAD_FOR block,
  unit, deadline` reads onto the end the reader's block is at, above it, which is the far end of the level its `CALL` of
  `unit` enters; that `CALL` hands the block to the new level as read ahead by it (ruling LR-188); the reader's return,
  or its tail or terminal `CALL` of another unit, drops it. `CALL`
  carries a mode the converter derives from what the caller runs after the callee returns: a **tail** call (only pin
  releases before a return) replaces the caller's frame and releases its block, so a chain of them alternates ends
  and no block is ever copied; a **terminal** call (only releases before the session's end) clears the call stack and
  runs the callee as the session's root, the cleared levels' blocks staying until the session ends; the
  continuation's seen reads and releases are deferred to the level's return (`limits.deferred`), so a session runs
  the same ops at the same virtual times as with push calls. The arena's size is the script header's `arena_floor`:
  the maximum, over every path the whole-game replay walks, of the blocks resident at once (each level with the blocks
  its `PRELOAD`s outside its `CALL`s' lead-ins may hold: all at its own items, under a callee those still held at its
  `CALL`, `psp.pack.holding`), plus the largest block (a stall's read; a dropped block's read still landing is waited
  for, never priced);
  the converter fails a package whose deepest stack (`limits.call_depth`) or deferrals pending at once pass the VM's
  tables (`ir.calls`; computed by the converter, estimate 4 MiB [s:modules:runtime.vm.params.arena_estimate_bytes=4194304]). This follows PLAN.md («сценарий текущей главы»)
  and adjudication H3f (script and text by chapter) at the finest grain the call structure
  gives.
- Site tables hold every op with a site kind (`spec/formats.toml` `[key.site]`): the resumable ops, the MSG and
  BACKLOG_ADD ops (the backlog, whose lines a load finds again by them: ruling LR-53), the SAVE_INFO ops (a save's
  scene name and comment) and the CALL ops (a return point of a save's call stack, so a save is offered at call depth
  above zero; ruling LR-35); the seen bits are per original command and
  statement (text.md §7, in the unit block's seen rows). An oracle build adds every op for the trace oracle.

## 3. Stable identity (ADR-0017, adjudication H2c)

A **site key** is `(file, revision, src, kind)`: FNV-1a 64 of the source file name, the JP
revision hash (SHA-256 prefix of the decoded file), the BGI token offset of the source command,
and the op kind class (`[key.site]`). It has no sub-index and no table index, so nothing the
converter decides (op layout, helper ops such as `PAGE` or `PRELOAD`, file ordering, unit
numbering) changes it. A source command yields at most one **resumable** op (`MSG`, `CHOICE`,
`MENU`, `WAIT`, `WAIT_CLICK`) (INV-SCR-5).

Saves, the seen registry, the backlog, choice logs and traces store only site keys, asset keys
(`[key.asset]`) and curve keys (`[key.curve]`) — never asset ids, page ids, curve indices,
stored scales or unit/file indices. Scale and position values are in canvas units, which do not
depend on how the converter stores a picture. A resume looks the key up in the current package:
same revision → exact position; revision differs → `US_E_SAVE_REVISION`, never silently mapped.
T-SAVE-XBUILD proves it: saves made with one synthetic build load into a build that changes
layout, stored scales, curve order and helper ops, and restore an identical state digest.

## 4. VM state and step

```c
// engine/src/vm/vm.h (sketch; the generated decoder fills us_op_t)
typedef struct us_vm_frame { uint32_t unit, pc, block, defer; } us_vm_frame_t; // runtime only, never saved
typedef struct us_vm_defer { uint32_t unit, pc, bit, asset, deadline; } us_vm_defer_t; // a deferred read or release
typedef struct us_vm {
    us_vm_frame_t stack[US_LIMIT_CALL_DEPTH];   // 8: the return points (push calls only)
    us_vm_frame_t cur;                          // the running unit
    us_vm_defer_t defer[US_LIMIT_DEFERRED];     // 32: the tail and terminal calls' continuations, innermost last
    uint8_t       depth;
    uint32_t      lflag[US_LIMIT_LFLAG / 32];   // 2048 bits, saved
    uint32_t      gflag[US_LIMIT_GFLAG / 32];   // 256 bits, system save
    int32_t       lwork[US_LIMIT_LWORK];        // 256, saved
    int32_t       gwork[US_LIMIT_GWORK];        // 64, system save
    int32_t       reg[US_LIMIT_REGS];           // 8, transient (never live across a wait)
    uint32_t      rng;                          // xorshift32 state, saved
    us_vm_wait_t  wait;                         // what the current op waits on
} us_vm_t;

// Runs ops until one waits, the op cap is reached, or the time budget is spent.
US_MUST_CHECK us_err_t us_vm_run(us_vm_t *vm, const us_vm_handlers_t *h, uint32_t op_cap, uint32_t budget_us);
```

Per frame `play` calls `us_vm_run` with op cap 4096 [s:modules:runtime.vm.params.op_cap_per_frame=4096] and budget 1.5 ms [s:modules:meta.frame_phase[2].cpu_ms=1.5] (skip mode 4.0 ms [s:modules:meta.frame_phase[2].cpu_ms_skip_mode=4.0]). A
handler returns `US_OK` or an error; to wait it sets the wait record (`us_vm_wait_*`: a virtual time, frame
yields, hand-off yields, a yield loop's condition, or an event `play` ends) and is entered again when the wait
ends, so an op whose procedure holds several waits is one handler with a wait per phase. The generated
validator checks every instruction (opcode, operand count, enum ranges, asset class against the
operand type); a failure is `US_E_VM_BAD_OP` with the site key — fatal, the package is broken.
Registers are scratch for one expression; the converter proves none is live across a waiting op
(INV-SCR-6).

## 5. Waits, clicks and the effect gate

| Wait kind | Ops | Ends when | Skip mode | Auto mode | Click |
|---|---|---|---|---|---|
| player | MSG with wait, WAIT_CLICK, CHOICE, MENU | input | MSG ends at once if the line is seen or "skip unread" is on; CHOICE/MENU/WAIT_CLICK stop skip (a CHOICE before its own waits, which then pass in full, as the original's choice procedure waits until its skip mode is off first, census `8841e50a96ff1b7a:424`, ruling W3-R59) | MSG: voice end + auto delay (§6) | ends MSG (completing the typing first) |
| time | WAIT, PAUSE, COMMIT_FADE/RULE/MOVE, WINDOW_STYLE, WINDOW_SHOW, WINDOW_HIDE, WINDOW_BAR, MODE, an object op's `stop` (only while its object runs a motion), FILTER_OFF, BLUR_OFF, MAGNIFY_OFF, DIFFUSE_OFF (only while their layer is shown) | the duration elapsed (the window ops and MODE: their frames only when they change the state) | at once; a clickable WAIT after one hand-off yield (the original's key-watching wait yields once before it sees the skip key, census `7984b8d75d0e287d:149-155`, ruling W3-R32); a COMMIT_FADE/RULE/MOVE after its end state's present, one frame yield per tween of the original's procedure (census `20248512667d12f9:337`, `:377-408`, rulings W3-R33, W3-R34); PAUSE without `gated`, the window ops' and MODE's frames: held (the original yields its hand-offs in skip mode too); WINDOW_BAR's fade too (the original filters it by the effect switch alone); the effect layers' removals: their lead and tail at once, their fade's end state's present held (ruling W3-R63) | normal | WAIT: when `clickable` and the player can act; the others: discarded (render.md §3.1) |
| condition | WAIT_FX, VOICE_WAIT, SE_WAIT, MUS_STOP with wait, COMMIT_NOW, WAIT_UNTIL, MOVIE | the condition | at once (MOVIE: per its skip rule; WAIT_FX on a layer fade or a filter: after its end state's present, ruling W3-R34; WAIT_FX with `record`: at its first yield (the original's path move waits on its motion record in skip mode too, ruling W3-R37)); COMMIT_NOW: its changes take no time, so its hand-off frames pass (the original's bust-shot commit waits on its slot records with no skip or input check, census `20248512667d12f9:630-680`, `:1586-1592`); a waiting commit's changes end when skip mode is entered during them (ruling LR-99) | normal | when `clickable` and the player can act; WAIT_FX jumps the awaited effect to its end; COMMIT_NOW: with wait, from its batch's start, ends the wait, its changes at their end state (analysis note A-19 §3.1) |
| residency | any frame whose state needs a non-resident asset | the loader delivers | the usual case for long skips | counted as a stall | — (§8) |

**The VM clock** (ruling W3-R22). The VM keeps a virtual time in integer µs; vblank k is at k vblank periods. Every op has a
virtual start, and a waiting op's end is the next op's virtual start. The VM step at vblank k runs, in order, every op whose virtual
start is at or after vblank k and before vblank k + 1, so its result is presented at the first vblank after its virtual start, as the
original shows an event at the first present after it runs. A timed wait (WAIT, PAUSE's time, WINDOW_BAR's lead, fade and tail, CHOICE's
lead, fade and tail, its options window's lead, fade and tail before the input and its hold, lead, fade and tail after it, WINDOW_SHOW's fade back of a faded window with its lead and tail, a commit's time and hold (COMMIT_NOW's: the time of its batch's changes, before its tail), a transition's `lead`, held after its frees' hand-off yields and before its tween, as the original holds its first fixed wait after its frees' post (census `20248512667d12f9:226-252`, `:335`, ruling W3-R65), MUS_STOP's fade, an effect layer's removal's lead and tail (FILTER_OFF, BLUR_OFF, MAGNIFY_OFF, DIFFUSE_OFF, only on a shown layer: the original's procedure tests the layer before its fixed waits, census `84ee5e219b1e0fa0:352`, `:489`, `:545`, ruling W3-R63), MOVIE's
lead and tail, the auto delay) ends at its start plus its duration. A wait on a transition, a layer fade or a filter (a commit's time and hold, WAIT_FX on a layer whose fade or filter an op started, WINDOW_BAR's, CHOICE's, its options window's two and a fade back's fade, an effect layer's removal's own wait on its fade) ends no sooner than the first vblank after the start of the original's primitive, where it presents the effect's end state and returns, whatever its time, once per tween of the original's procedure (rulings W3-R33, W3-R34). A frame yield of the original's procedures
(PAUSE's yields without `handoff`; a window op's lead, tail and hold; MODE's hold; COMMIT_NOW's tail; an
ADV line end's form feed without a form feed time; CHOICE's yields after its options window's deletion, in the ADV style one where the plate's clear presents, then `close_tail`, the original's hand-off to its icon panel's thread; the scenario loop's hand-off before an op whose original command's seen state, read before it runs, differs from the state read before the previous one) ends at the first vblank after its start, and the clock takes that vblank's time. A
hand-off yield (PAUSE's yields with `handoff`; MUS_STOP's hold; CHOICE's `open_yields`, the original's pass before the snapshot of the save it makes at every choice and its engine's encode of that save, census `8841e50a96ff1b7a:426`, `:34-39`, ruling W3-R59; an object op's stop of its object's running motion; a window op's fade without time, the original's one tick (ruling W3-R34); the animation queue's passes: OBJ_SET's `free` and `start`, OBJ_REMOVE's `free`, a transition's `frees`, ruling W3-R34; a waiting COMMIT_NOW whose batch's changes all draw nothing (objects that show nothing), one pass, in which the original's motion manager clears the records its procedures staged whatever the slots showed, ruling W3-R44), where the original hands a change to one of its own threads and
yields until that thread has taken it, one pass of its threads, ends so only when the step presents (something was drawn since the
vblank before its start; when an op counts as drawn is its `draws` in the bytecode spec, and an effect requests a present by analysis note A-16's per-requester rules) and otherwise at once, without moving the clock (ruling W3-R25). A page break's form feed without a form feed time, the original's one yield of its text primitive, ends at the next vblank only when the step presents, and otherwise at once, without moving the clock (ruling W3-R30). A form feed with one, a page break's or an ADV line end's, is the original's text primitive fading the page over the speed's form feed time (the header's speed table) with a draw at every poll: a yield loop to its start plus that time (ruling W3-R59). A page break holds the script only while the window is shown and no form feed has cleared the page since its last message; an ADV line end's form feed comes after the message ends (its advance, or without wait its typing); in skip mode neither is typed, the page is cleared at once. A yield loop on a
condition (a window fade's ticks, WAIT_FX with `polled`, COMMIT_NOW's wait for the running changes, a form feed with a form feed time) ends at the first vblank at or after its
condition and at least one vblank after its start. Any other condition wait (WAIT_FX, VOICE_WAIT, SE_WAIT, WAIT_UNTIL, MOVIE) ends at
the virtual time its condition becomes true. A player wait and a residency stall resume at the vblank of the event, and the clock
takes its time. Effects count from their op's virtual start (a transition's staged batch from the vblank after its step, COMMIT_NOW's batch from its op's virtual start): their elapsed time is the
scene time minus that start, never below zero. A sound starts at its op's virtual time (the mixer delays it by the offset into its
frame), so a voice ends at its virtual start plus its length. A script's clock read returns the virtual time. In skip mode a skipped
wait ends at once and the clock does not move; the frame yields and hand-off yields still pass, each by its rule. A save records the session's virtual time, which a load resumes, so a resumed wait ends where it would have and the motion manager's tick grid and the rain's redraws keep their phase; with it, as of the resume op's start, the original's own threads: the animation queue, each running flipbook's anchor and each removal's record (rulings W3-R47, W3-R50); and whether the resume op's step presents (`save.position` `step_presented`), which a load restores, so the resumed op's first pass (a MSG's first typing poll, a CHOICE's open yields) waits for the next vblank where the uninterrupted run's does (ruling W3-R59).

**Present requests** (analysis note A-16, ruling W3-R49). A step presents only when something asks for it: an op's draw (its `draws`), and each running effect by its own rule, stepped at every pass of the original's threads after its start — a level change (a sprite's, a background's or a transition's fade, a commit's fade of a slot's level, a filter's or an effector's strength) on the passes its integer level, as the original computes it (analysis note A-8 §3.5), changes, its first step always and its end step only on a change; a change the original drives by its progress or a moving fixed-point path (a sprite's move, rotation or scaling, a commit's bust-shot change, a cross-fade, a track, a background transform, a sway) on every pass from its first step through its end step, and a commit's change, but the zoom's, also in the pass after its end step, where the original's bust-shot controller presents as its path wait returns (ruling W3-R52); a shake on every pass while its motion manager ticks. While a screen quake runs no step presents, and what was asked meanwhile presents in the first step after it. A wait that ends with its effects (WAIT_FX, a removal's record) resumes the script in the pass after their end steps'. The port's camera (`CAMERA`) is not the original's draw: the runtime draws its frames, but they take no place in the presents rule, so a pan or a starting camera moves no wait (ruling W4-R6).

**The original's own threads** (ruling W3-R34). A hand-off yield is one pass of the original's own threads; while the script
waits otherwise they pass once per vblank of a step that presents and, as often as they have work, at once when nothing presents.
The runtime counts the animation manager's queue: an op hands it messages (a set-up's `free` of its object's animation, a
transition's `frees` of the sprite objects its clear does not keep, a removal's free of its object's animation after its fade, a
flipbook's `start`), and it takes one per pass, a free of a running animation in two passes, the second ending the animation. A
set-up holds one hand-off yield after its free and then hand-off yields while its object's animation runs; a transition likewise for
the objects it frees, after the motions and shakes of the objects it clears and the background's shake have ended; a flipbook's
start holds hand-off yields until the queue takes it, one when nothing is ahead of it, else resuming in the pass that takes it. A
removal with `free` keeps its object drawn until its record ends: the record is taken in the first pass after the removal's step;
after the fade it hands its object's animation's free to the queue, waits one pass and then while that animation runs, then frees
the object and ends. A wait on that object (WAIT_FX) holds hand-off yields until the record has ended, in skip mode too (the
original's waiting removal loops on its record with no skip check, ruling W3-R36). A stop of that object's motion ends an untaken record in the removal's own step (its `stop_new` hand-off
yields; the object is not freed) and later holds until the record has ended. A step also presents when a flipbook's pattern falls
due in it (at the pass that took its start, then at each interval) and when a removal frees its object. The original's motion manager ticks every shake and sway on a grid of its own clock, at its own tick from its start (census
`e8937c67f29cb361:18-28`), each pass applying every tick due since its previous pass, a new record's first pass included
(`:84-140`): the runtime's grid runs every `tick` ms of the session's virtual clock from its start, and the manager's pass in each VM step,
at its vblank after the script's ops, applies the ticks due since the previous step's vblank (a new shake's or sway's first pass also those
due before its op); a shake ends in the pass that applies its last tick, and a wait on it resumes at the next vblank, the original's
script checking the record before the manager runs in each pass (ruling W3-R45). Every step presents while the particle layer is shown (the game redraws it more often than once a frame), until a
full-screen transition deletes it, after its sweep, with its batch (ruling W3-R37); the transition deletes the magnify or diffusion layer with its batch too, the effector the original's two share (census `20248512667d12f9:80-84`, `:300`, ruling W3-R61). While the rain layer exists a step presents when a multiple of
the layer's redraw interval (RAIN's `redraw`) of the session's virtual clock falls in it, until the layer is deleted (ruling W3-R40). While a
background frame sequence runs (BG_SEQ, from its op's virtual start less its `lead`, the original starting it before its procedure's fixed wait before the fade, census
`e015f21ba7b8b23e:81`, `:89`, until a full-screen transition takes its snapshot, at the transition op's virtual start, before its frees and its lead,
`20248512667d12f9:218`, `:335`, or the fade of a later background change ends), a step presents when one of its frames falls due in it: frame k at that start plus k / fps seconds rounded down to a whole ms, fps its picture's
`seq_fps`, the original's whole-ms frame lengths, each frame presented by the original's movie manager in the pass after it decodes it (census
`36ac01ac8e749915:9-70`, `e015f21ba7b8b23e:1214-1223`, ruling W3-R59).

- **Blocking is BGI's** (ADR-0086): every command that blocks in BGI — those with a `wait`
  argument set and those that always block (0x240–0x242, 0x340, 0x348, 0x3f0, 0x3f1) —
  is lowered to its timed op followed by `WAIT_FX` on the same target (`bgi-coverage.toml`
  `blocks`). Effect waits are not clickable unless the judgement says a click ends them
  (0x2df, 0x31f flags). The window commands (0x151–0x153, 0x158, 0x15e) wait in their own ops, and a bust-shot
  commit in its `COMMIT_NOW` (rulings W3-R16, W3-R17), and an effect layer's removal (0x348, 0x358, 0x388) in its own op, holding nothing when its layer is not shown (ruling W3-R63).
- **Input** reaches the VM only when `MODE player_control` is on and no menu, backlog or system
  dialog is open; a click during a non-clickable wait is discarded, not queued (INV-SCR-8).
- **Effect gate** (BGI): the time operand of visual ops is zero when skipping, or when the player
  can act and the config turns screen effects off and `MODE force_effects` is off
  (INV-SCR-7). The config default is effects on.

## 6. Auto mode (ADR-0031)

A MSG's typing primitive is polled once per pass: the first poll at the next vblank when the MSG's step presents (§5's
presents rule), else at once; a glyph waits its index times the speed's glyph interval in steps and fades over the speed's fade
(the header's speed table, census `1e8e670b4402f093:9-34`), shown at its delay plus its fade plus one; a step is a ms
of the engine clock, counted at polls only, the ms since the previous poll plus one; a poll that draws presents, one that draws
nothing comes `idle_sleep_ms` later (a poll whose last step only starts a glyph's fade draws nothing, the fade's first level being zero, ruling W3-R61); the typing ends at the poll after the one showing the last glyph (the oracle: the original's text with its ruby readings spread over their words; the English text has none,
ruling W3-R8); the English text's spaces inside a line are typing nodes too, each counted on the glyph after it (formats.toml [text.glyph], ruling W3-R48); a MSG without wait lets the script run on there (analysis note A-15, ruling W3-R46). A form feed, a page break's or an ADV line end's,
is not one of these polls: it holds the script by §5's rules for it. The window is shown by the
`WINDOW_SHOW` the lowering puts before every message whose window may be hidden or faded by a choice (the original's
message procedure shows it first, census `a99abe5292620a89:132`, and fades a window a choice faded back in,
`:603-608`, ruling W3-R23); that show holds the show procedure's frames, its closing wait and its hand-off, in skip mode
too (rulings W3-R16, W3-R23, W3-R28: each hand-off one frame, the procedure's count), and its fade counts its ticks from
its own virtual start, as the original's counts them from the command (ruling W3-R22). In the ADV style a message first presents its name plate's frame by the original's rule, that it opens its backlog line or shows another
speaker than the plate's (`:145-153`, `:58-70`; a line's end, a page break, a hide and a choice's close clear it, `:301-306`, `:392-399`, `:622-632`, census `8841e50a96ff1b7a:517`), which
the converter applies to the original's text in a whole-game replay and carries in the MSG's flags (ruling W3-R59): `plate` where the decision is the same at every visit,
`plate_open` where it varies by path, presenting when the message opens the runtime's own backlog line, set only where that equals the
original's decision at every visit (the conversion fails otherwise). The plate shows the English speaker: where the original presents no plate but the English
name changes, the new name is drawn with the message's first present; where it presents its plate over the same English name, the frame presents unchanged;
after a show its step presents nothing more, so its first poll passes within the show's last frame (ruling W3-R46). A message ends its line (its backlog
entry; in ADV its page cleared after it, `:246-268`, `:296`) only when its command says so and its text does not end in
the continuation mark `&`, which the original's handler drops it for (`:332-339`; the layout pass applies the
displayed text's mark, the oracle the original's).
After a MSG's typing ends and its voice has ended, auto mode waits `delay = k(w) × auto_bytes` ms, then
advances. A message's voice is the original's (ruling W3-R20): a `VOICE_PLAY` sets the voice the next text takes,
and the first `MSG` or `BACKLOG_ADD` after it takes it while the backlog records (census
`a99abe5292620a89:73-114`); a MSG without wait carries the voice it took (or the one carried to it) on
to the next waiting MSG, which paces by the carried voice if there is one, else by its own (`:185-188`,
`:271-288`); a message with neither waits for no voice, whatever still plays. `VOICE_WAIT` waits for its channel's
voice and clears the voice no text has taken when it is that channel's (`200e6c0b8c2c7e73:420-441`).
After a waiting MSG's typing, auto mode waits for the first poll at or after its voice's end, which draws the cursor;
the advance falls due `delay` later, is found at the first poll at or after it, and the MSG returns at the next poll; a poll
after a presenting pass comes at the next vblank, after a silent one at once (the reference's idle sleep, the silent-pass
adaptation), the cursor's picture changing every `cursor_interval_ms` (analysis note A-15, ruling W3-R46). The runtime
takes each poll (a pass of the threads) as the clock reaches it, a step those due by its vblank (INV-TIME-4): taken all
at the typing's end, a wait of seconds in a scene that presents at every pass was a poll per vblank in one step, which
missed its vblanks on the PSP (lane CPUFRAME); the player's confirm or auto mode switched off meets the advance with
all its polls taken, as before. `k(w)` is a table in the script header indexed by
the player's auto-wait setting w (BGI: `(4 − w) × 22.5 ms` per byte for `w < 5`,
`(55 − w) × 1.8 ms` otherwise [s1:jp/census/commands.json#0x140.timing]) — data, not code. The
player's setting starts at the original's own first-boot default, w = 2 [s:modules:runtime.play.params.auto_wait_default=2]
(its configuration procedure; the setting every auto trace of the reference ran at), and the converter's
planning run uses it; the player's typing speed likewise starts at the original's first-boot default, speed 4
[s:modules:runtime.play.params.text_speed_default=4] (instant text). A scene's typing-speed override with its own
auto-wait setting (0x125, `TEXT_SPEED`) also turns the auto advance on in normal play while it lasts: its waiting
messages advance by this rule though the player has not switched auto mode on (census
`1e8e670b4402f093` sub_01fd, `a99abe5292620a89:209`).
`auto_bytes` is the byte length of the **displayed** text of the line (UTF-8 English) or the
Shift-JIS length for a JP-fallback line, plus one where the original's message procedure prefixes a
control byte (a message joining a backlog line whose first message opens with a bracket or an
ideographic space, census `a99abe5292620a89:157-181`; `bgi.textsrc.line_firsts`); on the whole game English bytes ≈ 1.01 [s1:facts.json#en.bytes_per_jp_byte=1.01] × JP bytes
(2.05 EN characters per JP character
[s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#model.en_chars_per_jp_char=2.05]), so
the original pacing holds on average. Oracle runs use the JP byte counts (a host test switch).
A message our layout splits over pages (MSG's `pages`, text.md §5) shares an auto wait out over its page turns (rulings
LR-87, LR-94): its reading unit's, the messages from one waiting message's end to the next waiting message, whose wait
each turn in the unit takes a share of in proportion to the typing nodes read since the unit's last turn (the rest is
the last page's); the time the turns of the unit's messages without wait put it behind is given back at that waiting
message's advance (its typing's end and its voice's end each counted as the original's: less the holds before them),
so the unit ends when the original's would. Every turn holds at least its page's own text's `k(w)` delay from the
page's typing end (ruling LR-98: a page must be readable); where its share is shorter, the excess is time the original
does not have (it never turned these pages), which no auto wait gives back and the converter counts; where the
player's wait (or a flow the straight look-ahead does not follow) comes before any waiting message, there is no share
and the turn holds for its own text's delay alone.

**Voice end** is computed, not polled: `start + clip duration` on the VM's virtual clock (§5: the voice starts
at its op's virtual time), and a wait on it ends at that virtual time (audio.md §7). The PSP, PPSSPP and the host build therefore
agree on it exactly; the SAS end flag is only a consistency check (INV-AUD-2).

## 7. Skip mode (ADR-0069, adjudication H3c)

- Skips seen lines by default (ADR-0075: a line is seen when its original message command's seen flag is set, the
  original's own flags, which the VM reads and marks per original command and command-less statement, ruling
  W3-R31); "skip unread" is a config option. CHOICE, MENU and
  WAIT_CLICK stop skip; `MODE stop_skip` stops it; `MODE skip_allowed 0` forbids it.
- Pacing: at most one MSG page per `skip_frames_per_page` frames (a script-header constant
  measured on the reference's skip traces by the converter: the skip traces show 0.575 messages per frame
  [s1:ir/timeline.json#skip.msgs_per_frame=0.575], and after a waiting message the next one comes one frame later as
  a rule, so `skip_frames_per_page` is 1 [s1:ir/timeline.json#skip.skip_frames_per_page=1]; 20 of those messages came
  in the same frame [s1:ir/timeline.json#skip.same_frame=20]; `bgi.tracecheck` measures it, R-29, R-30; the
  timeline's skip-mode run with it, on the scenes of those traces, shows 0.662 messages per frame
  [s1:ir/timeline.json#skip.run.msgs_per_frame.ours=0.662] where the traces show 0.662
  [s1:ir/timeline.json#skip.run.msgs_per_frame.reference=0.662] over the same compared intervals, `bgi.skipcheck`,
  ruling W3-R17), within the 4.0 ms step budget [s:modules:meta.frame_phase[2].cpu_ms_skip_mode=4.0].
- Visual states replaced within one step are never drawn and their assets never requested:
  residency is requested for the end-of-step state (§8).
- **Audio in skip is collapsed** (INV-SCR-2): voices and the SEs the BGI handlers skip are not
  played; `MUS_STOP` fades complete at once, `MUS_VOLUME` ramps jump to their target, `MUS_PLAY`
  fade-ins start at their target volume. No fade tail survives a skipped step, so the
  decoding streams are exactly the channels playing in the committed state (≤ 5 [s:modules:runtime.audio.params.stream_decoders_max=5], INV-AUD-3),
  and the channel state at a CHOICE equals that of normal play.

## 8. Residency stalls (ADR-0087; critic C-10)

One mechanism, used by skip and by any late preload:
1. The VM step of phase 3 runs and **commits**: its side effects happen once (music started,
   backlog entry and seen bit written, flags set) — there is no rollback.
2. In phase 6 `render` requests residency for the new state. If anything is missing, the frame
   is not drawn: the last fully resident frame stays on screen (no swap).
3. The **clocks are held**: scene time, VM waits and auto timers get Δt = 0 until the assets
   arrive; the next VM step does not run. Audio already playing continues in real time (a short
   stall shifts later visuals against it by the stall's length; logged).
4. When the loader delivers, the frame is drawn and the clocks resume.

Cost: one held frame per stall interval; nothing is ever drawn from a missing asset. In normal
reading the preload plan aims at zero stalls (Stage 3 criterion), and every stall is logged with
its site key and duration. T-STALL tests it on the host with a delaying fake loader: side
effects once, no draw of a missing asset, clocks held, the remaining trace equal to the
unstalled run shifted by the stall.

Input during a stall (ruling LR-104): the product delivers the pad's confirm in held frames too (`app_frame.c`
`input` hands ui's reading to `us_play_input` every frame), so a press is never dropped: with the clocks held it lands
at the virtual time the screen shows. Only the test player is stall-invariant: it presses only in frames that advanced
(`engine/tests/us_test_hostplan.h`, `s_pt_held`), so T-SAVE-RT's two runs of one input script compare equal whatever
stalls either meets.

## 9. Staged batches and commits (ADR-0044)

Ops with `staged` write into the scene's pending batch (invisible); `COMMIT_FADE/RULE/MOVE`
apply it under a transition by the protocol of render.md §3.1 (frame k draws the old state and
copies the snapshot, frame k + 1 applies the batch — camera included); `COMMIT_NOW` applies it
with each change's own tween. A save taken while a batch is pending stores the batch.

## 10. Equivalences the tests use (C-15)

| Pair | Relation |
|---|---|
| host build vs EBOOT in PPSSPP (T-SMOKE, T-HOSTRUN) | identical traces: every event's site key, op and frame number equal (one Δt rule, computed voice ends, virtual vblanks in both); a frame that overruns in the emulator (Δt > 1) is reported by the run and fails T-SMOKE rather than being compared |
| auto vs skip at each CHOICE and unit end (T-SKIP-EQ) | VM variables equal; the scene's committed target state equal (each object, layer and effect at its end value; running tweens compared by target, not progress); music channels equal in asset, target volume and playing/stopped; one-shot sounds, positions and clocks excluded |
| save → load vs uninterrupted (T-SAVE-RT, T-SAVE-XBUILD) | the state digest equal (VM, scene in canvas units with running tweens by elapsed time, page text revealed, audio channels by asset and position, the original's own threads (the animation queue, the flipbooks' anchors, the removals' records) and the session clock), except the line's voice restart and the particle/rain fields, which restart from their parameters (ADR-0050), and the window's faded mark (a CHOICE faded it), which every session start clears, a load's too, and the deferred seen reads of a tail-called unit's callers, which a save does not keep (ADR-0018: after a load inside such a unit they do not run at its return, losing at most a hand-off frame where flags differ; ruling LR-70), as the original's script driver does (census `01b1723b5f91e89c:297-319` starts the driver after the load, which clears it, `b566d4fa0f3a2c1c:18`, `:110`): a WINDOW_SHOW of the shown window after a load at a choice holds no fade back |
| our host trace vs the reference trace (T-TRACE) | matched by site key; times within one frame; voice-driven advances within one grain plus one frame; differences only from the list of conscious adaptations |

## 11. Errors

`US_E_VM_BAD_OP`, `US_E_VM_BAD_HEADER`, `US_E_VM_STACK`, `US_E_VM_UNIT`, `US_E_VM_VAR`
(`spec/errors.toml`), all fatal (the package is wrong): the error screen shows the code, the
site key and "re-run the converter" (`subsystems/system.md` §6). `US_E_VM_STACK` covers the call stack and the
deferral table (a push `CALL` beyond `limits.call_depth`, deferrals beyond `limits.deferred`); `US_E_VM_BAD_OP` also
covers a `CALL` whose mode its continuation contradicts (the converter checks every mode against the code).
