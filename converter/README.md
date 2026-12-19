<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# utsusemi — the converter

The converter of the Utsusemi project (Subarashiki Hibi on the PSP-3000): the Python package
`utsusemi` with its command line `utsusemi`. The whole repository is published under the MIT licence
(`../LICENSE`), every file of it included. No game data is part of it (the data rule below). Design: `../docs/design/subsystems/converter.md`, `architecture.md` section 4.

<!-- gen:module -->
The converter's packages (`spec/modules.toml` `[converter]`; one without a folder under `src/utsusemi/` arrives with its first module):

| Package | Responsibility | Depends on |
|---|---|---|
| `utsusemi.common` | external tool runner with pinned versions, hashing, deterministic JSON, errors | — |
| `utsusemi.gen` | generated from spec/*.toml | — |
| `utsusemi.bgi` | BGI front end: formats, census and analysis, reference-player driver, alignment, profile, lowering | common, gen, ir |
| `utsusemi.ir` | IR, timeline, framing, scale, layout, routing, cross-fade classes, preload plan, cost and VRAM checks, budgets | common, gen |
| `utsusemi.psp` | PSP back end: textures, VAG, MP3, H.264+PSMF, atlases, 0x351 pre-render, bytecode encoder, packs, manifest | common, gen, ir |
| `utsusemi.cli` | command line, --json everywhere | common, gen, bgi, ir, psp |
<!-- /gen:module -->

## The data rule

The owner's game copies live outside this repository, and so does everything derived from them
(pictures, sounds, scripts, decompiled text, inventories, alignments with text). Every command that
writes refuses an output directory inside the repository (`common.outside_repo`, exit 2). The tests use
synthetic data only (`tests/encoders.py` and `tests/synthetic.py` build every stream from values chosen
in the tests; every text in them is invented). Converter output goes to
`~/Projects/life/psp3000-data/out/` by convention.

The one exception is the game profile, `src/utsusemi/bgi/profiles/subahibi/`: what the BGI front end
knows about this game, meant to be publishable (identifiers, hashes, offsets, coordinates and our own
words, never game text or pictures; `../docs/design/profile.md`). `judgements/` holds the commands'
meanings (written by hand); `utsusemi align` writes the content-free alignment tables, the UI list, the
picture sources and the decode digests of the copies there, each validated first by `bgi.profile_schema`
against its own enumerated schema that has no field a text or a piece of the profile key could sit in,
and searched for the key's secrets before anything is written.
`tests/test_profile.py` (in `make check`) proves every file of the folder ASCII-only and valid, and that
no string of the judgements is a text the tables hash; `utsusemi align --check` (in `make data-check`)
also searches the game's texts (JP, EN, KoHD) for every string of the profile.

## Layout

- `src/utsusemi/common/` — the external tool runner (`run`: every program at its pinned version, the
  only `subprocess` user, P-SUB-1), `json_dump`, hashes, the repository-output guard, the error base.
- `src/utsusemi/gen/` — generated from `../spec/*.toml` (never edited by hand).
- `src/utsusemi/bgi/` — the BGI front end: formats (`arc`, `layers`, `picture`, `sound`, `bfmovie`,
  `movie`, `scenario`, the C extension `_native`), the Stage 1 analysis tools (`inventory` with its
  reading `inventory_md`, `census`, `openbgi`, `player`, `fold`, `evidence`, `commands`, `budget`), the
  alignment (`align`, `align_units`, `align_dp`, `ui`), the picture sources (`picture_sources`), the
  profile machinery (`profile`, with the key of the text hashes) and the game profile (`profiles/subahibi/`);
  pass 1, the lowering (`program`, `specialize`, `slots`, `motion`, `resolve`, `lower`), and the reference's
  traces as the timeline reads them (`tracecheck`); the copies' assets decoded for the back end (`sources`).
- `src/utsusemi/ir/` — the middle: the IR model, curve tables, the target-facts protocol, passes 2 and 3 (`text`,
  `layout`), pass 4 (`replay`, the whole-game replay; `timeline`, the clock), passes 5-9, the staged batch's check
  (`batch`) and the package plan handed to the back end (`plan`).
- `src/utsusemi/psp/` — the PSP back end's encoders: `pcm` (PCM at the package's rate), `vag` (its search in the C
  extension `_native`), `mp3`, `h264`,
  `psmf`, `movie` (H.264 in a PSMF), `resample` and `texture` (picture assets), `derived` (the pixels of
  converter-made pictures), `atlas` (glyph atlases), `bytecode` (unit blocks), `records`, `package` (the plan's assets
  through the incremental cache, each file keyed by the code its kind's encoding reaches, `common.codedigest`; its
  script and font), `pack` (streamed: one asset in memory at a time), `reread`, `manifest`, `target`.
- `src/utsusemi/cli/` — the command line (the only place argparse lives).
- Each package's `README.md` says how it works and why.

## Setup

    cd converter
    uv sync --locked          # Python (pinned: .python-version), numpy, the dev tools; builds the C extensions
    ../tools/build-openbgi.sh # OpenBGI command-line tools into ../.tools/openbgi (pinned commit), for `census`, `align`
    ../tools/build-openbgi-player.sh  # the reference player (same commit + its patches), for `play`, `trace`

ffmpeg, ffprobe, lame and x264 come from Homebrew at the versions `../tools/versions.toml` pins, and so does GNU make
(`gmake`, which builds the engine's host programs the tests run; ruling LR-79); `../tools/setup.sh` checks every one as
the converter's runner does.

## Commands

Every command takes `--json` and then prints exactly one JSON document (sorted keys, ASCII; schema
`../spec/schemas/cli/<command>.json`) instead of prose: `{"command", "ok", "exit", "result"}`, or, when
the command could not run, `{"command", "ok", "exit", "error": {"kind", "message"}}`. Exit codes: `0` ok,
`1` a check failed (or the run failed with the converter's own error, `error.kind` "failed", or crashed,
`error.kind` "crash", its traceback on standard error), `2` usage (`error.kind` "usage": argparse,
`--help` with `--json`, or an output folder inside the repository), `3` missing input
(`error.kind` "missing_input": a copy, a file, an external tool that is absent or cannot be read). A
document holds a result or an error, never both, and `ok` is true exactly when the command succeeded
(every schema requires it). `play` sends the player's own output to standard error then. The tables below, with each command's `result` fields, are generated by
`../tools/gendocs.py` from the parser and the schemas (`gendocs --check` in the gate fails when they
differ). What the commands are for follows them.

<!-- gen:cli -->

### `utsusemi list`

list the entries of an archive.

    uv run utsusemi list <archive> [--json]

| argument | meaning | default |
|---|---|---|
| `<archive>` | a .arc file |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The entries of one archive. Exit 1 when the archive is malformed (error.kind failed). The `result` (`spec/schemas/cli/list.json`):

| field | type | meaning |
|---|---|---|
| `archive` | string | the archive's file name |
| `kind` | `ARC20` / `PackFile` | the archive format |
| `entries[]` | array of objects | every entry in index order |
| `entries[].index` | count | position in the archive's index |
| `entries[].size` | count | stored bytes |
| `entries[].layer` | `DSC` / `BSE` / null | the outer layer of the stored bytes, if any |
| `entries[].name` | string | the entry's name as the archive stores it |

### `utsusemi extract`

extract entries (layers removed; --convert: PNG / Ogg+JSON).

    uv run utsusemi extract <archive> --out OUT [--entry ENTRY...] [--raw | --convert] [--json]

| argument | meaning | default |
|---|---|---|
| `<archive>` | a .arc file |  |
| `--out OUT` | output folder (outside the repository) |  |
| `--entry ENTRY` | only this entry (repeatable) |  |
| `--raw` | the stored bytes, layers kept |  |
| `--convert` | pictures to PNG, BW to Ogg + loop JSON, BF_Movie to PNG frames |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: Entries of one archive written to a folder outside the repository. Exit 1 when the archive is malformed. The `result` (`spec/schemas/cli/extract.json`):

| field | type | meaning |
|---|---|---|
| `entries_written` | count | entries written (a BF_Movie's frames count as one entry) |
| `out` | string | the output folder |

### `utsusemi inventory`

decode every entry of a game copy and write the inventory.

    uv run utsusemi inventory --game GAME [--jp JP] --out OUT [--no-deep-audio] [--no-movie-decode]
                              [--workers WORKERS] [--skip-audio REASON] [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--jp JP` | the JP copy, whose scenario files key the hashes of non-ASCII entry names (docs/design/profile.md section 3); default: --game, which is then the JP copy |  |
| `--out OUT` | output folder (outside the repository) |  |
| `--no-deep-audio` | skip the full Vorbis decode of every sound |  |
| `--no-movie-decode` | probe movies without decoding every frame |  |
| `--workers WORKERS` | decoding processes (default: the CPU count) |  |
| `--skip-audio REASON` | identify BW sounds without decoding them, listed as not consumed with REASON (a copy the port takes no sound from) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: Every entry of a copy decoded. Exit 1 when an entry failed. The `result` (`spec/schemas/cli/inventory.json`):

| field | type | meaning |
|---|---|---|
| `totals` | object | the totals |
| `totals.archives` | count | archives read |
| `totals.entries` | count | entries examined |
| `totals.decoded` | count | entries decoded |
| `totals.failures` | count | entries that did not decode |
| `totals.not_consumed` | count | entries identified but not decoded (--skip-audio) |
| `totals.shadowed_entries` | count | entries no load reaches first (an earlier copy of the name in every lookup group that searches their archive) |
| `totals.profile_key_check` | string | the check value of the profile key the entry-name hashes were made with (docs/design/profile.md section 3) |
| `skipped_files` | count | archive files that are not archives (zero-filled dummies) |
| `decode` | object | the copy's decode digest (utsusemi.bgi.decode_digest, INV-CONV-5): SHA-256 over the SHA-256 of every decoded CompressedBG picture and BF_Movie frame, in archive order |
| `decode.counts` | object | the digest's items of each kind |
| `decode.counts.cbg2` | count | CompressedBG version 2 pictures |
| `decode.counts.cbg1` | count | CompressedBG version 1 pictures |
| `decode.counts.bf_movie_frames` | count | BF_Movie frames |
| `decode.sha256` | string | the digest, lowercase hex |
| `failures[]` | array of objects | every entry that did not decode, with its reason |
| `failures[].archive` | string | archive file name |
| `failures[].name` | string | entry name |
| `failures[].error` | string | the decoder's reason |
| `out` | string | the output folder |

### `utsusemi census`

scenario command census (dispatch table, decompile, histogram).

    uv run utsusemi census --game GAME --out OUT [--openbgi OPENBGI] [--no-decompile] [--no-programs]
                           [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--out OUT` | output folder (outside the repository) |  |
| `--openbgi OPENBGI` | the OpenBGI binary (default: .tools/openbgi/bin/openbgi) |  |
| `--no-decompile` | skip decompiling the scenario files |  |
| `--no-programs` | skip round-tripping and decompiling the system programs |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The scenario command census of a copy. Exit 1 on a decompile failure, an argument-count disagreement or a failed program round trip. The `result` (`spec/schemas/cli/census.json`):

| field | type | meaning |
|---|---|---|
| `totals` | object | the totals |
| `totals.scenario_files` | count | scenario files |
| `totals.command_calls` | count | command calls |
| `totals.distinct_commands` | count | distinct commands used |
| `totals.msg_calls` | count | message calls |
| `totals.sim_text_mismatches` | count | commands whose simulated and decompiled argument counts disagree |
| `totals.decompile_failed` | count | scenario files OpenBGI did not decompile |
| `programs` | object or null | the system programs' round trip (null with --no-programs) |
| `programs.roundtrip` | integer or null | programs round-tripped |
| `programs.roundtrip_failed` | integer or null | round trips that failed |
| `programs.decompiled` | integer or null | programs decompiled |
| `out` | string | the output folder |

### `utsusemi play`

the reference player in a window (--overlay: nothing written into the copy).

    uv run utsusemi play --game GAME [--data DATA] [--json] [<extra>...]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--data DATA` | the engine's data folder (saves, settings); outside the repository | `~/Projects/life/psp3000-data/out/jp/player` |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |
| `<extra>...` | more engine options (after --) |  |

`--json`: The windowed reference player; with --json its own output goes to standard error. Exit 1 when the player exited non-zero. The `result` (`spec/schemas/cli/play.json`):

| field | type | meaning |
|---|---|---|
| `player_exit` | integer | the player's own exit status |

### `utsusemi trace`

drive the headless reference player through a scene and write its command trace.

    uv run utsusemi trace --game GAME --scene SCENE [--out OUT] [--until-end | --frames FRAMES]
                          [--from-start] [--max-ms MAX_MS] [--inventory INVENTORY] [--repeat REPEAT]
                          [--bg] [--skip] [--choose POLICY | --no-choose]
                          [--state-from DIR | --state-in FILE] [--state-at SCENE] [--title-button N]
                          [--fold-check] [--text-speed N] [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--scene SCENE` | the scenario file, e.g. as the census names it |  |
| `--out OUT` | output folder; the scene's run goes to <out>/<scene> | `~/Projects/life/psp3000-data/out/jp/trace` |
| `--until-end` | stop when the scene is left (the default) |  |
| `--frames FRAMES` | stop N presented frames after the scene's first command |  |
| `--from-start` | enter through the game's own Main instead of a stub |  |
| `--max-ms MAX_MS` | the run's budget on the host's clock (default: until the scene ends, within a bound derived from the scene's strings and the voice lengths of --inventory) |  |
| `--inventory INVENTORY` | the copy's entries.csv (utsusemi inventory): the voice lengths of the default budget | `~/Projects/life/psp3000-data/out/jp/inventory/entries.csv` |
| `--repeat REPEAT` | make the run N times; the traces must agree but for the clock | `1` |
| `--bg` | also write the other threads' primitives as lines (larger trace) |  |
| `--skip` | hold the skip key from START instead of auto mode (fast; waits skipped) |  |
| `--choose POLICY` | answer choices: first/last/new/rnew/N; list:V,...; FILE@0xOFF=V,... (rules split by ';'; default new) | `new` |
| `--no-choose` | leave choices unanswered (the run stalls at one) |  |
| `--state-from DIR` | enter the scene with the state it had in a playthrough (its states/) |  |
| `--state-in FILE` | start with the lasting state of a playthrough run (its state.txt), written when --state-at starts |  |
| `--state-at SCENE` | the scenario file at whose start --state-in is written, by its name or the hash of its name (default: the maker logo's file, before the title menu) | `fa7005f6fc495b78` |
| `--title-button N` | click title button N instead of START (5 gallery, 6 replay, 10 extra in this copy's title) |  |
| `--fold-check` | also trace unfolded and compare the engine's folding with utsusemi.bgi.fold's |  |
| `--text-speed N` | the player's text speed config word (0-55), written with the scene's state in auto mode; the game applies it at its next speed command that ends an override |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: One scene through the headless reference player. Exit 1 when it did not finish or a check differs. The `result` (`spec/schemas/cli/trace.json`):

| field | type | meaning |
|---|---|---|
| `scene` | string | the scenario file |
| `finished` | boolean | the scene was left before the budget ran out |
| `stop` | string or null | why the run stopped early, if it did |
| `commands_executed` | count | commands the trace holds |
| `sites_executed` | count | static command sites executed |
| `static_command_sites` | count | static command sites of the scene |
| `token_mismatches` | count | offsets traced with another token than the file has |
| `argc_mismatches` | count | commands whose traced argument count differs from the simulation |
| `choices` | count | choices answered |
| `repeats_equal` | boolean | every repeated run equals the first but for the clock |
| `fold_equal` | boolean or null | the engine's folding equals utsusemi.bgi.fold's (null without --fold-check) |
| `out` | string | the scene's output folder |

### `utsusemi playthrough`

play through the real Main in runs (skip mode, choices by policy, state carried).

    uv run utsusemi playthrough --game GAME [--out OUT] --run NAME POLICY... [--state-in FILE]
                                [--max-ms MAX_MS] [--bg] [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--out OUT` | output folder; each run goes to <out>/<NAME> | `~/Projects/life/psp3000-data/out/jp/playthrough` |
| `--run NAME POLICY` | a run: its folder name and choice policy (repeatable; in order) |  |
| `--state-in FILE` | the first run's lasting state: an earlier run's state.txt |  |
| `--max-ms MAX_MS` | each run's budget on the host's clock | `14400000` |
| `--bg` | also write the other threads' primitives as lines |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: Runs through the real Main in skip mode. Exit 1 when a run did not finish or had mismatches. The `result` (`spec/schemas/cli/playthrough.json`):

| field | type | meaning |
|---|---|---|
| `runs[]` | array of objects | the runs in order |
| `runs[].run` | string | the run's folder name |
| `runs[].finished` | boolean | the run reached its end |
| `runs[].commands` | count | commands traced |
| `runs[].files_entered` | count | scenario files entered |
| `runs[].sites_executed` | count | their command sites executed |
| `runs[].static_command_sites` | count | their static command sites |
| `runs[].problems` | count | token and argument-count mismatches |
| `runs[].choices` | count | choices answered |
| `runs[].stop` | string or null | why the run stopped early, if it did |
| `out` | string | the output folder |

### `utsusemi retrace`

re-run a standard trace with its inputs and write the side files T-TRACE reads beside it (background.jsonl, returns.jsonl).

    uv run utsusemi retrace --game GAME --trace TRACE [--work WORK] [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder (the JP copy the trace ran) |  |
| `--trace TRACE` | the standard trace's folder (trace.jsonl, summary.json, input.txt) |  |
| `--work WORK` | the re-run's folder, made afresh (default: <out/jp>/retrace/<the trace's folder>) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: A standard trace re-run by the headless reference player with its own inputs (input script, state, stub, choices, stop rule) and the side files T-TRACE reads written beside it: background.jsonl (the other threads' calls) and, where the trace has sprite commands that took time, returns.jsonl (the motion record threads' primitive returns from the re-run's instruction trace). Exit 1 when the re-run's commands differ from the trace's (nothing written), 3 when the copy, the trace's files or the player are missing. The `result` (`spec/schemas/cli/retrace.json`):

| field | type | meaning |
|---|---|---|
| `commands` | count | the trace's commands, which the re-run ran alike |
| `background_lines` | count | the other threads' lines written to background.jsonl |
| `returns` | object or null | returns.jsonl, null when no sprite command of the trace took time (none written) |
| `returns.window_ms` | array of integer | the span (first start, last end) of the trace's sprite commands that took time: the instruction trace's window |
| `returns.commands` | count | the trace's first commands the file's digest covers (those that start in the window or before) |
| `returns.returns` | count | the motion record threads' returns written |
| `trace` | string | the trace's folder, where the files were written: its kind folder and the FNV-1a 64 of its name (a folder is named after its scene) |
| `work` | string | the re-run's folder: its parent folder and the FNV-1a 64 of its name |

### `utsusemi evidence`

what the traced commands made the engine do, and their handlers (for meanings).

    uv run utsusemi evidence [--trace TRACE...] [--traces DIR...] --census CENSUS --out OUT
                             [--root ROOT] [--top TOP] [--json]

| argument | meaning | default |
|---|---|---|
| `--trace TRACE` | a trace.jsonl (repeatable) |  |
| `--traces DIR` | every trace.jsonl under DIR (repeatable) |  |
| `--census CENSUS` | census.json of the same copy (its programs/ beside it) |  |
| `--out OUT` | output folder (outside the repository) |  |
| `--root ROOT` | traces are cited relative to this folder | `~/Projects/life/psp3000-data/out/jp` |
| `--top TOP` | only the N most called commands (default: all) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: What the traced commands made the engine do. The `result` (`spec/schemas/cli/evidence.json`):

| field | type | meaning |
|---|---|---|
| `commands` | count | commands of the census |
| `executed` | count | commands executed in the traces |
| `traces` | count | traces read |
| `out` | string | the output folder |

### `utsusemi coverage`

the traces' executions against every command site of the game.

    uv run utsusemi coverage --game GAME --census CENSUS [--trace TRACE...] [--traces DIR...]
                             [--notes NOTES] [--root ROOT] --out OUT [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the copy's folder |  |
| `--census CENSUS` | census.json of the same copy |  |
| `--trace TRACE` | a trace.jsonl (repeatable) |  |
| `--traces DIR` | every trace.jsonl under DIR (repeatable) |  |
| `--notes NOTES` | a JSON with notes: why files are not entered ({"files": {name: why}}) and why commands are not observed ({"unobserved": {token: why}}); judgements.json has both |  |
| `--root ROOT` | traces are cited relative to this folder | `~/Projects/life/psp3000-data/out/jp` |
| `--out OUT` | output folder: coverage.json, coverage.md |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The traces' executions against every command site. Exit 1 when a command has an error. The `result` (`spec/schemas/cli/coverage.json`):

| field | type | meaning |
|---|---|---|
| `totals` | object | the totals |
| `totals.game_commands` | count | game commands of the census |
| `totals.game_commands_observed` | count | of them observed in the traces |
| `totals.sites` | count | command sites |
| `totals.sites_executed` | count | of them executed |
| `totals.scenario_files` | count | scenario files |
| `totals.scenario_files_entered` | count | of them entered |
| `traces` | count | traces read |
| `errors[]` | array of objects | commands with an error in the table |
| `errors[].token` | string | the command's token |
| `errors[].name` | string | its handler name |
| `errors[].error` | string | the problem |
| `out` | string | the output folder |

### `utsusemi commands`

the command table: census + coverage + evidence + the profile's judgements -> JSON and Markdown.

    uv run utsusemi commands --census-dir CENSUS_DIR [--render-only | --check] [--json]

| argument | meaning | default |
|---|---|---|
| `--census-dir CENSUS_DIR` | the census folder: census.json, coverage.json, evidence.json; judgements.json is written there from utsusemi/bgi/profiles/subahibi/judgements/ |  |
| `--render-only` | only render the Markdown files from their JSON |  |
| `--check` | check judgements.json and the Markdown files are current and every command judged |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The command table from the census, coverage, evidence and the profile's judgements. Exit 1 when a command is not judged or (--check) a rendering is not current. The `result` (`spec/schemas/cli/commands.json`):

| field | type | meaning |
|---|---|---|
| `check` | boolean | true with --check |
| `census_dir` | string | the census folder |
| `problems` | array of string | with --check: what is not current or not judged |
| `commands` | count | without --check: commands of the table |
| `judged` | count | of them judged by the profile |
| `observed` | count | of them observed in traces |

### `utsusemi align`

EN <-> JP alignment of every text unit and the UI-visible strings: content-free tables into the game profile, texts outside the repository.

    uv run utsusemi align --jp JP --en EN [--kohd KOHD] --jp-inventory JP_INVENTORY
                          --en-inventory EN_INVENTORY --out OUT [--profile PROFILE] [--openbgi OPENBGI]
                          [--profile-dispatch] [--placements PLACEMENTS] [--shown SHOWN]
                          [--check | --accept-decode-change] [--json]

| argument | meaning | default |
|---|---|---|
| `--jp JP` | the JP copy's folder |  |
| `--en EN` | the EN copy's folder |  |
| `--kohd KOHD` | the fan translation's patch folder (its `fd29ee12a979cb69` and readme) |  |
| `--jp-inventory JP_INVENTORY` | inventory.json of the JP copy (`utsusemi inventory`), whose decode digest goes to decode.json |  |
| `--en-inventory EN_INVENTORY` | inventory.json of the EN copy (`utsusemi inventory`), whose decode digest goes to decode.json |  |
| `--out OUT` | output folder for the texts: pairs.jsonl, alignment.md, ui.md (outside the repository) |  |
| `--profile PROFILE` | the game profile folder the tables go to (default: utsusemi/bgi/profiles/subahibi/) |  |
| `--openbgi OPENBGI` | the OpenBGI binary (default: .tools/openbgi/bin/openbgi) |  |
| `--profile-dispatch` | with --check: the copies' dispatch facts from the profile (dispatch.json), not scanned by the reference (a player's conversion, `utsusemi make-psp`) |  |
| `--placements PLACEMENTS` | placements.json of `utsusemi lower --traces` (outside the repository): the pictures whose EN picture of other dimensions does not fit a placement the timeline shows, listed for review (the JP picture); without it the ones pictures.json already lists stay listed |  |
| `--shown SHOWN` | shown.json of `utsusemi lower` (outside the repository): the pictures the IR shows, whose framing hints (face boxes, text regions) go to hints.json; without it hints.json stays as recorded |  |
| `--check` | write nothing into the profile; fail when its tables differ (a decode digest named with both values) |  |
| `--accept-decode-change` | the decoder's output changed on purpose: record it, the change shows in the diff of decode.json (without it, a decode digest that differs from the recorded one is refused) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: EN <-> JP alignment: content-free tables into the game profile, texts outside the repository. Exit 1 on a problem or a profile string found in a game text. The `result` (`spec/schemas/cli/align.json`):

| field | type | meaning |
|---|---|---|
| `files_aligned` | count | scenario files in both copies |
| `messages` | object | the message units of the files in both copies |
| `messages.jp_units` | count | JP message units of the aligned files |
| `messages.1:1` | count | paired one to one |
| `messages.jp_units_n:m` | count | in n:m groups |
| `messages.jp_only` | count | without English |
| `messages.en_only` | count | English units without JP |
| `accuracy_check` | object | voiced lines hidden from the aligner and re-paired |
| `accuracy_check.paired_as_by_voice` | count | hidden voiced lines paired as their voices pair them |
| `accuracy_check.hidden` | count | voiced lines hidden from the aligner |
| `problems` | array of string | tables that are not content-free, (--check) the wrong copy or a drifted table, a key secret or a quoted game text found in the profile |
| `profile_strings_in_game_text` | count | profile strings found in a game text (the strings stay in the run's text outputs) |
| `check` | boolean | true with --check (nothing written into the profile) |
| `profile` | string | the profile folder |
| `out` | string | the folder of the text outputs |
| `copy_check` | `same_copy` / `wrong_copy` / null | with --check: same_copy (the profile's key check value is this JP copy's; a table that differs drifted) or wrong_copy (another copy's profile: nothing compared); null when the tables are written |
| `profile_key_check` | string | this JP copy's profile key check value (docs/design/profile.md section 3) |
| `pictures` | object | the pictures both copies hold under one name with other decoded pixels, by class (pictures.json, ADR-0088) |
| `pictures.identical` | count | differing only by re-encoding: the JP picture |
| `pictures.text` | count | differing by text: the EN picture (in an event or special CG listed for review) |
| `pictures.mosaic` | count | a JP mosaic the EN picture lacks, the EN side without a mosaic signal: the EN picture |
| `pictures.other` | count | another difference: listed for review |
| `pictures.unclassified` | count | measures undecided or unstable, sizes that cannot be compared, a mosaic on both sides: listed for review |
| `pictures_for_review` | object | the pictures listed for review (the JP picture until the owner decides), by reason (pictures.json, ADR-0088) |
| `pictures_for_review.cg_text` | count | a text-class difference in an event or special CG (line art is not told from text) |
| `pictures_for_review.mosaic_en_signal` | count | a JP mosaic where the EN picture shows a mosaic signal too |
| `pictures_for_review.en_mosaic` | count | the EN picture shows a mosaic (a strong or a weak signal) |
| `pictures_for_review.unstable` | count | the class changes when a threshold moves within its range |
| `pictures_for_review.size_cg` | count | an event or special CG whose sizes differ |
| `pictures_for_review.size_disagrees` | count | sizes differ and the two alignments of the overlap give different classes |
| `pictures_for_review.undecided` | count | the measures fall between the thresholds |
| `pictures_for_review.other` | count | a difference that is neither text nor mosaic |
| `pictures_for_review.placement` | count | the EN picture, of other dimensions, does not fit a placement the timeline shows (utsusemi lower's placement check, recorded with --placements) |
| `pictures_for_review.placement_recheck` | count | the EN picture, of other dimensions, is laid out by the port's own interface: that layout settles it (pictures_decided.interface); an automatic re-check, not one for the owner's eye |
| `pictures_decided` | object | the pictures whose copy somebody decided over the class, by decider and copy (pictures.json, ADR-0088) |
| `pictures_decided.owner` | object | by the owner on the picture-review page (kept by every align) |
| `pictures_decided.owner.jp` | count | the JP picture |
| `pictures_decided.owner.en` | count | the EN picture |
| `pictures_decided.interface` | object | by the layout of the port's interface, the pictures of other dimensions the system programs load (placement_recheck) |
| `pictures_decided.interface.jp` | count | the JP picture: the one the interface lays out, or one it draws nowhere |
| `pictures_decided.interface.en` | count | the EN picture: the one the interface lays out |
| `decode_digests` | object | the decode digest of each copy (utsusemi.bgi.decode_digest, INV-CONV-5) taken from its inventory: written to decode.json, or with --check compared with it |
| `decode_digests.jp` | object | the JP copy's, from its inventory |
| `decode_digests.jp.counts` | object | the digest's items of each kind |
| `decode_digests.jp.counts.cbg2` | count | CompressedBG version 2 pictures |
| `decode_digests.jp.counts.cbg1` | count | CompressedBG version 1 pictures |
| `decode_digests.jp.counts.bf_movie_frames` | count | BF_Movie frames |
| `decode_digests.jp.sha256` | string | the digest, lowercase hex |
| `decode_digests.en` | object | the EN copy's, from its inventory |
| `decode_digests.en.counts` | object | the digest's items of each kind |
| `decode_digests.en.counts.cbg2` | count | CompressedBG version 2 pictures |
| `decode_digests.en.counts.cbg1` | count | CompressedBG version 1 pictures |
| `decode_digests.en.counts.bf_movie_frames` | count | BF_Movie frames |
| `decode_digests.en.sha256` | string | the digest, lowercase hex |
| `hints` | object or null | with --shown: per picture category, the shown pictures' framing hints in hints.json (utsusemi.bgi.hints, decisions D2 and D3 of wave 4); null without --shown (hints.json kept as recorded) |

### `utsusemi channels`

whether each sound of the copy has equal channels (pass 7 stores it mono where they are, audio.md section 3) and the sample frames its decode gives (a clip's buffer holds them, ruling LR-85): the input of `lower --channels` and `convert --channels`.

    uv run utsusemi channels --inventory INVENTORY --game GAME --out OUT [--json]

| argument | meaning | default |
|---|---|---|
| `--inventory INVENTORY` | inventory.json of the JP copy |  |
| `--game GAME` | the JP copy's folder (its sounds decoded) |  |
| `--out OUT` | output folder (outside the repository): channels.json, reused for the archives whose SHA-256 is unchanged |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The channel measurements of the copy's sounds: whether each has equal channels (pass 7's input). The `result` (`spec/schemas/cli/channels.json`):

| field | type | meaning |
|---|---|---|
| `sounds` | count | sounds measured |
| `equal` | count | of them, those with equal channels |
| `out` | string | the measurement file |

### `utsusemi lower`

pass 1: lower the copy's scenario files into IR units (outside the repository).

    uv run utsusemi lower --game GAME --census-dir CENSUS_DIR --inventory INVENTORY --out OUT
                          [--align ALIGN] [--fonts FONTS] [--traces TRACES] [--channels CHANNELS]
                          [--measured MEASURED] [--en-game EN_GAME] [--en-inventory EN_INVENTORY]
                          [--json]

| argument | meaning | default |
|---|---|---|
| `--game GAME` | the JP copy's folder |  |
| `--census-dir CENSUS_DIR` | the copy's census folder (census.json: the dispatch table) |  |
| `--inventory INVENTORY` | the copy's inventory entries.csv (the source asset keys) |  |
| `--out OUT` | output folder (outside the repository) |  |
| `--align ALIGN` | the alignment folder (pairs.jsonl, cross-file.jsonl, summary.json): run passes 2 and 3 too |  |
| `--fonts FONTS` | the pinned fonts' folder (tools/setup.sh --install) | `.tools/fonts` |
| `--traces TRACES` | the copy's trace folder (the reference's auto and skip traces): run passes 4-8 too (the timeline, the framing, the stored scale, the routing, the masks and cross-fades) |  |
| `--channels CHANNELS` | with --traces: the channel measurements of the copy's sounds (`utsusemi channels`' channels.json; pass 7 stores a sound mono where its channels are equal) |  |
| `--measured MEASURED` | a hardware run's GE times by site (`ir.pricing.Measured`, ruling LR-193; JSON outside the repository): a site measured within the budget takes no remedy |  |
| `--en-game EN_GAME` | the EN copy's folder (with --traces: pass 8 compares the pictures the port shows, some of them the EN copy's) |  |
| `--en-inventory EN_INVENTORY` | the EN copy's inventory entries.csv (with --traces: the placement check of the pictures whose chosen source has other dimensions; its misfits to placements.json) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: Pass 1: the copy's scenario files lowered into IR units (settled by the timeline's whole-game replay); with --align, passes 2 and 3 (texts, pages), with --traces passes 4-10 (the timeline, framing, stored scale, routing, masks, cross-fades, diffusion, the working set and preload plan, the cost) too (outside the repository). The `result` (`spec/schemas/cli/lower.json`):

| field | type | meaning |
|---|---|---|
| `units` | count | IR units written (one per lowered scenario file) |
| `ops_total` | count | ops over every unit |
| `use_min_below` | array of string | ops the lowering produces that the game uses less often than their use_min |
| `tracks` | count | sampled track assets |
| `longest_track` | count | keyframes of the longest track |
| `pending` | object of count | sites per pending operand fact (lower.PENDING) |
| `awaiting_timeline` | object of count | sites per reason left after the timeline's whole-game replay settled the lowering (lower.AWAITING; any fails the conversion) |
| `out` | string | the output folder |
| `text` | object | with --align, pass 2: text units per kind and origin, messages per file class, the cross-check with the alignment summary (pass and alignment counts per item), the units pending a decoding fact |
| `layout` | object | with --align, pass 3: messages per window style, messages over more than one page and the pages they continue, messages continuing an open row, positioned messages (wrapped, refused, a translation in the flow), the text-flood's instances, pages per style, PAGE ops, the largest unit's glyph count, the sites pending a fact (a style by path) and their total |
| `timeline` | object | with --align and --traces, pass 4: the whole-game replay (roots, system-save states, unit walks, units entered, unreached source and converter-made ops, the sites settled and any still waiting, units and messages met in two window styles), the placement check (the pictures whose chosen source has other dimensions than the JP picture: their count by category, those some op names, the placements the planning runs show, the misfits by reason and by their JP key's hash, those pictures.json records; --en-inventory), the clock (planning pacing, the delay per byte the auto traces show and the messages it rests on, units run, steps, the longest unit, the most assets in use at once per class, waits only a click ends, sounds without a length) and the skip traces' pacing (skip_frames_per_page) with the timeline's skip-mode run against those traces (messages per frame on both clocks, the intervals compared in frames, their differences by class, the intervals not compared by reason, the commands run in normal play, the findings by T-TRACE's criterion, which fail the run); with pass 5 run on the replay's paths before the clock, `framing`: the shots (with a batch, the session starts: with a camera, and showing pictures, with faces, fitting, in the band above the bottom window, by the reason the owner looks at them, the text-bearing ones and those whose text cannot fit one window, those named by an ordinal after a source command, the pans emitted, whether framing.json exists, reviewed and unreviewed) and the review's groups by category with the shots in them; pass 8's masks before pass 6, `masks`: the masked sprite set-ups the replay meets, still (baked) and moving (composed: OBJ_MASK, by what moves them), the baked assets, the OBJ_MASK ops, the set-ups whose picture has no alpha and those met during a moving transition or a scene transform, which fail the run; pass 6, `scale`: the pictures and the rule and object masks drawn, how they are stored (below, at, above canvas scale, at native), the variant chains, the crop chains (pictures, cropped levels), the largest scale drawn (overall, over native, by kind of draw) and the smallest, the pictures and sites drawn beyond native, the partner groups applied and the pictures their lattice moves up, the draws INV-GPU-6 checked and its violations, which fail the run; pass 7, `route`: the sounds played by path and by use, mono and stereo, the SAS loops and their largest pitch error, and per run of the mixer (normal play, skip mode) its sessions, peaks (streams decoding with fade tails, streams playing, SAS voices, clip allocator and loop pool bytes), the degrade rule's stops (of fade tails, their sites), the SAS clips' fade-ins on the ADSR attack, steep rises from silence of a playing clip, instant volume changes and steep ramps (each with its sites) and its failures, which fail the run; pass 8, `xfade`: the cross-fading pairs foreseen by class (G, C, X), the sites and those whose old picture differs by path, the pairs of a picture with itself, the units with a pair table and its entries, the partner groups (count, the largest, their pictures), the class-C boxes that are the whole frame and the largest in blocks; a pair met at two alignments, an origin off the source grid, a picture without pixels, pictures not stored on one scale lattice, a pair whose pictures select variants of different scales where both are drawn, a box the pair table cannot hold and an entry its pixels contradict fail the run; pass 9, `preload`: the RAM budget's pool in blocks, the working set on every path (the largest in blocks, its assets and site, the pool's margin, the sites above the pool, the pictures sized at canvas scale for want of a draw), the cropped pictures, the feedback round to pass 6 (rounds, pictures given a crop chain, those left without one where INV-MEM-3 still fails, which fail the run), the preload plan on every unit's minimum-reading clock (picture and clip uses, `PRELOAD`s inserted, releases, kept assets, start loads with a session's largest in blocks and bytes, clip loads left out for want of room, short uses, reads, loads a session never used, pins released unused, the most blocks pinned and preloading, INV-MEM-3 and INV-IO-1 violations with the uses that found no load, which fail the run with the sites above the pool, the clip loads without room and the short uses) and the zoom-through revisit (the pictures stored at native only for a turn, their card blocks with and without it, the largest working set without it), and `coverage`, what the plan's sessions (choosers that together take every option of every choice) leave uncovered: the choice options none takes, the replay's uses at items no session runs and at items a session runs whose asset none uses there, and the remainder's sessions (the units holding such uses, the sessions run from the replay's entry states and those kept, their seconds); pass 10, `cost`: the GE budget, the distinct frames priced and their sites, the most expensive frame and the 20 most expensive, Check 3 item 3's five with their sites, the sites with a frame over a budget and no remedy left and those whose lights or rain exceed the runtime's caps (which fail the run), the frames priced after opaque-cell culling, the pairs the remedies moved to class X by reason, the BLUR ops given a factor, the lights' and the rain's sites with their largest bounds and their CPU peak, the pictures the pass could not size; then `batch`, the staged batch on every path of the whole-game replay over the units as the runtime runs them (the most ops one holds, the runtime's limit, the ops that would join a full batch, which fail the run); and `plan`, the package plan's counts handed to the back end (cli.plan.facts: per class its assets per kind, the units, curve tables, characters, the pictures stored at canvas scale for want of a stored scale, the movies whose fit or crop is provisional, whether the unit-block preload plan is given), an asset a unit names that the plan holds no recipe for failing the run |

### `utsusemi convert`

build a package with the back end into a folder outside the repository.

    uv run utsusemi convert [--synthetic] [--shifted] [--game GAME] [--en-game EN_GAME]
                            [--census-dir CENSUS_DIR] [--inventory INVENTORY]
                            [--en-inventory EN_INVENTORY] [--align ALIGN] [--traces TRACES]
                            [--channels CHANNELS] [--measured MEASURED] --out OUT [--cache CACHE]
                            [--workers WORKERS] [--check3-voices CHECK3_VOICES] [--fonts FONTS]
                            [--no-kohd] [--middle MIDDLE] [--json]

| argument | meaning | default |
|---|---|---|
| `--synthetic` | the gate's synthetic package (T-SYNTH-PKG) |  |
| `--shifted` | with --synthetic: its second picture set (cli.synthpkg SHIFTED_AFTER) |  |
| `--game GAME` | the JP copy's folder (the Steam mode: the EN copy's, given alone) |  |
| `--en-game EN_GAME` | the EN copy's folder (the HD mode) |  |
| `--census-dir CENSUS_DIR` | the JP copy's census folder (census.json; the Steam mode: the EN copy's) |  |
| `--inventory INVENTORY` | the JP copy's inventory entries.csv (inventory.json beside it; the Steam mode: the EN copy's) |  |
| `--en-inventory EN_INVENTORY` | the EN copy's inventory entries.csv (inventory.json beside it) |  |
| `--align ALIGN` | the alignment folder (pairs.jsonl, cross-file.jsonl, summary.json) |  |
| `--traces TRACES` | the JP copy's trace folder: the reference's skip traces' pacing, checked against the profile's (bgi.profiles.subahibi.pacing; without it the profile's value is taken as it is) |  |
| `--channels CHANNELS` | the copy's sounds' channel measurements (`utsusemi channels`' channels.json) |  |
| `--measured MEASURED` | a hardware run's GE times by site (`ir.pricing.Measured`, ruling LR-193; JSON outside the repository): a site measured within the budget takes no remedy |  |
| `--out OUT` | output folder (outside the repository): the packs, manifest.json, budget.json, ir/ |  |
| `--cache CACHE` | the incremental cache's folder (outside the repository; default: <out>/cache) |  |
| `--workers WORKERS` | encoding processes (default: half the CPU count) |  |
| `--check3-voices CHECK3_VOICES` | the Check 3 program's folder on the card (outside the repository): write item 7 (a)'s voice lines as MP3 from their source into its voices/ (psp.voicelines) |  |
| `--fonts FONTS` | the pinned fonts' folder (tools/setup.sh --install) | `.tools/fonts` |
| `--no-kohd` | without the KoHD patch: its chapter has no entry (no title button; its units, unreachable, keep every other check; the text pass does not compare its counts) |  |
| `--middle MIDDLE` | keep the middle (game, layouts, resolver, plan) pickled in this file outside the repository, for the tools' timeline (tools/slicekit/expect.py), which then does not run it again |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: A package built by the back end (bytecode, packs, manifest) into a folder outside the repository and re-read before it is reported: with --synthetic the gate's synthetic package (T-SYNTH-PKG), else the copies' (passes 1-10 into <out>/ir, the package plan, every asset encoded through the incremental cache, the packs and the manifest into <out>). Exit 1 when a pass's check failed (the package is still written and re-read: its failures are counted, `middle_failures`), 3 when an input is missing. The `result` (`spec/schemas/cli/convert.json`):

| field | type | meaning |
|---|---|---|
| `out` | string | the package's folder: the pack files and manifest.json |
| `package_id` | string | the package id every pack's header holds, 32 lowercase hex digits: the manifest's hash |
| `packs` | count | pack files written |
| `calls` | object | the script's calls over every path a session can take (ir.calls, ADR-0018; the whole-game replay's with the copies, every unit's calls with --synthetic): the deepest call stack, the most deferrals pending at once, the most unit-block bytes resident at once and the script arena's floor they give (the script header's arena_floor) |
| `calls.deepest` | count | return points on the call stack at once, at most limits.call_depth |
| `calls.deferred` | count | deferrals of tail and terminal calls pending at once, at most limits.deferred |
| `calls.resident_bytes` | count | unit-block bytes (whole sectors) resident at once |
| `calls.arena_floor` | count | resident_bytes plus the largest block (the prefetch slot) |
| `check3_voices` | count | with --check3-voices: Check 3 item 7 (a)'s voice lines written as MP3 onto the card (psp.voicelines) |
| `classes` | object | per asset class, as the re-read found it |
| `classes.script` | object |  |
| `classes.script.assets` | count | assets of the class |
| `classes.script.bytes` | count | their bytes (without the sector padding) |
| `classes.text` | object |  |
| `classes.text.assets` | count | assets of the class |
| `classes.text.bytes` | count | their bytes (without the sector padding) |
| `classes.font` | object |  |
| `classes.font.assets` | count | assets of the class |
| `classes.font.bytes` | count | their bytes (without the sector padding) |
| `classes.ui` | object |  |
| `classes.ui.assets` | count | assets of the class |
| `classes.ui.bytes` | count | their bytes (without the sector padding) |
| `classes.bg` | object |  |
| `classes.bg.assets` | count | assets of the class |
| `classes.bg.bytes` | count | their bytes (without the sector padding) |
| `classes.cg` | object |  |
| `classes.cg.assets` | count | assets of the class |
| `classes.cg.bytes` | count | their bytes (without the sector padding) |
| `classes.obj` | object |  |
| `classes.obj.assets` | count | assets of the class |
| `classes.obj.bytes` | count | their bytes (without the sector padding) |
| `classes.fx` | object |  |
| `classes.fx.assets` | count | assets of the class |
| `classes.fx.bytes` | count | their bytes (without the sector padding) |
| `classes.voice` | object |  |
| `classes.voice.assets` | count | assets of the class |
| `classes.voice.bytes` | count | their bytes (without the sector padding) |
| `classes.se` | object |  |
| `classes.se.assets` | count | assets of the class |
| `classes.se.bytes` | count | their bytes (without the sector padding) |
| `classes.music` | object |  |
| `classes.music.assets` | count | assets of the class |
| `classes.music.bytes` | count | their bytes (without the sector padding) |
| `classes.movie` | object |  |
| `classes.movie.assets` | count | assets of the class |
| `classes.movie.bytes` | count | their bytes (without the sector padding) |
| `seconds` | object | with the copies: the run's stages in whole seconds (the middle's passes, the encoding, the pack's layout, the writing and re-read) |
| `seconds.middle` | count | passes 1-10 and the plan |
| `seconds.encode` | count | the assets encoded into the cache |
| `seconds.pack` | count | the packs laid out |
| `seconds.write` | count | the packs and the manifest written, read back and re-read |
| `plan` | object | with the copies: the package plan's counts (cli.plan.facts: per class its assets per kind, the units, curve tables, characters, the pictures stored at canvas scale for want of a stored scale, the movies whose fit or crop is provisional, whether the unit-block preload plan is given, the saves: resumable and CALL sites and the keys the units add for them, the speed table's fades: the longest, the shortest interval of a fading speed, the most glyphs fading at once) |
| `middle_failures` | count | with the copies: the failures of the middle's checks (printed one per line without --json) |
| `findings` | array of string | with the copies: those failures, one line each as prose prints them (sites and assets as hashes) |
| `unit_blocks` | object | with the copies: the unit blocks' PRELOADs priced at the final sizes (ir.blocks.Blocks.check): the CALL sites and uses pass 9's sessions run, the PRELOADs placed, the short uses and their sites (no lead-in point admits the callee's block), the residency stalls and their sites the replayed loader finds at a CALL, the blocks' reads late for their deadlines and the other reads they make late (INV-IO-1) |

### `utsusemi make-psp`

a player's conversion: his copies to the memory card's folder.

    uv run utsusemi make-psp --version VERSION [--jp JP] --en EN [--kohd KOHD] --out OUT --eboot EBOOT
                             [--measured MEASURED] [--fonts FONTS] [--cache CACHE] [--workers WORKERS]
                             [--progress] [--fetch-encoders] [--any-homebrew-version] [--json]

| argument | meaning | default |
|---|---|---|
| `--version VERSION` | hd+steam (the JP HD copy and the EN Steam copy) or steam |  |
| `--jp JP` | the JP HD copy's folder (hd+steam only) |  |
| `--en EN` | the EN Steam copy's folder |  |
| `--kohd KOHD` | the KoHD patch folder (optional, hd+steam only) |  |
| `--out OUT` | a new folder (outside the repository): OUT/PSP/GAME/utsusemi and OUT/work |  |
| `--eboot EBOOT` | the runtime's product build (EBOOT.PBP; make -C engine) |  |
| `--measured MEASURED` | the PSP's measured times (default: the game profile's measured.json) |  |
| `--fonts FONTS` | the pinned fonts' folder | `.tools/fonts` |
| `--cache CACHE` | the encoding cache's folder (default: OUT/work/package/cache) |  |
| `--workers WORKERS` | encoding processes (default: half the CPU count) |  |
| `--progress` | each step's start and end as a JSON line on stderr |  |
| `--fetch-encoders` | fetch ffmpeg, lame and x264 from their publishers' pinned builds into the user's data folder (Windows; each kept only at its SHA-256, its licence notice shown and kept) |  |
| `--any-homebrew-version` | take Homebrew's ffmpeg, lame and x264 at any version (the manifest records it), not only the pins |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: A player's conversion: his copies checked against the game profile and converted, the memory card's folder written. The `result` (`spec/schemas/cli/make-psp.json`):

| field | type | meaning |
|---|---|---|
| `version` | `hd+steam` / `steam` | the version made |
| `kohd` | boolean | whether the KoHD patch was given |
| `out` | string | the output folder |
| `failed_step` | string or null | the step that failed (null: none) |
| `card` | string or null | the card's folder (PSP/GAME/utsusemi), null when no card was made |
| `card_files` | count | files in the card's folder |
| `card_bytes` | count | their bytes |
| `problems` | array of string | the failing step's lines (a refusal names its check); empty when made |

### `utsusemi frame-review`

serve the framing review page on 127.0.0.1 (the owner's cameras and movie aspects into the profile's framing.json).

    uv run utsusemi frame-review --ir IR --jp JP --en EN --jp-inventory JP_INVENTORY
                                 --en-inventory EN_INVENTORY [--port PORT] [--profile PROFILE] [--json]

| argument | meaning | default |
|---|---|---|
| `--ir IR` | the IR folder of `utsusemi lower --traces` (shots.json) |  |
| `--jp JP` | the JP copy's folder |  |
| `--en EN` | the EN copy's folder |  |
| `--jp-inventory JP_INVENTORY` | the JP copy's inventory entries.csv |  |
| `--en-inventory EN_INVENTORY` | the EN copy's inventory entries.csv |  |
| `--port PORT` | the port on 127.0.0.1 (0: a free one) |  |
| `--profile PROFILE` | the game profile folder (default: utsusemi/bgi/profiles/subahibi/) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The framing review page served on 127.0.0.1 until stopped (Ctrl-C); the owner's cameras and movie aspects written into the profile's framing.json. The document comes when the server stops. The `result` (`spec/schemas/cli/frame-review.json`):

| field | type | meaning |
|---|---|---|
| `url` | string | where the page was served (127.0.0.1 only) |
| `shots` | count | shots the build places a camera for (a transition batch's, or a session start's) |
| `groups` | count | their review groups: shots that show the same composition share one decision |
| `needs_decision` | count | the groups listed first: faces that do not fit, text, no face found |
| `approved` | count | shots with the owner's camera in framing.json when the server stopped |
| `groups_approved` | count | groups all of whose shots have the owner's camera then |
| `written` | count | decisions written while it served |
| `movies` | count | the JP copy's movies the page lists (ADR-0035, ruling LR-144) |
| `movies_decided` | count | movies with the owner's aspect in framing.json when the server stopped (the others: the middle band's crop) |
| `profile` | string | the profile folder framing.json is in |

### `utsusemi menu-review`

serve the menus' button placement page on 127.0.0.1 (the owner's offsets into the profile's menu_offsets.json).

    uv run utsusemi menu-review --package PACKAGE [--port PORT] [--profile PROFILE] [--json]

| argument | meaning | default |
|---|---|---|
| `--package PACKAGE` | a package's pack folder (`convert --out`: its ui packs, ir/) |  |
| `--port PORT` | the port on 127.0.0.1 (0: a free one) |  |
| `--profile PROFILE` | the game profile folder (default: utsusemi/bgi/profiles/subahibi/) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The menus' button placement page served on 127.0.0.1 until stopped (Ctrl-C); the owner's offsets of the menus' buttons written into the profile's menu_offsets.json. The document comes when the server stops. The `result` (`spec/schemas/cli/menu-review.json`):

| field | type | meaning |
|---|---|---|
| `url` | string | where the page was served (127.0.0.1 only) |
| `source` | `jp` / `en` | the package's menus: the full set's (the JP copy's) or the EN-only mode's |
| `screens` | count | menu screens the page showed |
| `buttons` | count | their buttons (a gallery page's entries by slot among them) |
| `saves` | count | offsets saved into the profile's table |
| `screens_moved` | count | screens of this source the table moves when the server stops |
| `profile` | string | the game profile folder whose menu_offsets.json the page writes |

### `utsusemi picture-review`

serve the picture review page on 127.0.0.1 (the owner's choice between the copies' pictures into the profile's pictures.json).

    uv run utsusemi picture-review --ir IR --jp JP --en EN --jp-inventory JP_INVENTORY
                                   --en-inventory EN_INVENTORY [--port PORT] [--profile PROFILE]
                                   [--json]

| argument | meaning | default |
|---|---|---|
| `--ir IR` | the IR folder of `utsusemi lower --traces` (shot-pictures.json, units/) |  |
| `--jp JP` | the JP copy's folder |  |
| `--en EN` | the EN copy's folder |  |
| `--jp-inventory JP_INVENTORY` | the JP copy's inventory entries.csv |  |
| `--en-inventory EN_INVENTORY` | the EN copy's inventory entries.csv |  |
| `--port PORT` | the port on 127.0.0.1 (0: a free one) |  |
| `--profile PROFILE` | the game profile folder (default: utsusemi/bgi/profiles/subahibi/) |  |
| `--json` | print one JSON document (spec/schemas/cli/) instead of prose |  |

`--json`: The picture review page served on 127.0.0.1 until stopped (Ctrl-C): the pictures that differ between the copies and that the classifier left to the owner's eye; his choices written into the profile's pictures.json. The document comes when the server stops. The `result` (`spec/schemas/cli/picture-review.json`):

| field | type | meaning |
|---|---|---|
| `url` | string | where the page was served (127.0.0.1 only) |
| `pictures` | count | pictures listed for the owner's eye (pictures.json's reviews, the interface's own re-check apart) |
| `to_decide` | count | of them, the pictures whose choice changes what the PSP shows |
| `series` | count | their series: variants of one illustration that differ in the same place, decided together |
| `no_effect` | object of count | the pictures no choice changes, by why (the menus' art, the choices' buttons, shown nowhere, an EN picture that does not fit its place) |
| `decided` | object | of the pictures to decide, those with the owner's choice when the server stopped, by copy |
| `decided.jp` | count | the JP picture |
| `decided.en` | count | the EN picture |
| `left` | count | of the pictures to decide, those without a choice then (they keep the JP picture) |
| `written` | count | choices written while it served |
| `profile` | string | the game profile folder whose pictures.json the page writes |
<!-- /gen:cli -->

- `extract`: entries with their DSC/BSE layers removed; `--convert` writes pictures as PNG, BW
  sounds as the Ogg stream plus a JSON with the loop flag and loop start, BF_Movie frames as PNG.
- `inventory`: every archive and entry of a copy, each decoded (CompressedBG v1/v2 and raw
  pictures, BF_Movie frames, every Ogg page CRC-checked and the Vorbis stream decoded to PCM by
  ffmpeg, movies probed and decoded frame by frame, scenario files parsed, system programs
  checked) or listed as a failure with its reason. Writes `inventory.json`, `entries.csv`,
  `failures.csv`, `summary.md`. Exit status 1 when anything failed. Archives that are all
  zero bytes (the Steam patch's placeholder) and non-archive files are listed, not decoded. Its
  decode pass also gives the copy's decode digest (`src/utsusemi/bgi/decode_digest.py`: a SHA-256 over
  every decoded CompressedBG picture and BF_Movie frame, in archive order, INV-CONV-5), recorded in
  `inventory.json` with the build of the extension that decoded it.
- `census`: the game's dispatch table (`openbgi scn --scan` of the system programs' archive), every scenario file
  decompiled by OpenBGI into `decompiled/` (verified by compiling back), every command's call
  count, files, argument-count distribution (from a stack simulation of the token stream and,
  independently, from the decompiled text; they must agree) and sample call sites
  (`archive/entry:offset`), calls between scenario files, and the system programs round-tripped
  and decompiled into `programs/`. Writes `census.json`, `census.md`, `dispatch_table.txt`.
- `play`: the reference player in a window, with `--overlay` (nothing is written into the copy)
  and its data folder (saves, settings) outside the repository.
- `trace`: the headless reference player through one scene, in the game's own auto mode (START
  is clicked by a script found from a title pass; the config word behind the message window's
  AUTO is written as on when the scene starts) or, with `--skip`, with the skip key held (every message, wait and
  transition runs through at once; the key is pressed again every second, since one held across
  the game's input flush stops counting), writing `<out>/<scene>/trace.jsonl` - every scenario
  command executed with its file offset, arguments, result and the engine primitives its handler
  ran (format: the header of the reference player's patch 0003, `provenance.md` PF-7) - and
  `summary.json`: the scene's commands against the file (each traced offset holds the token
  traced; static command sites executed; argument counts against the census simulation), the
  choices taken and, with `--repeat 2`, whether the runs agree but for the clock. Choices are
  answered by the `--choose` policy (the trace picks a button, the host clicks it: patch 0004);
  the default `new` takes, at each choice command, a button it has not taken before in the run,
  so menus that loop end. A scene is entered by a stub Main laid over the game (`--patch`) that
  calls it, or with `--from-start` through the game's own Main; `--state-from` enters it with the
  flags and work words it had in a playthrough. `--title-button N` clicks another title button
  instead of START (the CG gallery, the scene replay, the extra story), with `--state-in` a
  playthrough run's lasting state written before the title builds its menu (whose buttons the
  global flags unlock). It ends when the scene is left (default) or
  `--frames` presented frames after its first command. `--bg` also writes the other threads'
  primitives as lines (by default they are counted per command). Primitives are folded in the
  trace (runs of one primitive, cycles of up to 8 [s:modules:converter.bgi.params.trace_fold_cycle_max=8]: polling loops); `--fold-check` traces once
  more unfolded and checks the engine's folding against `fold.py`'s. One run at a time: the
  engine keeps the original's single-instance lock.
- `playthrough`: the game as a player plays it, in runs: each run starts a fresh engine at the
  title, clicks START into the game's own Main and plays in skip mode, answering the choices by
  its policy, until a `quit` (the end of the chapter picked in Main, or a return to the title);
  it starts with the lasting state (global flags and work: chapter unlocks, endings seen) the
  run before ended with, as the original keeps them. Each run writes its trace, the state every
  scenario file was entered with (`states/`, for `trace --state-from`), the state it ended with
  and a summary (files entered with their site coverage, choices, global flags).
- `evidence`: for every command of the census, what its traced executions made the engine do -
  executions by pace (auto / skip), argument shapes and ranges, results, primitive sequences
  (polling taken out) with the arguments of a first execution and its trace line, the other
  threads' primitives meanwhile - and its handler (the function the dispatch table names in the
  decompiled programs, its line, the primitives it reaches). Writes `evidence.md`,
  `evidence.json`: the material the commands' meanings are judged from.
- `coverage`: every command site of every scenario file (the census simulation) against the
  traces: per command executed or not, at how many sites, and for one never executed each site
  with its reason (its file never entered - with the notes' why - or a branch not taken).
  Writes `coverage.json` and its rendering `coverage.md`.
- `commands`: the command table - per command the census's facts, the coverage, the evidence and
  the judgements written from them (`src/utsusemi/bgi/profiles/subahibi/judgements/`: meaning, parameters, staging,
  primitives and timing, interactions, category and difficulty for the PSP, citations; rendered
  into the census folder as `judgements.json`, where `coverage --notes` also reads it). Writes
  `judgements.json`, `commands.json` and its rendering `commands.md`; `--check` (run by
  `make data-check`) fails when `judgements.json` or a rendering is not current or a command lacks
  a judgement.
- `align`: every text unit of the JP copy - the message 0x140 with its speaker, the backlog-only
  line 0x143, the ruby 0x14b, the scene name 0x118, the save comment 0x11c, the options of the
  picture-button choice 0x168 (read from the option array the scenario fills before the call) -
  mapped to the EN copy's, per scenario file. The other commands are the anchors (pictures,
  sounds, voices with their voice IDs, flags; numbers left out: the EN timing differs), matched by
  difflib; a match bounds a segment only where it is certain (a key used once on each side, or a
  run of `STRONG_RUN`). Within a segment the messages, grouped into the parts of one displayed line, are
  aligned by a Gale-Church dynamic programme: the EN/JP length ratio, its variance and tail measured
  on the voice-anchored pairs of the whole game; the speaker (JP names mapped to EN names by those
  pairs; a group never mixes speakers), the voice, the line-end flag and the source-line shift (both
  copies were compiled from the same source scripts, so a statement's `line` moves only by the
  lines added or removed above it) as further costs. Units bound to a command pair through its
  anchor (choice options by index). Each row is 1:1, n:m (merge or split), JP-only or EN-only, with
  a confidence and its basis (voice, anchor, length, structure, layout - a unit with no visible
  text). The accuracy is measured: every other run of `HIDE_RUN` voiced lines has its voices hidden
  and the alignment without them must pair them as the voice IDs do (the result is in
  `alignment/summary.json`). `--kohd` aligns the fan
  translation's `fd29ee12a979cb69` the same way and checks its readme's option strings (its lines starting
  with `>`, read at convert time) against the script's labels by hash. Writes the content-free
  tables into the profile (`alignment/en/<hash>.json`, `alignment/kohd/<hash>.json`: every file, voice and
  picture named by the hash of its name, ruling LR-77;
  `alignment/summary.json`, `ui.json`: every choice option with its JP and EN picture - identical,
  the EN copy's own version, or missing, compared by decoded pixels - and what the port needs; the
  save-slot strings; every picture of the JP copy against the EN copy's; `pictures.json`: the class and
  source copy of every picture that differs between the copies - identical, text, mosaic, other,
  unclassified - classified by computation only, ADR-0088) and the texts outside the repository
  (`pairs.jsonl`, `cross-file.jsonl`, `alignment.md` with every row to review, `ui.md`, `pictures.md` with
  the pictures to review). Every text hash is keyed by the JP copy's scenario files (`profile.md` §3;
  `alignment/summary.json` holds the check value). It also writes `decode.json`: the decode digest of each
  copy, taken from that copy's inventory (`--jp-inventory`, `--en-inventory`; refused when the inventory is
  of another folder, has failures or was decoded by another build of the extension); once `decode.json`
  exists, a digest that differs from the recorded one is refused with the copy and both values unless
  `--accept-decode-change` is given (the decoder's output changed on purpose: record it, the change shows
  in the diff of `decode.json`), so regenerating the profile cannot hide such a change. `--check` writes
  nothing into the profile and fails when its tables differ: a wrong copy (another check value: nothing
  compared) or a drift (a table not current; a decode digest that differs is named with its copy and both
  values: the decoder's output changed, INV-CONV-5).
- `budget`: the PSP-side card size of every asset class under the Stage 0 decisions (pictures at
  the canvas scale in swizzled tiles as 8888 or T8 + palette, cropped to their alpha box; masks
  as I8; voices as SAS ADPCM or MP3, mono where the channels are equal - measured on every sound by
  decoding it; BGM as MP3 on our decoder; SE as ADPCM; movies H.264 at the Stage 0 bitrate),
  the largest working set in RAM (the traces replayed: background, bust-shot slots, sprites until a
  full-screen transition or 0x306 removes them, masks, the voice and SEs playing), the most a scene
  could preload, the VRAM of a scene and a transition frame, how the `_l` bust-shots are placed;
  against the limits read from the Stage 0 results. Writes `budget.json`, `budget.md`. The rules
  and their sources are in the header of `src/utsusemi/bgi/budget.py` (a Stage 1 analysis tool; `ir.budget` replaces it, `reconciliation.md` R-4…R-11); `tests/test_budget.py` checks the decisions
  against `tools/gen_media.py` and `src/utsusemi/psp/vag.py`.

## Whole copies at once

From the repository root:

    make data-check GAME_JP=<the JP HD edition folder> GAME_EN=<Steam folder> KOHD=<fan patch folder> [DATA_OUT=<dir>] [ORACLE_FROM=<dir>]

runs `inventory` and `census` on each copy into `DATA_OUT/<jp|en>/` (default
`~/Projects/life/psp3000-data/out`) and fails on any undecoded entry. Each copy is checked for what the
port takes from it: the JP copy for everything; the EN copy for archives, scenarios, pictures and movies
but not sound (`inventory --skip-audio "not consumed: audio comes from JP"`). For the JP copy it also
runs `commands --check`. Its `coverage.json` and `evidence.json` are made only by `coverage` and `evidence` over the
reference traces, which data-check does not run: a `DATA_OUT` without them (a fresh one) takes them from
`ORACLE_FROM`, an earlier `DATA_OUT` of the same copy and census (its `census.json` equal but for the copy's folder, its
tables carrying that census's commands row for row), copies them, renders the command table (`commands`) and checks it
(`tools/package.py oracle`); without them and without `ORACLE_FROM` data-check is refused before any work. With all
three copies `align --check` into `DATA_OUT/align` (the decode digests
from the two inventories against `decode.json` among its checks) and `channels` into `DATA_OUT/channels`; then the
passes, T-REPRO's three conversions (`DATA_OUT/repro/a`: the package and its budget, `budget.json`), the facts, the
design's `[s1:]` citations and the specs' derived values against these outputs. `make data-check` is not part of `make check`, which runs only the synthetic tests.

## Format sources (L-CR-2)

Every file names its sources in its header; by file:

- `bgi/arc.py`, `bgi/layers.py` (archives, DSC, BSE): GARbro `ArcBGI.cs` (MIT) and OpenBGI's format
  documentation.
- `bgi/picture.py` (CompressedBG v1/v2, raw pictures), `bgi/_native.c`, `bgi/_native.h`: GARbro
  `ArcBGI.cs`, `ImageCBG.cs` (MIT) and OpenBGI's format documentation.
- `bgi/_native_dct.c` (the CompressedBG v2 and streamed BF_Movie DCT codec, the weight-built trees):
  analysis note A-6 (its sources: GARbro `ImageCBG.cs` (MIT), the JPEG and JFIF standards, measured behaviour);
  rewritten clean from the note (R-1), accepted by T-DECODE-ID.
- `bgi/sound.py` (BW + Ogg): GARbro `AudioBGI.cs` (MIT) and OpenBGI's format documentation.
- `bgi/bfmovie.py`: OpenBGI's format documentation. `bgi/scenario.py`: OpenBGI's format documentation;
  the inline operand counts and token names are format facts verified by the census's two independent
  argument counts (`provenance.md` PF-6, R-22).
- `bgi/program.py`, `bgi/specialize.py` (the base machine: `local`, `load`/`store`, `jcc`, frames, the library
  compiler style): OpenBGI's format documentation (`docs/dev/formats/scenario.md`, ruling W3-R4); where it is
  silent (a frame's initial contents: a local read before its first store reads zero), observed: the traces and
  OpenBGI's decompiler output as a black box. `bgi/motion.py`: analysis notes A-1 and A-8. `bgi/slots.py`,
  `bgi/lower.py`: `spec/bgi-coverage.toml`, the game profile's judgements (from the game's own procedures),
  notes A-1 and A-8, and the game's system programs as the census decompiles them (the argument layout of
  `0x302`, the transparency of the objects' level, the mask inversions; game behaviour, not GPL code);
  `profiles/subahibi/procedures.py`: the game's system programs as the census decompiles them (game
  behaviour, not GPL code). `bgi/tracecheck.py`: the reference player's traces, read as outputs.
- `psp/psmf.py`: analysis note A-7 (the hardware-verified reference PSMF, pspautotests `test.pmf`) and
  the MPEG-2 Systems standard; rewritten clean from the note (R-17). `psp/vag.py`, `psp/_native.c`, `psp/h264.py`: own work.
- Everything else is own work. OpenBGI is used only as an external program (its tools, and the
  reference player built with this repository's patches) and as a behaviour reference whose observed
  output is recorded in the design; its source is never a source of this package's code (L-CR-1).
