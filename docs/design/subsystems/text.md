<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Text: layout, atlas, window, backlog, skip, auto, JP fallback, ruby

Modules: converter `ir.layout`, `psp.atlas`; runtime `text`, `play`. ADRs: 0031, 0032, 0033,
0034, 0047, 0048, 0049, 0075, 0085.
Invariants: INV-CONV-3, INV-DATA-3, INV-SCR-3, INV-TXT-1, INV-TXT-2 (`invariants.md`).

## 1. What the runtime does and does not do

The converter lays every line out offline (pages, line breaks, positions, ruby, name plates,
JP line breaking) with the exact metrics of the shipped atlases, and the runtime only draws
positioned glyphs and reveals them over time (ADR-0034). The runtime has no shaping, no line
breaking, no font rasteriser — nothing that could lay out differently on the PSP than on the
Mac, where every page is checked automatically for overflow (PLAN.md Stage 3: «Английский
текст свёрстан без переполнений — автопроверка всех страниц»).

## 2. Window layouts

<!-- gen:text-windows -->
| Style | Area | Lines × chars (estimate at 15 px, 7 px mean advance) | Notes |
|---|---|---|---|
| ADV (bottom window) | 480 × 76 px panel, text area 452 × 54 px | 3 × ~64 | name plate above it; one line (msg) per page; a line longer than its 3 rows takes a second page |
| NVL (full page) | 480 × 272 px panel, text area 448 × 240 px | 13 × ~64 | lines accumulate until a page break (0x141) or overflow |
| Choice | centred list over the scene, an option 448 × 18 px (provisional) | up to 64 options | scrolling (ADR-0068); one option a line |
| Backlog | the backlog view's page: text area 448 × 240 px (provisional) | 13 × ~64 | a backlog-only page (0x143) and the pages the backlog shows |
| Name plate | the speaker's name above the bottom window: text area 352 × 22 px (provisional) | 1 × ~50 | one run at the plate size (converter.psp.params font_px_plate) |
<!-- /gen:text-windows -->

English line length p99 is 164 characters [s1:facts.json#en.line_chars_p99=164] and 175 units [s1:facts.json#en.units_over_long_unit_chars=175] exceed 200 [s:modules:runtime.text.params.long_unit_chars=200] (EN MSG units, `tools/data_facts.py`), so
the ADV page holds the p99 line; longer units split into two pages and the voice keeps playing
across them (one MSG with two pages: the first page ends with an internal wait, the voice is
not restarted; the MSG's `pages` operand counts the pages it spans, ruling LR-17, and the runtime shows the next page
after the internal wait, keeping the original's one voice and its total time: ruling LR-87, §5).
The exact geometry is a parameter set of `ir.layout` reviewed by the owner in
Stage 3 (the look is his decision, the mechanism is not).

## 3. Offline layout (`ir.layout`)

Input per line: the EN text (Steam copy, aligned 99.63 % one to one [s1:facts.json#en.aligned_one_to_one_pct=99.63]; KoHD from the fan patch;
`b5c9493c052f25d7` from KoHD by cross-file alignment, ADR-0037), the speaker, size-class changes (0x14c:
sizes 24–80 [s1:jp/census/commands.json#0x14c.args_observed[1].min=24,#0x14c.args_observed[1].max=80] at 1280 px [s:bytecode:canvas.source_width=1280] → classes small /
body / large / title), cursor placements (0x146/0x147), ruby (0x14b), NVL/ADV state.
Rules:
- Greedy line filling with the atlas's advances and kerning pairs; hyphenation off; widows
  (a last line of one word) avoided by moving one word when the page has room.
- A message whose predecessor left its line open (no line-end flag, or a text ending in the
  continuation mark `&`, which the original's handler turns into no line end) continues on the same
  row where that text ended, as the original's cursor does; one that does not fit there starts the
  next row. A line end starts a page in ADV and a row in NVL.
- A message continues a page only where every path through its unit that reaches it brings that page as the
  unit's order of ops has it (the runtime finds a page again in that order: page restore and backlog, §6); where a
  branch brings another page (a branch taken only while skipping, a loop's next round) the message starts a page of
  its own. A blank NVL line past the page's end starts the next page with the next message. Every path of every unit
  is checked (INV-CONV-6, ruling LR-245).
- The weight of 0x14c (bold) lays the text out with the bold faces (`tools/versions.toml`
  `[font_latin_bold]`, `[font_cjk_bold]`, provisional as the regular ones, §4); the name plate keeps the
  regular weight at a size class of its own, the plate size (the original's name window has its own font, larger
  than the text's; the owner's choice, ruling LR-207: `converter.psp.params` `font_px_plate`, on the name row of
  `runtime.text.params.window.nameplate`).
- Positioned text (0x146/0x147: 99 + 341 calls [s1:jp/census/commands.json#0x146.calls_in_game=99,#0x147.calls_in_game=341]):
  the JP coordinates are mapped into the 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272] text area proportionally when they place
  title-like text; when the EN copy's own script positions the same unit differently, the EN
  position wins (the translator adapted it). Any positioned text that would overflow is a
  conversion error listed with its key. Concretely: the source's text area is the copy's own
  window manager's (each copy's census decompilation; the English release's windows differ from
  the JP ones, and the fan translation runs on the JP release; `profiles/subahibi/procedures.py`
  `TEXT_AREAS`); a placement keeps its share of the area's width for the pen and of the free
  height (the height less one line pitch) for the line's top; a placement in character cells
  then goes to the nearest line of the PSP window's grid; the alignment records each translated
  unit's own placement in the profile (`en_cursor`), so a translated unit takes the translation's
  placement, or the flow where the translation has none; lines after the first wrap to the
  area's left edge (an adaptation: the original's message procedure hands the whole text to the
  engine's styled text output, census decompilation `a99abe5292620a89:220`, so where
  the engine wraps is not in the game's code); on a page that holds a positioned row, a row whose ink would meet another's
  moves down to the first free line (the PSP's metrics differ from the source's, so the same
  place can collide here and not there).
- The text-flood (rulings W3-R7, W3-R8): the one message the game draws in a loop at growing
  sizes and random positions is laid out as one page per possible pass count k, holding the first
  k instances and the message after the loop, as the original shows them on one page; each
  instance at its exact pixel size (the source size scaled by the body size over the copy's
  message font) and at a position drawn from the copy's own formula by a generator seeded by the
  message's site key (fixed per build: an adaptation listed for the trace oracle); the instances
  may overlap each other. `PAGE.select` picks page k from the loop's count, and the loop's
  `MSG.reveal_end` and the next message's are computed from the size counter, so each pass reveals
  one more instance.
- JP fallback lines (44 lines [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.aligned/msg.jp_only=44] with no English: owner's rule, the Japanese original is shown,
  ADR-0032) use the JP font and Japanese line breaking (kinsoku: no line starts with the ideographic comma or full stop U+3001/U+3002, a closing bracket U+300D/U+300F/U+FF09, "!" or "?", or a small kana; no line ends with an opening bracket), with their ruby.
- KoHD ruby: 18 ruby units have non-ASCII readings
  [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#kohd.ruby_units_not_ascii=18];
  ruby is laid out above its base text at the small size, for EN and JP alike (ADR-0033). A ruby
  shows over its base in its line; the fan translation's leftover ruby (the original's ruby commands
  kept beside English lines that hold none of their bases) is not shown: an adaptation (ruling W3-R8;
  counted by `ir.text`).
- Output per page: glyph records (`spec/formats.toml` `[text.glyph]`: glyph id, x, y in whole
  pixels — advances accumulate in 1/64 px [s:modules:runtime.text.params.advance_subpixels=64] and each glyph is rounded, because the GE places
  sprites on integer pixels — colour index, flags), the speaker's name-plate run, style,
  language. Pages live in the unit block (ADR-0085): the largest unit, `2269f56de7c8d3fc`, has about
  ≈ 128 000 glyph records as the layout pass writes them [s1:facts.json#en.largest_unit_glyphs=128072] ≈ 0.98 MiB of glyph records [s1:facts.json#en.largest_unit_glyph_mib=0.98] (8-byte [s:formats:text.glyph.size=8] `[text.glyph]` records) (critic report C-05), which the script arena's
  per-game floor accounts for. Every page is checked against the text area (no glyph outside, no
  overlap); a failure fails the build with the key (INV-CONV-3).
- **n:m alignments** (46 merges [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.aligned/msg.merges=46], 19 splits [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.aligned/msg.splits=19]; skeptic report H11): an EN unit that merges two
  voiced JP lines is split at the sentence boundary nearest the JP length ratio into one page per
  voice, each page's MSG carrying its voice; if no boundary exists, one page plays both voices in
  sequence (the second starts when the first ends). A JP line split into two EN units keeps its
  voice on the first unit's MSG and lets it run across the second.
- **Vertical text**: BGI's vertical writing (0x147 with style ≥ 3 [s:modules:converter.bgi.params.vertical_style_min=3]) is laid out horizontally for
  English (an adaptation listed for the trace oracle); a JP-fallback line in vertical style keeps
  vertical layout.

## 4. Fonts and atlases (ADR-0047, ADR-0048)

- Atlases are T4 (16 alpha levels [s:formats:text.glyph.atlas_alpha_levels=16]; b5's text window used a T4 atlas within the measured
  transition [r:bench:b5.333.sas.ge_us.p99=8763]; T4 fetch 3.555 ns/px
  [r:bench:b1.333.sas.t4.ram.swz.w32.x1.bl1.ns_px=3.555]), rasterised offline by FreeType at the
  exact pixel sizes of the size classes, with a 1-px [s:modules:converter.psp.params.glyph_shadow_px=1] soft shadow baked in a second glyph set.
- Pages (`psp.atlas`): T4 textures of one block each, the glyph and shadow bitmaps shelf-packed with a one-texel
  gap; the glyph table, sorted by face, pixel size and code point, gives each glyph its id (`[text.glyph]` `glyph`)
  and its bitmap's and its shadow's page, position, size and offset from the pen. A glyph whose drawn box differs
  from the ink box the layout measured (`psp.target`) fails the build.
- Glyph set = exactly the code points used by the package (EN: Latin-1 and punctuation;
  JP: the glyphs of the 44 fallback lines [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.aligned/msg.jp_only=44], their ruby, the KoHD ruby). No full CJK atlas.
- Fonts: SIL OFL 1.1 only (redistributable with the MIT engine; licence text shipped in the
  font pack and the repository). Which faces is the owner's taste decision (open question Q1
  in `README.md`); the design needs one Latin face for body text and one CJK face for the
  fallback lines.
- Until the owner's choice at the Stage 3 slice the converter lays out with the design's
  recommended faces (Noto Sans, Noto Sans JP), pinned by hash; the choice replaces the pin and
  re-runs the conversion. Their size classes' pixel sizes are provisional too
  (`converter.psp.params` `font_px_*`; the body size is the one the estimates assume), and the layout
  measures them with the FreeType load flags the atlas renders with (`psp.target`).

## 5. Runtime (`text`)

- `PAGE` binds a page; `MSG` reveals glyphs `[revealed, reveal_end)` at the speed
  (µs per glyph from the header's speed table; the player's setting or the scene override of
  `TEXT_SPEED`), instantly with `instant` or in skip mode, then waits.
- **A message over several pages** (its `pages`: one message our layout split, ruling LR-17) keeps the original's one
  voice and its total time (ruling LR-87), and every page it shows is readable (ruling LR-98). It types each page to
  its end and waits there (the internal wait), then
  binds the unit's next page and types on; `reveal_end` counts in its last page. Without auto mode the internal wait is
  the player's confirm, as at a message's end (a page must be readable before the next replaces it). In auto mode it is
  a timed wait on the one cadence, the typing of all the message's nodes as one call from its start (the typing
  primitive polled on its own draws): the next page shows where that cadence starts the page's first node, plus how far
  the message's earlier turns put it behind that cadence, plus the page's share, but not before the page's typing has
  ended, and not before the page, typed, has shown for its own text's auto delay (below). The shares are of its
  **reading unit's** auto wait (ruling LR-94): the unit runs from one waiting message's end to the next waiting
  message, and its wait (that message's `auto_bytes` × the delay per byte) is shared over every turn in the unit, a
  turn's share the wait the unit's turns have not yet taken (the time their shares put it behind the one cadence, the
  added time below not counted) over the typing nodes still to read in it, times the nodes read since its last turn
  (the earlier messages' text on the page the turn ends, then the page's own; text on a page a page break ends counts
  for no turn), rounded down; the rest is the last page's. A message without its wait flag thus borrows the next
  waiting message's wait: its turns hold, and the time their shares put it behind its one cadence (`unit_hold`, kept in
  a game save) is given back at that message's advance, which counts from its typing's end and from its voice's end
  each less the time the unit's shares put it behind (for the voice, the turns before it was played: a voice carried
  from before the holds kept its time), so the unit ends when the original's would and every op after it keeps its
  time (ops inside the unit move by the holds before them), later only by the added time. **Every turn holds at
  least its page's own text's auto delay** (ruling LR-98): the nodes read since the unit's last turn × the delay per
  byte, counted from the page's typing end (the poll after the one that shows its last glyph), as a message's auto
  advance counts its delay from its typing's end, so the page is shown whole at least that long. Where that ends
  later than the share's turn (a share short of the page's delay: a waiting message with almost no auto wait, a
  distant wait spread over many pages, or a share that starts on the cadence before the page's typing has ended) the
  excess is time the original does not have, since it never turned these pages: our layout's cost, not a change to
  the original's pacing. No auto wait gives it back (the unit ends that much later; the shares of the unit's later
  turns and the waiting message's give-back leave it out), and the timeline models and counts it (`Timeline.added`:
  per turn, the unit, the message's site and the µs). Where the unit meets the player's wait (a choice, a menu, a
  wait for a click), the end or a flow the straight look-ahead does not follow (a conditional jump, a call, a return)
  before any waiting message, there is nothing to borrow, and its turns hold for their own text's delay alone, all
  of it added. The last page's auto advance counts from where the one cadence's typing ends moved by the time its
  turns added, or from the voice's end where that is later, as the one-page message's does (each less the time the
  unit's earlier messages' shares put it behind); so the last page takes the rest of the wait. For every speed whose
  glyph interval is at most its fade (every speed the player sets) each typing poll draws, so the one cadence's polls
  are the one-page message's whatever else presents; it returns later where its turns add time, or where the pages'
  own typing outlasts that return. Its one voice runs on
  across its pages: a turn neither stops nor restarts it. Skip mode shows every page at once and presents the last for
  the message's skip frames (and holds no turn); a load's re-reveal shows its last page. A form feed that has run its
  time is off the page when the next op starts (the records it covered and the name plate, as a clear takes them), so a
  resumable op after an ADV line end finds the page a load's rebuild gives (T-SAVE-RT). `ir.messages` (`textpoll.cadence`) models the
  same turns, and the runtime and the timeline agree on them to the µs (INV-TXT-2, T-HOSTRUN).
- Drawing: one GE sprite per glyph (2 vertices [s:modules:runtime.text.params.glyph_vertices=2]), shadow pass then glyph pass, colour from the
  window style's palette (premultiplied, its entries the colour at the texel's coverage), the sprite's level (the
  window's opacity × a form feed × the glyph's fade-in) a modulation of all four channels, blended as premultiplied
  colour over the frame (`ONE, ONE_MINUS_SRC_ALPHA`, as objects are: `subsystems/render.md` §10); the sprites of
  one palette that follow each other are one colour, whose premultiplied "over" commutes, so each such run is one
  vertex array drawn one call per atlas page (ruling LR-24: a page costs about its sprites' vertices in the display
  list whatever the atlas layout; the converter bounds every page's draw with the runtime's bytes per GE call,
  `psp.textlist`, and adds it to render's bytes of every frame that may draw it against one display list,
  `psp.framelist`, rulings LR-29, LR-39, LR-54); ADV ≈ 0.53 ms [s:cost-model:window_pass.adv_ms=0.53], NVL ≈ 1.81 ms [s:cost-model:window_pass.nvl_ms=1.81] per frame for a full window (`subsystems/render.md` §6).
- The window's panel (ruling LR-126): while the window band shows, a fill under its text, the ADV window's panel at the
  screen's bottom or the NVL window's over the screen, at the level of the player's **window transparency** (the
  original's own option: its configuration screen's slider of ten steps, its window's frame drawn at
  `(9 − v) × 256 / 9`, five at first boot: `runtime.text.params` `window_transparency_steps`,
  `window_transparency_default`) times the window's opacity: the copy's own frame or backdrop relaid for the screen
  where the package holds them (ui.md section 2: a picture drawn 1:1 at the interface layout's place, the window's
  page and name plate over it in the layout's text colours), else a fill whose colour is provisional.
- Name plate: its own glyph run, drawn with the window.
- Records outside the window's page (a choice's options, the backlog view's entries, `ui`'s own texts) are drawn
  through the same emission (`us_text_draw_glyphs`: a frame over the caller's records at an opacity, no typing or
  form feed); the records come checked against the font (`us_text_records`, the backlog store's checked at push).
- The window holds a copy of the page it shows with its name plate (at most
  `runtime.text.params.page_glyphs_max` records), because the unit block can leave the script arena while the page is
  on screen; the text areas' places on the screen are `runtime.text.params.window` `text_x`, `text_y` (provisional,
  as the window's geometry is).

## 6. Backlog (ADR-0049)

- A ring of 128 entries [s:modules:runtime.text.params.backlog_entries=128] in RAM, each `{site key of the MSG, glyphs, voice asset keys}`;
  an entry's glyphs (its line over the pages it ran on, a later page's rows below the earlier's, and its name plate)
  are copied into a 128 KiB [s:modules:runtime.text.params.backlog_store_bytes=131072] backlog page store when the entry is pushed, the oldest entries
  leaving the store to make room, so the backlog view never touches a unit block or the card. Its voices are every
  voice its line's messages took (a message's `voice`, the one a `VOICE_PLAY` before it set: script.md §6), in their
  order, none, one or more, as the original's backlog keeps one record per message with the voice it took (census
  `a99abe5292620a89:73-118`); they are kept, key and this build's id, in a ring of 256 [s:modules:runtime.text.params.backlog_voices=256] voices beside
  the entries, the oldest entries leaving it to make room as they leave the store. A `BACKLOG_ADD` page and a
  choice's log keep the one voice they took.
- The backlog is saved with a game save as MSG site keys and voice keys only
  (`[save.game].backlog`: each entry's voices, a count and their keys; the layout before, one voice key an entry, is
  read and migrated); on load each entry's page is found again through its MSG key in the
  (re-laid-out) unit blocks, so a different layout shows the same lines (INV-DATA-3). This happens lazily, when the
  backlog view opens (ruling LR-35): newest first, each entry's unit block (one on the call stack, else read into the
  free space between the arena's ends) gives its line as the unit's ops before its MSG shaped it (the page bound, each message's
  reveal, the pages a message ran on, a line end or a log starting the next line), each of its voices by its key in
  that unit's key table (one the table lacks leaves the entry, logged); a choice's
  log is the option its variable holds, BACKLOG_ADD's its page. The view waits until every entry is found; one whose
  site the unit lacks, or whose page its unit binds nowhere before it, leaves the backlog.
- **Page restore at load**: the save holds only the resume MSG's key. The runtime finds that
  MSG in the unit, the nearest preceding `PAGE` op, and re-reveals every MSG between them: an NVL
  page saved at its fifth line shows lines 1–4 and resumes typing line 5, whatever the layout
  of the build that loads it (critic SB-06). It reads the unit's ops in their order, so a `CHOICE` between them
  clears the page as its close did, an ADV line end clears it as its form feed did, and a page a feed, a hide or a
  choice cleared since its last message stays clear; a loop that runs a message again on a page without its `PAGE`
  is not followed (the converter gives each round its page). The same holds at any resumable op.
- Voice replay, as the original's backlog (the owner's decision of 2026-12-13; census `3bff02683e192e35`): choosing
  an entry does not go back to its line; it replays the entry's voices, each from the reserved replay slot on voice
  channel 0 [s:modules:runtime.audio.params.backlog_voice_channel=0], stopping any voice playing (audio.md §7), in their order, the next 250 ms [s:modules:runtime.ui.params.backlog.replay_gap_ms=250]
  (15 [s:modules:runtime.ui.params.backlog.replay_gap_frames=15] vblanks) after the one before has ended (`:100-116`, `:108`); choosing an entry while
  another replays starts it at once (`:173-175`), and closing the view stops the replay (`:217`). Every entry replays
  exactly the voices it keeps (INV-TXT-1). Only an entry with a voice can be chosen (`:298-302`, `:453`): the view's
  cursor moves over those the view shows, the view scrolling an entry at a time where none is left that way (the
  original's arrows, `:156-161`) and a page at a time on L and R (its page buttons, `:177-191`), so the entries
  without one are read on the way (ui.md §2).
- `MODE backlog_off` (0x144) suppresses entries; `BACKLOG_ADD` (0x143) adds a backlog-only
  page.

## 7. Seen registry (ADR-0075)

A bitset over every original command and command-less statement of the base machine (a store, a
jump, a branch or a return) of the JP revision's lowered files (132 639
[s1:ir/lower.json#seen.bits=132639] bits, ruling W3-R31): the original's own seen flags, indexed by
file and source offset — a function of the source file only, so it survives re-conversion. Skip-read
reads a message command's bit (61 540 messages [s1:jp/census/census.md «msg calls (message lines): 61540»]);
the VM reads each one's bit before it runs (the scenario loop's hand-off where it differs from the
bit read before, `subsystems/script.md` §5) and marks it after. Each unit block's seen rows (`[unit.seen]`) place
the reads: a row per read, at the pc of the op it comes before, with its bit's rank in its file (the bit is the file's
`seen_first` plus it); the VM reads the rows of a pc in order before it runs the op there, however it arrived, and a
jump target's rows are those after its label in the IR (where rows stand before a label at its pc, the converter
separates them by a `JUMP` to the label: `psp.bytecode`). Stored in the system save with the
revision set; a changed revision set resets the registry (with a one-time notice), because mapping
across revisions is not defined.

## 8. Skip and auto

Covered in `subsystems/script.md` §6–§7: auto pacing by voice end plus `k(w) × auto_bytes`;
skip by the seen registry, with residency throttling. A message over several pages shares its reading unit's auto wait
out over its page turns, each turn holding at least its page's own text's delay once typed (the excess added time),
and skip mode shows them at once (§5, rulings LR-87, LR-94, LR-98). The player's modes reach a message where it stands:
auto mode switched on while it waits for the player gives that wait the auto advance (or page turn) its typing's end
would have had, at once where that time has passed, and switched off it waits for the player again; a confirm, and
skip mode where skip-read lets it, completes the typing and ends the wait at its end, the auto wait too (analysis
note A-15 §3.3). The reading shows which mode runs, skip or auto, as a mark in its corner (`ui`).
