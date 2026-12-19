<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Converter: front ends, middle, PSP back end, reproducible builds

Package `utsusemi` (`converter/src/utsusemi/`, `reconciliation.md` R-14). ADRs: 0003,
0013, 0020, 0022, 0023, 0024, 0030, 0034, 0035, 0037, 0058, 0059, 0060, 0061, 0086, 0088, 0090.
Invariants: INV-CONV-1..5, INV-DATA-1..8, INV-IO-1, INV-PROV-1 (`invariants.md`).

## 1. Shape

```
game copies (outside the repo) ─► utsusemi.bgi  (front end: decode + analyse + lower)
                                      │ IR: units of ops with symbolic assets/text, asset sources,
                                      ▼     site keys, text units
                                  utsusemi.ir   (engine-neutral: timeline, framing, scale,
                                      │          layout, routing, cross-fades, preload, checks)
                                      ▼
                                  utsusemi.psp  (encode assets, bytecode, packs, manifest)
                                      ▼
                       package (outside the repo) + reports (JSON + Markdown, outside the repo)
```

Only `bgi` knows BGI. A future front end (Director, Artemis) would be a sibling of `bgi`
emitting the same IR; nothing is built for it now (ADR-0014). The IR's op vocabulary is the
bytecode spec itself (`spec/bytecode.toml`), with symbolic operands (asset names, text unit
ids, labels) that the back end resolves — one vocabulary, generated encoders.

## 2. BGI front end (`utsusemi.bgi`)

| Step | Modules (today's files) | Output |
|---|---|---|
| decode archives, layers, pictures, sounds, BF_Movie, movies, scenarios | `arc`, `layers`, `picture`, `sound`, `bfmovie`, `movie`, `scenario`, `_native` (C); `assets` (the entry the engine loads, source asset keys, ADR-0090) | asset sources (RGBA, PCM/Ogg + loop, MPEG-1) with their keys, token streams |
| analyse (Stage 1 tools, kept: the oracles need them) | `census`, `openbgi`, `player`, `fold`, `evidence`, `commands` | census, traces, command table |
| align EN/JP and KoHD | `align`, `ui` | alignment tables (profile), texts outside the repo |
| classify the pictures that differ between the copies (ADR-0088) | `picture_sources`, `picture_choices` (the owner's choices) | the source per picture (profile), the review list outside the repo |
| profile (publishable data) | `profile` (schemas, validating writer, the key of the text hashes), `profiles/subahibi/` (the data) | judgements, alignment, UI list, picture sources, archive precedence |
| framing hints and decisions (wave 4) | `cascade` (our own multi-block LBP cascade evaluator, ruling W4-R4), `faces` (the pinned face cascade and the picture's preparation), `hints` (the shown pictures' face boxes and text regions), `decisions` (the owner's cameras and movie aspects) | `hints.json` (by `align --shown`), `framing.json` (by the frame-review page) |
| lower BGI commands to IR | `program` (the stack machine as statements), `specialize` (locals, constants and loops compiled away), `slots` (the whole-game object replay, static and then along the timeline's replay), `motion` (projection, the D3 tween check, sampled tracks), `resolve` (operand asset keys), `lower` | IR units per `spec/bgi-coverage.toml`, with their texts, folded commands, tracks and the operands still pending a note |

Lowering rules beyond the coverage table: one IR unit per scenario file; site keys
`(file, revision, src, kind)` on every resumable and MSG op, and on every op in oracle builds
(ADR-0017); the stack simulation as the census does it (argument values per call site, constant
folding) — it works from the token stream, so the 4 functions [s1:jp/census/census.json#totals.asm_block_functions=4] the decompiler kept as token
blocks need nothing special, and each of the 3 census anomalies [s1:jp/census/census.json#totals.anomalies.leftover_data_unattributed=3] ("leftover data unattributed")
must have a recorded explanation in the profile or data-check fails; `WAIT_FX` appended where
the command blocks (`blocks` in the coverage map, ADR-0086); staging kept as batches, with
`CAMERA` in the batch (ADR-0044) and the particle/rain removal of a full-screen transition its commit's own
(the commit op's doc);
presets expanded (quake, filters); BGI constants (projection distance, auto-mode formula,
effect gate, curve shapes sampled from reference traces, skip pacing measured on the skip traces)
turned into data or into op values (ADR-0019); library scenes become units reached by `CALL`
(ADR-0018), each `CALL`'s mode (push, tail, terminal) its continuation's (`ir.calls`, ruling LR-64); debug commands
refused.

**Two modes (ruling LR-336; `copyset`).** The copies given make the mode, each copy told by the SHA-256 of its scenario
files against the profile's alignment tables and its pictures by its decode digest (decode.json): the HD mode lowers
the JP copy and takes its English from the EN copy and the fan translation (everything in this section); the Steam mode
lowers the EN copy alone - its own scenes, text, pictures, sound and movies, no KoHD chapter (the copy has none: the
title shows no entry for it). The EN copy is another build of the game (its token streams lack the JP copy's added
voices and ruby and differ in places), so what the profile states of a JP site states the EN copy's site beside it
(the text-flood's message, the cropped choice, the EN copy's movie archive and broken voice: `profiles/subahibi/steam.py`,
`procedures.py`, `interface.py`), and the owner's cameras reach the EN copy's shots through `steammap` (the token
streams aligned, then the shot's content compared picture by picture), into the profile's `framing-steam.json` and
`hints-steam.json` (tools/steamprofile.py, from both copies); a shot no camera reaches keeps the default rule and is
listed. The Steam mode has no reference trace of its own: its skip pacing is the JP reference's.

**Picture sources (ADR-0088, critic C-09).** For every picture the front end compares the JP
copy's version with the EN copy's version of the same name (decoded pixels, as `ui.json` already
does) and classifies the difference automatically, without anyone viewing the pictures (the PLAN
tail on the event and special CGs that differ in EN: 161 event CGs [s1:facts.json#pictures.event_cg.differing=161] and 58 special CGs [s1:facts.json#pictures.special_cg.differing=58]
differ in decoded pixels; the classification counts them per class, R-30):
- identical → the JP picture;
- differs only by text (captions, date cards, title cards, UI art) → the EN picture, because the
  read is in English; a text difference in an event or special CG is listed for review (the
  main loop's ruling of wave 1: no measure tells an edit of line art from text, and content edits
  in CGs are what the owner's policy guards);
- differs by mosaic (the EN version lacking a mosaic the JP one has, the EN side showing no mosaic
  signal) → the EN version: owner's decision 2026-11-29, choice «Английские без мозаики»; the
  build lists them with counts (33 event CGs [s1:facts.json#pictures.event_cg.mosaic=33]); a JP mosaic where the EN picture shows a mosaic signal, a mosaic of the EN picture, and a difference that is neither text nor mosaic are listed for review;
- unclassified → listed for review: measures between the thresholds; a class that changes when any
  threshold of the classification moves to either end of its range (the stability rule; a threshold the
  measures depend on is moved by measuring the pair again): the five ranges the wave-1 acceptor-critic measured
  the sensitivity over, and for the others one rule set before their sensitivity was measured over a sweep of
  each (a difference of values, a deviation, the largest mosaic cell, the changed-region map's cell and its count
  of pixels by a quarter either way, a share by a tenth, a count of cells by one, the smallest mosaic cell down to just above the lossy codec's block size and a
  quarter up; `bgi.picture_sources` `RANGES`);
  pictures whose sizes differ, compared on their overlap aligned at the top-left corner and centred,
  the class taken only when both agree (event and special CGs of other sizes listed).
A picture whose EN version has other dimensions than the JP picture is checked at every placement the
timeline shows (pass 4, `ir.placement`); one that does not fit is listed for review (`placement`, recorded by
`utsusemi align --placements` from the check's misfits): of 21 [s1:ir/timeline.json#placements.population=21]
such pictures, the ops of the game name 21 [s1:ir/timeline.json#placements.named_by_ops=21]; the objects show them at
10 [s1:ir/timeline.json#placements.placements_shown=10] placements, with 0 [s1:ir/timeline.json#placements.misfits=0]
misfits, and 14 [s1:ir/timeline.json#placements.ops_placed_by_ui=14] choice sites show them as the options' pictures
(ruling LR-261), which are placed not by the scene's coordinates but by ui's rule (`cli.placement.choice_places`, ui.md
section 3): of the 23 [s1:ir/timeline.json#choices.choices=23] choices drawn with pictures,
0 [s1:ir/timeline.json#choices.moved=0] lie partly in the rows the band cuts and are moved into the screen,
0 [s1:ir/timeline.json#choices.off_screen=0] do not fit it, and 1 [s1:ir/timeline.json#choices.cropped=1], the
grid of one option repeated over the copy's whole screen, stays at its places in the band, cropped as the menus' backgrounds are by
the owner's decision (PLAN.md, 2026-12-13; ruling LR-322), held only while its options are the same and its result is
never read. The package run makes the same check (passes 5-10 run it as `lower` and `convert` do). A system picture of other dimensions (one the system programs load, so the port's own interface lays it out) is
listed for an automatic re-check on that layout (`placement_recheck`, not one for the owner's eye), which `align` runs
(`picture_sources.laid_out` over `interface.drawn_names`): the interface cuts and places each picture by the rectangles
of the copy it draws it from (its menus and gallery the JP copy's, its window pieces the EN copy's; ui.md section 2), so
that copy's picture fits by construction and the other copy's, of other dimensions, never lies there; one it draws
nowhere has no placement and keeps the JP picture. It settles 46 [s1:facts.json#pictures.total.decided_interface=46] pictures
and leaves 0 [s1:ir/timeline.json#placements.awaiting_interface_layout=0]. A picture
listed for review keeps the JP picture until the owner decides; ADR-0088's revisit fired:
466 [s1:facts.json#pictures.total.review=466] of the 640 [s1:facts.json#pictures.total.differing=640] differing pictures are listed. The choice per picture is recorded in the profile
(`profiles/subahibi/pictures.json`: the hashes of its lookup group and label, category, class, source `jp` | `en`, review
reason and who decided the source over them, `owner` | `interface` — identifiers only).

The owner decides on the picture-review page (`utsusemi picture-review`, `cli.picreview`): each listed pair as the PSP
shows it, at its placement in a shot under his camera of that shot, with the difference measured there; his ratified policy is a
suggestion, never written without his action. The page asks only about the pictures a choice changes on the PSP, the ones
`hints.json` holds (the package takes a picture from the copy its row there names), and tells the others by why none
does: the menus' and gallery's art with its thumbnails (always the JP copy's), the window's and the choices' buttons
(always the EN copy's), a picture the port shows nowhere, and one whose EN picture, of other dimensions, does not fit its
placement. A choice lives in the table's own row (`bgi.picture_choices`, `decided` `owner`), over the classifier's source
and beside its class and reason; `align` keeps it whatever it classifies, and fails rather than drop one that names no
differing picture. A choice reaches a package only through `hints.json`, so `align` (data-check's and a player's
conversion's check alike) fails while a row there names another copy than the decision, and `align --shown` makes the rows
again; a package converted before that would show the other picture. An EN picture the owner chose joins the placement
check like one its class takes; a misfit fails the build in his choice's name and is never turned over by
`align --placements`. He decided every picture the page asked about, 201 [s1:facts.json#pictures.total.decided_owner=201]
of them; with his choices 352 [s1:facts.json#pictures.total.source_en=352] of the differing pictures take the EN picture.
The text regions of `hints.json` are measured only for a picture of class `text`, so the framing's counts of text-bearing
shots (section 3) leave out the text of an EN picture he chose over another class.

**b5c9493c052f25d7** (ADR-0037): data-check asserts the counts the adjudication verified — 712 lines [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#files.b5c9493c052f25d7.counts.msg.jp_units=712], of
which 712 line hashes [s1:facts.json#kohd.af_hashes_in_extra=712] and all 516 voices [s1:facts.json#kohd.af_voices_in_extra=516] are found in `fd29ee12a979cb69`, and the cross-file alignment
(`alignment/kohd/b5c9493c052f25d7.json`) pairs 516 of them by voice [s1:facts.json#kohd.af_paired_by_voice=516] and 196 by line hash [s1:facts.json#kohd.af_paired_by_hash=196], 712 with the KoHD
English [s1:facts.json#kohd.af_with_english=712] — so a regression in the cross-file alignment fails loudly (INV-DATA-8).

## 3. Middle (`utsusemi.ir`)

The middle gets the runtime's spec parameters through the generated module (`utsusemi.gen`, from the
same specs the runtime is generated from) and the target's derived facts through one declared interface,
`ir.target.TargetFacts` (a `typing.Protocol` defined in `ir`): glyph metrics per font and size
class (advances, kerning), tile geometry (block size, payload, gutter, swizzle granularity,
T8 rule), the GE cost-model constants and the VRAM map (ruling W4-R7). `psp` implements it (`psp.target`), the
CLI passes the implementation in, and `ir` never imports `psp` (A-DEP-2, critic C-26).

Passes, in order (each consumes the previous ones' results):

| # | Pass | What it computes | Fails the build when |
|---|---|---|---|
| 1 | `lower` (in `bgi`) | IR units from the coverage map | an unmapped command or an unexplained anomaly |
| 2 | `text` | EN/JP/KoHD text attached to MSG ops (alignment, JP fallback, b5c9493c052f25d7) | an aligned unit is missing its text |
| 3 | `layout` | pages with `TargetFacts` glyph metrics, ruby, kinsoku, name plates, NVL accumulation, n:m rules (ADR-0034) | any glyph outside the text area |
| 4 | `timeline` | virtual-clock simulation of every unit in auto mode (EN pacing for planning, JP pacing for the oracle), op-ordered active-effect sets, choices by policy: `ir.replay` walks every path a player can take (every option, every enabled menu button, skip or auto switched at will, sessions carrying the system save) and settles what passes 1 and 3 left to it (the set-up form of the object sites, the window style by path), `ir.timeline` runs the clock and gives the assets in use after every op; `ir.placement` checks every placement the clock shows of a picture whose chosen source has other dimensions than the JP picture (its part on the canvas equal to the JP picture's there, within the extent tolerance of ADR-0019), and a choice's option pictures are placed by ui's rule instead (`cli.placement.choice_places`: moved together into the screen; the package run makes the same check, ruling LR-309) | an op unreachable by every choice policy and not refused; a site still waiting on the replay's paths; a unit or message met in two window styles; a picture of other dimensions that does not fit a placement and that pictures.json does not list for review (`placement`); a choice whose option pictures do not fit the screen together; an op naming a picture of other dimensions that neither rule follows; a path whose call stack passes `limits.call_depth`, or a call on a cycle that grows it (`ir.calls` over the replay's call graph) |
| 5 | `shots`, `framing` | shots between full-screen transitions; camera per shot from the union of face hints and text regions ahead (H4); counts of text-bearing frames (H4-text) | a shot without an approved camera (once the review exists) |
| 6 | `scale` | stored scale per picture = min(largest on-screen scale, native), variant chains, class-C partner groups (ADR-0020) | — (magnification beyond native is allowed and listed) |
| 7 | `route` | audio format by use and length, SAS loop alignment, clip-allocator simulation, decoder counts and degrade sites (ADR-0023, ADR-0024) | a clip allocation fails at some frame |
| 8 | `masks`, `xfade`, `prerender` | baked static masked sprites; cross-fade pair classes G/C/X and boxes in the pair frame; diffusion variants per (asset, step) (ADR-0013, ADR-0030) | a layer moves on screen under diffusion |
| 9 | `preload` | `PRELOAD` placement (pictures, clips, unit blocks) with deadlines | working set + in flight > `pool_floor_blocks`, or a deadline infeasible |
| 10 | `cost`, `budget` | per-frame GE cost over the active sets after opaque-cell culling, class C's boxes and moving masked sprites on the GE, the blur factor per site, the 20 worst frames [s:modules:converter.ir.params.cost_top_frames=20]; every magnify rectangle against the VRAM allocation `magnify`; card, RAM and pool tables | a frame over 14.0 ms [s:cost-model:budget.ge_frame_p99_ms=14.0] with no remedy left (render.md §6); a magnify rectangle at canvas scale that does not fit the `magnify` allocation of 72 960 B [s:vram:alloc[3].bytes=72960] (T-DATA-CONVERT) |
| 11 | back end (`psp`) | encode, pack, manifest; the script arena floor from the replay's call graph, the calls' modes and the blocks' sizes (`ir.calls`, ADR-0018) | a `CALL` whose mode its code contradicts; a path whose call stack or deferrals pass `limits.call_depth` or `limits.deferred` |

**Pass 5 as built (wave 4, decisions D2-D5, ruling W4-R5).** The shots are gathered on every path of the whole-game
replay (`ir.shots`, a replay observer that carries the scene: the background and its transform, the objects at their
placements, the staged changes, the window's style; a staged change applies at its batch, a transition's or a
`COMMIT_NOW`'s: the pass as part A built it followed only the transitions' batches, so the bust-shots a scene shows
mid-shot were missing from their shots' faces, hints and review groups; ruling W4-R11), so pass 5 runs on pass 4's
replay before pass 4's clock, and the
clock and its oracle checks run on the units with their cameras. A shot opens at a full-screen transition (a commit
whose `clear_below` is not zero). Its stable name, the key of the owner's decision, is its unit's file hash and the
source offset of the command whose transition opens it; a transition no source command made would take the offset of
the last source-command op before it and its ordinal among the shot openings after that op (none does:
0 [s1:ir/timeline.json#framing.named_by_ordinal=0]), so the ops the converter inserts never rename a shot.
4146 [s1:ir/timeline.json#framing.with_batch=4146] shots open with a batch, whose camera slot takes the shot's
`CAMERA` (staged: it applies with the batch, INV-SCR-10). Each of the 30 [s1:ir/timeline.json#framing.session_starts=30]
session roots starts with an unstaged `CAMERA` of no time as its first op, the camera of the session's first shot
(2 [s1:ir/timeline.json#framing.session_starts_showing_pictures=2] of them show a picture). A root another unit also
calls runs that op at the call too, so its first shot starts there; where a picture shows at the call
(0 [s1:ir/timeline.json#framing.linked_by_a_root_call=0] calls in the game) the caller's shot and the root's
first shot share one camera (one hint from what both show, one review group; the build fails when their cameras
differ). A pan is the batch's staged camera at its start and an unstaged `CAMERA` tween to its end over the decision's
time on the game's move curve (its cosine ease, A-8), the first op after the transition has ended (after the commit, which
waits for it); crop with scroll for a text-bearing picture is this same pan. The face hints come from the pinned MIT
anime-face cascade read by the converter's own evaluator (`bgi.cascade`, `bgi.faces`; ruling W4-R4), run once per
picture the timeline shows on the picture the port shows; the profile's `hints.json` holds them with the text regions
(`bgi.hints`), and data-check detects them again and compares (two runs equal). Of the
1238 [s1:align/hints.json#classes.sprite.pictures=1238] bust-shot pictures the detector finds no face on
137 [s1:align/hints.json#classes.sprite.no_face=137], of the 657 [s1:align/hints.json#classes.event_cg.pictures=657]
event CGs on 443 [s1:align/hints.json#classes.event_cg.no_face=443]. A converter-made picture takes its source
picture's boxes through its kind's geometry (`bgi.hints.shown_hints`, ruling W4-R13): a baked masked sprite keeps its
picture's frame (30 [s1:ir/timeline.json#framing.derived_hinted.bake-mask=30] shown), a flipbook clips them to each
pattern's rectangle (8 [s1:ir/timeline.json#framing.derived_hinted.flipbook=8]); a frame sequence
(1 [s1:ir/timeline.json#framing.unhinted.frames.pictures=1]) and a picture outside the still classes
(1 [s1:ir/timeline.json#framing.unhinted.other_class.pictures=1]) keep no hint, named by their key hashes in the facts.
The camera of a shot (`ir.framing`): the union of its faces and picture text regions on the canvas, centred in the
screen's window when it fits there; where the shot shows text in the bottom window, the band above that window's
panel (the positioned text of 0x146/0x147 lies inside the window's text area, so the panel is the screen-space text
region); an NVL shot or one whose window shows no text uses the whole screen; else the window keeping the most faces
whole, the miss listed. Shots whose faces do not fit (99 [s1:ir/timeline.json#framing.reasons.faces_do_not_fit=99]),
with no face found (2113 [s1:ir/timeline.json#framing.reasons.no_face=2113]) or with picture text
(54 [s1:ir/timeline.json#framing.text_bearing_shots=54], of which 20 [s1:ir/timeline.json#framing.text_cannot_fit=20]
cannot fit one window: ADR-0026's count, crop with scroll the default the owner decides from) need the owner's look.
The frame-review page decides groups: shots whose key frames show the same composition, which show the same pictures
at the same placements anywhere and use the same band, share one decision (overridable per shot, the override kept in
`framing.json`), 1794 [s1:ir/timeline.json#framing.groups.total=1794] groups for the
4176 [s1:ir/timeline.json#framing.shots=4176] shots, in the order faces that do not fit
(69 [s1:ir/timeline.json#framing.groups.faces_do_not_fit=69] groups), text
(34 [s1:ir/timeline.json#framing.groups.text=34]), no face found
(916 [s1:ir/timeline.json#framing.groups.no_face=916], event and special CGs before backgrounds), then the fitting
ones (775 [s1:ir/timeline.json#framing.groups.fitting=775]) for batch approval. Until `framing.json` exists the hints
are the cameras and the shots are counted unreviewed; once it exists a shot without the owner's camera fails the build.

**Pass 6 as built (wave 4, decision D6).** `ir.scale` walks the whole-game replay once more, on the units with their
cameras and masks, and gathers every draw of every picture with its on-screen scale: an object's scale (the lowering
resolved the depth into it and samples a depth tween into a track), the background's and the scene's transforms, the new
scene at a zoom-through's turn, a depth shake between the factors at its depth less and plus its amplitude, and the
camera's scale; a rule mask and an object's mask are drawn over the canvas at the camera's. A staged change applies at
its batch, a transition's or a `COMMIT_NOW`'s (the pass as part B built it followed only the transitions' batches, so
the pictures shown only through a staged cross-fade had no stored scale; wave 4, part C-i). Of the
2526 [s1:ir/timeline.json#scale.pictures=2526] pictures drawn,
1997 [s1:ir/timeline.json#scale.stored.canvas=1997] are stored at canvas scale and
23 [s1:ir/timeline.json#scale.stored.native=23] at native resolution, which is what the
23 [s1:ir/timeline.json#scale.beyond_native.pictures=23] pictures drawn beyond native at
45 [s1:ir/timeline.json#scale.beyond_native.sites=45] sites get (render.md §10);
36 [s1:ir/timeline.json#scale.with_chain=36] have a variant chain and 77 [s1:ir/timeline.json#scale.cropped.pictures=77] a crop
chain (ADR-0020, resources.md section 5, rulings W4-R16 and W4-R18 item 2: one whose variant alone exceeds the pool, the
others named by pass 9's feedback round), 82 [s1:ir/timeline.json#scale.cropped.variants=82] of their levels cropped. INV-GPU-6 is checked over every draw
(0 [s1:ir/timeline.json#scale.inv_gpu_6_violations=0] violations; a violation fails the build with its site). The
partner groups are pass 8's (below): each of the 85 [s1:ir/timeline.json#scale.partner_groups=85] groups stores its
pictures on one scale lattice, each at the smallest halving of the group's largest stored scale (capped at native) at
or above its own (459 [s1:ir/timeline.json#scale.raised_by_partners=459] pictures moved up onto it), their chains
halving on, so the two pictures of a fade draw from variants of one scale (render.md §9, ruling W4-R11).

**Pass 7 as built (wave 4, decision D7).** `ir.route` gives every sound its format and path by the op that plays it and
its length (audio.md §3), mono where the front end's measurement (`utsusemi channels`) finds the channels equal, its
samples those the decode gives (the same measurement: the encoders store them, which can be more than the header's frame
count, so a clip's buffer and a stream's header bound follow them while its play length stays the header's, ruling
LR-85), and a looping clip its loop aligned to whole ADPCM blocks (ADR-0024; the game plays its looping sounds through `MUS_PLAY`, and a
short one is a looping SAS clip, ruling W4-R7: 21 [s1:ir/timeline.json#route.sas_loops=21]). `ir.mixer` runs the
runtime's mixer over the planning run and over a skip-mode run of every unit (streams with their fade tails and the
degrade rule, SAS voices, the clip allocator, the loop pool with one buffer per asset, the ADSR attack of a fade-in a
SAS clip's volume steps could not finish in time, the steps of a clip's other volume changes checked against INV-AUD-6,
its steep ramps and instant changes counted, ruling W4-R8), every failure with its site.

**Pass 8 as built (wave 4, part C-i, decision D8, ruling W4-R10).** Its masks and cross-fade classes run on pass 4's
replay after pass 5 and before pass 6, which stores the pictures they draw and their partner groups; the pair tables
follow pass 6, at its stored scales. `ir.masks` follows every masked sprite on every path of the whole-game replay: of
the 35 [s1:ir/timeline.json#masks.sites=35] masked set-ups,
31 [s1:ir/timeline.json#masks.still=31] keep the lowering's baked asset (each with one placement: one key, one
content) and 4 [s1:ir/timeline.json#masks.moving=4], which a tween or track moves under their mask, show their picture
with an `OBJ_MASK` right after their `OBJ_SET` (the rewrite is checked on its own result). Analysis note A-5 E4 traced
five moving sites: the fifth's move takes its sprite to the place it already holds (a tween between equal ends), and
the scene shake it counts comes after a full-screen transition has freed the sprite. Of the set-ups,
18 [s1:ir/timeline.json#masks.sites_without_alpha=18] mask a picture without alpha (A-5 E2's count; masked as opaque,
render.md §5). `ir.xfade` records every cross-fading pair on every path,
4152 [s1:ir/timeline.json#xfade.pairs=4152] pairs at 8297 [s1:ir/timeline.json#xfade.sites=8297] sites,
4 [s1:ir/timeline.json#xfade.sites_with_old_by_path=4] of them with an old picture that differs by path, and compares
the decoded pictures' alpha in each pair's common frame:
2771 [s1:ir/timeline.json#xfade.by_class.G=2771] are class G and
1380 [s1:ir/timeline.json#xfade.by_class.C=1380] class C, the differing pixels spanning the whole frame in
1094 [s1:ir/timeline.json#xfade.boxes_whole_frame=1094], and
1 [s1:ir/timeline.json#xfade.by_class.X=1] takes class X, its pictures' lattices not coinciding (a picture anchored at
another origin than the pair's: render.md §9, ruling LR-84). Two pictures with identical alpha stored at different
scales are not identical as stored, so the partner groups join the pictures of every foreseen pair, stored on one
scale lattice per group (ruling W4-R11), each pair's variants are checked at the scales both pictures are drawn at,
each class-C box is taken at the larger scale both pictures have, widened by the resampler's reach and checked against
the pixels again, and the pair tables of
86 [s1:ir/timeline.json#xfade.units_with_table=86] units hold the entries (a pair is listed in every unit its fade
can still be running in: 1 [s1:ir/timeline.json#xfade.cross_unit_pairs=1] pair runs into
3 [s1:ir/timeline.json#xfade.cross_unit_entries=3] other units, ruling LR-39; each class-C box in the pair's stored common
frame); a box the pair table's fields cannot hold fails the build. `ir.prerender` (part C-ii, decisions D8, D9) implements the diffusion operator from analysis note A-4
(our seeded vector map, the displacement at full level, the bilinear source in eighths, the frame's border transparent
black) and records on every path what each diffusion step shows, with where each picture lies on the frame: its
3 [s1:ir/timeline.json#prerender.diffusion.sites=3] sites take the strengths 6 to 256
[s1:ir/timeline.json#prerender.diffusion.strengths[0]=6,#prerender.diffusion.strengths[10]=256] (A-4 E4's). Option A
or B per site (render.md section 8.1, ruling W4-R18): `fit` measures every run of a diffusion at the minimum reading
time, the units that hold or run a stepping one each run from every state the replay enters them with, and a site of
a run whose next step's variants cannot be read under resources.md section 6's rule in the time a step lasts takes
option B, no variants: the
2 [s1:ir/timeline.json#prerender.diffusion.warp_sites=2] flicker sites (a stepping site no session runs fails the
build), whose `DIFFUSE` ops get the `warp` flag beside their strength, so the runtime warps there (ruling W4-R19). Under option A a layer moving under a diffusion or a picture at two placements in one step fails the build,
and each variant's derived key names what decides its pixels (the map's seed and strength, the placement: a
background's own transform and the scene's apart, the scene's after a marker; ruling LR-2). The maps
are seeded per unit and strength (ruling W4-R14: the original draws a fresh map at every execution, so none belongs to
a site), a `DIFFUSE` step is the strength's rank among the unit's distinct strengths, and the variant table of
1 [s1:ir/timeline.json#prerender.diffusion.units_with_table=1] unit holds
3 [s1:ir/timeline.json#prerender.diffusion.variants=3] entries, one per picture and step, each checked against the
replay as the IR holds it. Its
4 [s1:ir/timeline.json#prerender.hard_light.set_ups=4] hard-light set-ups get one derived key holding their two
terms, which their `OBJ_SET` names (ruling LR-2), stored at their picture's scale and chain, and one that takes part in
a cross-fade, a mask or a diffusion fails the build.

**Pass 9 as built (wave 4, part D, decision D10).** It runs after pass 8 and before the planning run, so the clock, the
mixer, T-TRACE and the skip check run on the units with their `PRELOAD`s (no time, no draw, never between two ops of
one source command: both trace checks unchanged). `ir.residency` carries what a frame pins along every path of the
whole-game replay (resources.md section 4: the background and objects, the staged batch, the pictures still fading out
until a wait on their target or the fade that forces them to their end, an object's mask and a running rule mask,
every variant a draw selects over the scales a running motion passes, a zoom-through up to its turn (render draws the
new scene from those levels, ruling LR-109), the unit's diffused variants at their step while the diffusion stands at
full level, a hard-light picture's asset of its two terms) and sizes each picture's variants as 8888 tiles
through `TargetFacts`' tile geometry from the frame of the copy the port shows it from (decision D10: an upper bound
the texture encoder's lossless T8 can only lower); the largest working set is checked against the RAM budget's pool
(INV-MEM-3). `ir.preload` plans on every unit's session at the minimum reading time (each message clicked through
after its typing, the voice cut, every other wait honoured) a `PRELOAD` for each use of a picture variant and each play
of a clip (resources.md section 6), every one pinned until its use, its deadline the least time to the use at any reading
speed (that clock's time, but a wait on a change started before the `PRELOAD` with a player's or a voice wait between
counts nothing: a slower reader may have let the change end; ruling LR-66), and checks at every item the loader, earliest
deadline first, against each deadline (INV-IO-1) and the pinned and preloading blocks against the pool (INV-MEM-3); the
mixer allocates a clip from its `PRELOAD`. As ruled in W4-R16: a `PRELOAD` goes only in a unit whose run is on the call
stack at its use, and its pin is released (`release`) at the first op of every path from which its use is no longer
reachable; a clip's `PRELOAD` only where the clip region has room on the planning run, room that leaves every earlier
play its buffer (the mixer's run with `room`, repeated, each round moving the loads the one before found without room
to the first later op of their unit, before their plays, where the region has room again, `Mixer.room_at`, or leaving
them out where it has none, for at most `cli.preload.ROOM_ROUNDS` rounds; ruling LR-154); every session's start loads what cannot be read in time from it; pass 6 gives a
picture whose variants do not fit beside a frame's working set a crop chain (`ir.crop`, resources.md section 5: each
level of its chain stores the region its frames show), pass 9 feeding back the pictures pinned or preloading where
INV-MEM-3 fails through one feedback round (pass 6 to pass 9 run once more, ruling W4-R19; a second round that names new
ones fails; the ops then name a chain whose first level is cropped by that level's key, and the timeline takes a flipbook's
interval or a sequence's rate for it from the picture it crops, `ir.timeline.cropped_of`, ruling LR-154). Unit blocks'
`PRELOAD`s (`ir.blocks`) go in each `CALL`'s lead-in by the same rule at the blocks' sizes (where the lead-in admits too
little, earlier in the caller's frame, under the blocks of the `CALL`s passed: resources.md section 6), which the back
end gives: the
plan's hook places them at the encoder's fixed point (ruling LR-7) and `convert` prices their reads at the final sizes
(resources.md section 6); the script arena floor is the pack's. As ruled in
W4-R18: the plan runs every unit's sessions callees first, each choice taking the first option no session has taken
there, else cycling, a unit's sessions running while one takes a new option and a choice they met has one left, so
every option of every choice met is taken
(untaken: 0 [s1:ir/timeline.json#preload.coverage.choice_options_untaken=0]); then (ruling W4-R19) each unit holding a
use of the whole-game replay at an item no session runs, a `CALL` or any other item no session runs (a path a flag
decides with no use of its own may hold the load of a use beyond it), and each unit calling it, runs once more from
every state the replay enters it with, a session kept where it plans such a use or where the plan so far leaves a use on
its path without its load: another path's load of the same use does not serve it (`ir.preload.check` on its path from
its own start load, ruling LR-109)
(11 [s1:ir/timeline.json#preload.coverage.remainder_units=11] units,
652 [s1:ir/timeline.json#preload.coverage.remainder_sessions_run=652] sessions run,
15 [s1:ir/timeline.json#preload.coverage.remainder_sessions_kept=15] kept,
2 [s1:ir/timeline.json#preload.coverage.remainder_sessions_kept_for_a_load=2] of them for a load). What stays uncovered is counted: the replay's
79 [s1:ir/timeline.json#preload.coverage.uses_at_items_no_session_runs=79] uses at items no session runs (a state no
entry gives) and
870 [s1:ir/timeline.json#preload.coverage.uses_no_session_plans_at_items_run=870] at items a session runs whose asset
no session uses there (the scene another path or caller brings, which no entry state gives, or a span the replay, which
has no clock, holds until a wait). On a session's clock a layer pins only the variants still ahead of its running motions (a
tween's progress on its curve, a vblank late and the lesser of a linear and a reciprocal lerp; a track's keyframes from
its current segment on; one that has ended settles: ruling W4-R18 item 3, W4-R19's per-frame span; motions run in real
time, so what one has passed at the minimum reading time it has passed in every slower reading; skip mode may stall,
which the residency stall rule covers), so the working set and INV-MEM-3 are measured on the sessions; the replay, which has no clock and holds a span until a wait, fails a site above the pool
only where no session runs it. After pass 9 the staged batch is checked on every path of the whole-game replay
(`ir.batch`, ruling LR-11): the ops a batch holds until its commit against the runtime's table, `[limits]
staged_batch`; an op that would join a full batch fails the build.

**The hand-off (ruling LR-7 item 1).** The middle hands the back end a typed package plan (`ir.plan`, built by
`cli.plan` after pass 9): every asset the units name with its pack class (ruling LR-4, its fifth rule: a picture by its category,
a sound by its kind of use, a movie, a track and a menu by kind), its kind and its recipe (a picture: the picture whose
pixels it shows, the stored scale of each variant of its chain and of its cropped variant's, the region a cropped
variant holds, the anchor its lattice is drawn on, whether it is a mask, a baked mask's placement, the next variant; a
sound: its route; a movie: fit or crop, ADR-0035, fit until the owner's review, and its audio stream); per unit its
pages and seen flags (ruling LR-12); the curve tables, the characters, the auto and speed tables, skip mode's frames
per page, `pool_floor_blocks`, pass 9's unit-block preload plan (`Preloads`: `ir.blocks.Hook`, which places the
blocks' `PRELOAD`s at the back end's fixed point) and the new-game root the front end names (`bgi.lower.ENTRY`), whose
unit index the pack writes as `[script.header]` `entry` and the re-read checks (ruling LR-134). `plan.check` fails a
new-game root that is no unit and an asset a unit names that the plan holds no recipe for, and `plan.magnify` a `MAGNIFY` rectangle the runtime's magnify copy cannot hold at a fractional
offset (spec/vram.toml `magnify_stride_px`, `magnify_rows`; ruling LR-85). The pack gives a variant chain's levels
consecutive ids and each picture's index entry its chain and stored scale (ruling LR-83). `utsusemi convert` runs passes 1-10 on the copies, the plan, then the back end
(`psp.package`): each asset's bytes from the front end's decoded copies (`bgi.sources`) through its kind, encoded in
worker processes into the incremental cache (`common.lifetime.pool`: the workers end with the command however it
ends, a SIGTERM stopping them at once), then laid out by `pack` and written by `manifest`.

**Pass 10 as built (wave 4's fix round, decision D11, rulings W4-R16, W4-R17, W4-R21, W4-R22, W4-R23).** `ir.cost` runs
after pass 9 on the units the runtime runs and walks the whole-game replay once more over pass 9's scene model
(`ir.residency`), `ir.draws`' geometry with its placements followed, and the effects it follows itself: the window and
its style, the colour filter, the blur's half-width range and its op, the magnifier, diffusion, the lights and the rain,
a running `BG_RULE`'s mask, the cross-fades. Every frame of every path is then the
op-ordered active set during some body item (render.md §3.2 and §12: an effect runs from its start op to a wait on its
target, its end op or a forced end, whatever the click timing; an op that waits draws what fades out in its wait; a
commit draws its commit frame, the scene before the batch and the copy into SNAP, and its transition's frames, the
scene after it and the composite; from a zoom-through's turn the new scene drawn magnified, each picture at its draw
scale times the turn's, at its bound, with no copy and no composite, ruling LR-109). Each is priced from `TargetFacts`' cost model (render.md §3.3 and §6: Check 3 item 12's
rates at their medians with the load's term once a frame, Stage 0's other passes, the coverage composites' medians Check
3 item 2's): every picture's covered pixels at the larger draw scale its motion passes,
at most the screen, and where that bound puts the frame over the budget, the pixels it draws after opaque-cell culling
(`ir.cull`, render.md §6's first remedy: from the pictures' alpha that pass 8 decodes, a cell covered when it is under
opaque tiles whatever their phase at every end of the frame's motions, a lower tile skipped when every cell a tile
reaches is covered; a picture whose placement the replay does not follow at most its alpha crop at its draw scale,
since the runtime draws a picture's stored crop, never the transparent rest of its frame), at the
object rate, twice in hard light; a moving masked sprite's footprint at the coverage composite's rate (render.md §5); a
clear without a background, the rule passes, the filter by kind, the blur at the costliest width its range passes, each
width at its own price from Check 3 item 1 with or without a transition in the frame (render.md §7; at twice its factor
where its op carries one), the magnifier, diffusion's warp (the option-B sites and every level fade),
the window band by style; a cross-fade by its pair's class (G two draws, C those and its difference box's screen
pixels at the coverage rate and a draw's, X two); the lights and the rain at their live bounds (analysis note A-14 §3.6: the births within a light's longest
slot time at the site's interval, at most the game's group maximum; the rain's amount times the stages a drop lives):
the GE draws the share of the live lights a frame shows (18 % [s:cost-model:particles.drawn_pct=18], analysis note
A-18 §3.6; ruling LR-30), each light's mean cover (A-18 §3.3, at canvas scale) twice, into the glow's colour sum at the
object rate and its alpha sum at the indexed rate, with the glow's band passes (render.md §8, ruling LR-40), and the
share of the live streaks an image shows (37 % [s:cost-model:particles.streaks_drawn_pct=37], A-18 §3.9), each its
pixels at the object rate; the CPU updates every live light and streak (ruling W4-R17) and builds the drawn lights'
draw, at the fx smoke's measured times (ruling LR-51). Render.md §6's remedies apply to a frame over the GE budget
(the blur factor into its `BLUR` op, then its class-C and class-G pairs moved to class X in the pair tables, each in the
order pass 8 chose from its pictures, the largest saving first; `ir.remedy` writes them into the units, and
`ir/cost.json` lists each moved pair with the site of the frame that moved it, its class before, its order and its
error area, render.md §9). The replay has no clock, so a track-driven object stands at its whole track's bound and an outgoing
picture until a wait; the frames it puts over the budget are priced again frame by frame on the session clock
(`ir.clocked`, ruling LR-51): on the minimum-reading sessions of the units that hold them (pass 9's clock, callees
first, choosers that together take every option), at every vblank an item's frames last, a tracked object at its
track's keyframes around the frame's time (followed by the culling, an occluder where the track leaves it at full
level), an outgoing picture gone a vblank after its fade's end, a cross-fading object drawing its new picture once a
vblank after its cross-fade's own end (ruling LR-193); the minimum-reading clock being the earliest a reading
gets anywhere, a frame held over a wait on the player runs on until its tracks have passed their keyframes, and a track
begun before such a wait stands anywhere ahead of the clock's place. A frame's geometry no session meets keeps the
replay's price; the remedies then run again. Where hardware runs measured a site (`--measured`: `tools/sitetimes.py`
from the runs' telemetry, rulings LR-193 and LR-198), they rule over the model: a frame the model puts over the
budget at a site the runs drew within it, as they drew it, takes no remedy and fails nothing, its measured time listed in
`ir/cost.json` (`measured`); a run measured a site over the budget where its GE p99 there is, or where more of its
frames than [s:cost-model:measured.ge_misses_max=0] missed their vblank on the GE with its time over the budget (render.md
§6; `ir.pricing.measured_over`), and such a site takes the remedies toward the measured overshoot whatever the model
prices it at, is accepted where none within the owner's share reaches it and is listed with its outcome
(`measured_over`, ruling LR-273), one the lights tip over accepted provisionally until the owner's decision on them
and listed apart (`owner_pending`, ruling LR-297), its misses that were not the GE's listed for the engine
(`engine_misses`); elsewhere a frame's verdict is banded by its class's error against the runs (ruling LR-200):
certain over takes the remedies, certain within and to measure take none, and the sites to measure go to
`ir/to_measure.json` for the PSP's session windows. By the owner's decision (ruling LR-207, render.md §6) a remedy moves
a pair to class X only within his error share, and the frames over the budget that keep their pair's exact mix or have
no remedy are accepted as listed (`accepted_by_owner`), not failed. The loop (ruling LR-201): `tools/sitetimes.py` gathers every run's
times and misses by site by the run judge's own attribution (`slicekit.windowcheck.sites`, the only one: the run's ops
paired with the timeline's steps, a frame at the drawn site whose op last started on the run's own clock, a miss with the
frame whose work overran, the GE's with the frame whose list it drew; lane COSTLOOP: a second attribution on the
timeline's clock over every step put a sixth of the acceptance run's misses on other sites), a conversion writes
`ir/site_prices.json` (each site's costliest frame before any remedy, its class, the class-C pairs it draws),
`tools/bands.py` fits the bands (per class the 5th and 95th percentiles of (model - PSP) / PSP over the sites the runs
drew as priced, from frames whose GE was the longer side) into the measured-times file, and the next conversion reads
it. A frame still over fails with its site and what tips it, as does a live
bound above the runtime's cap (INV-TIME-3's converter half). `ir/cost.json` lists the 20 [s:modules:converter.ir.params.cost_top_frames=20] most expensive distinct frames, each at the first site that shows it, with their
stacks; the first five are what Check 3 item 3 replays (check3.md). With the measured rates of Check 3 items 2 and 12
and the runs' measured times it priced
15663 [s1:ir/timeline.json#cost.frames=15663] distinct frames at 22867 [s1:ir/timeline.json#cost.sites=22867] sites,
4464 [s1:ir/timeline.json#cost.culled_frames=4464] of them after culling and
223 [s1:ir/timeline.json#cost.clock.frames_met=223] on the clock, the most expensive at
29.104 ms [s1:ir/timeline.json#cost.worst_ms=29.104] (a cross-fading stack whose class's error band straddles the
budget: a site to measure, listed in `ir/to_measure.json`, not remedied; the densest lights site, its
16384 [s1:ir/timeline.json#cost.lights_bound_max=16384] lights alive, prices well within the budget once the GE draws
the share a frame shows), and 0 [s1:ir/timeline.json#cost.over_budget_sites=0] sites keep a frame over the budget that
fails the build after the remedies: every site whose frame the model puts over is one to measure, one the runs drew
within the budget, or one they measured over (`measured_over`: remedied, or accepted as listed where no remedy within
the owner's share reaches it, `accepted_by_owner`, among them the frames the masked composite alone puts over, most in
ruling LR-51's zoom unit; Check 3 item 3 measured the zoom unit's over on the PSP: render.md §6; the hard-light stacks
fit once a picture the replay does not place is priced at its alpha crop). Pass 10's budget part (`ir.budget`, wave 5) runs on the package as written (`convert`, its
`budget.json`): the card per class against the card's free space, each working-set picture's blocks against the
blocks pass 9 took it at, each clip's against its route's buffer, the font pack against the atlas region, the pool
floor against the pool (resources.md sections 2 and 5); a broken budget fails the build with its asset.

## 4. PSP back end (`utsusemi.psp`)

| Encoder | Input → output | Notes |
|---|---|---|
| `target` | `TargetFacts` for the PSP: atlas metrics, tile geometry, cost constants, VRAM map | the only object `ir` sees |
| `texture` | RGBA at stored scale → 8888 premultiplied or lossless T8, 128/256-px tiles [s:formats:meta.tile_8888.block_px=128] [s:formats:meta.tile_t8.block_px=256] with 1-px gutters [s:formats:meta.tile_8888.gutter_px=1], swizzled, opaque-tile mask, variant chain | resampling: premultiplied alpha, Lanczos-3 in gamma space (ADR-0020; look reviewed by the owner, Q5) |
| `pcm` | PCM at any rate → PCM at 44.1 kHz [s:formats:meta.pcm_rate_hz=44100] (band-limited, a loop body resampled as one period), before `vag` and `mp3` | the few sounds at another rate, a looping clip's body to whole blocks (ADR-0024) |
| `vag` | PCM 44.1 kHz [s:formats:meta.pcm_rate_hz=44100] → VAG ADPCM with block-aligned loops | exists (moved from `tools/`, R-16) |
| `mp3` | PCM → MP3 CBR 128 kbit/s [s:modules:converter.psp.params.mp3_kbps=128] (LAME, pinned) with the decoder delay and the frame index | |
| `movie`, `h264`, `psmf` | MPEG-1 → H.264 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272] at the source 25 fps [s1:jp/inventory/inventory.json#summary.movies[0].streams[0].fps=25.0] (x264, pinned, Stage 0 settings) → PSMF | `h264`, `psmf` exist (moved from `tools/`, R-16); `psmf` rewritten from analysis note A-7 (R-17); `movie` encodes and muxes (moved from `tools/gen_media.py`, ruling LR-7) |
| `atlas` | fonts (OFL, pinned by SHA-256) → T4 glyph atlases of exactly the used code points | FreeType through a pinned wheel |
| `bytecode` | IR ops → words (generated encoder), site tables, pair and variant tables | |
| `package` | the package plan (`ir.plan`) → every asset by its recipe (the derived kinds' pixels through `derived`), the script, the font; the incremental cache | the hand-off (§3) |
| `pack` | assets → pack files, indices, unit blocks, script directory | `spec/formats.toml` |
| `manifest` | the build manifest: input hashes, tool versions, the converter (its files by SHA-256: a commit cannot name a tree with changes), every pack's SHA-256 with its package id and header CRC zeroed, package id (the hash of the rest, ruling LR-4) | |

Incremental rebuilds: every encoded asset is cached outside the repository under the hash of
(its inputs' content, the encoder's version, its parameters), so a re-conversion re-encodes only
what changed; cache hits produce the same bytes as a fresh encode (T-REPRO compares both). The
recipe is the plan's asset (its identity names its sources' content); the front end adds what its
keys do not name (the copy a picture is shown from, with that entry's content); the encoder's
version is the code its kind's encoding reaches, definition by definition (`common.codedigest`), with
the pins of the tools it runs, `uv.lock` and the interpreter, so a change to a pass or an encoder
that an asset's encoding does not reach keeps its file. The packs are written one asset at a time
(`pack`, `manifest`): no step holds the package in memory.

## 5. Reproducible builds (ADR-0059)

- Same inputs (game files by SHA-256, converter commit, `uv.lock`, external tool versions)
  → byte-identical packs (INV-CONV-1). Mechanisms: no timestamps or host paths in outputs;
  every iteration sorted (dicts by key, files by name); multiprocessing results reassembled in
  input order; seeded RNGs only (diffusion maps: seed = hash of the unit and the strength, ruling W4-R14); floating point only
  in steps whose outputs are quantised with an explicit rounding rule and tested for
  cross-run equality; external tools invoked with fixed arguments and thread counts
  (x264 `--threads 1` for determinism, lame CBR).
- Pinned external tools: `tools/versions.toml` lists lame, x264, ffmpeg and FreeType (through
  its wheel) with exact versions; `utsusemi.common.run` refuses to call a tool whose
  `--version` differs. The tools this repository builds itself (the OpenBGI tools and the reference
  player) are checked by the commit and the binary SHA-256 their build stamp records.
- Check: `make data-check` converts twice, with different `PYTHONHASHSEED` values, into two
  folders and compares every file they write byte for byte, the IR documents with the packs
  (`testing.md` T-REPRO) — hash-seed changes expose any set-iteration order that reaches an output;
  the gate does the same on the synthetic package and on the middle's passes over synthetic units
  (T-REPRO-SYNTH). The manifest records everything needed to reproduce.

## 6. Data rule

The converter refuses an output directory inside the repository (as today). Reports with game
text (alignment review, layout review) go only to `psp3000-data/out/`. The profile in the
repository holds identifiers, keyed hashes and coordinates only (`profile.md`).

## 7. Command line (`agents.md` §4)

Every command takes `--json` and then prints one JSON document (schema in
`spec/schemas/cli/<command>.json`, generated docs) instead of prose; exit codes: `0` ok, `1` checks failed,
`2` usage, `3` missing input. Main commands after the rework: `inventory`, `census`, `trace`,
`playthrough`, `evidence`, `commands`, `align`, `convert` (whole package), `frame-review`
(serves the framing review page on localhost), `picture-review` (the picture review page, alike), `oracle-trace`, `oracle-pixels`, `channels`,
`verify` (a card against a manifest). `retrace` re-runs a standard trace of the reference player with its own inputs
(input script, state, stub, choices, stop rule) and writes beside it the side files T-TRACE reads
(`background.jsonl`, the other threads' calls; `returns.jsonl`, the motion record threads' primitive returns from the
re-run's instruction trace), each under the digest of the commands of its run, which the check compares with the
trace's and, when they differ, fails naming this command (testing.md T-TRACE, ruling W3-R38).
