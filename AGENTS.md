<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Utsusemi — instructions for agents

Utsusemi is a PSP-3000 runtime and a converter (macOS, Windows) that ports Subarashiki Hibi. The design is
`docs/design/` (start at its `README.md`); the plan, the owner's decisions and the acceptance tables
are `PLAN.md` (Russian, the owner's): read it before any work; a stage closes only by its table.

## Two programs, one boundary

- `engine/` — the runtime (C11, PSPSDK, sceGu); it knows nothing of BGI and executes only the
  meaning-level bytecode (ADR-0002). Layers and allowed dependencies: `spec/modules.toml`.
- `converter/` — the converter (Python, two C extensions): the package `utsusemi` (`common`,
  `gen`, `bgi`, `psp`, `cli`; `converter/README.md`); only its `bgi` front end knows the original engine.
- The boundary is the package: both sides use code generated from the same specs (`spec/`), so the
  bytes the converter writes are the bytes the runtime decodes (T-CODEC).
- `tools/patches/openbgi/` is a GPL-2.0-only development tool, never linked into or shipped with either.

## The data rule

No byte of the game (archives, scripts, images, audio, movies) or anything derived from it (text,
names) ever enters this repository, a fixture, a test, a log or a report, or leaves the owner's Mac
and PSP. Game copies and converter output live outside the repository (`~/Projects/life/psp3000-data/`);
`/data/` and `/out/` are ignored as a backstop. Tests use synthetic data only. The game profile
(`converter/src/utsusemi/bgi/profiles/subahibi/`) holds only identifiers, hashes, offsets, coordinates and our words.

## Clean room (style.md L-CR-1, verbatim)

**Clean room.** Runtime and converter code are written from specs: this design, format documentation,
measured or traced behaviour. GPL sources (OpenBGI, PPSSPP) may be read only in a separate analysis
step whose output is a fact note (prose, tables, numbers) in the design or an ADR; the code is then
written from the note by someone (human or agent) who does not have the GPL source of the same
function in view. Never transcribe, translate or paraphrase GPL code.

## Commands

| Command | What |
|---|---|
| `make quick` | format, static checks, `tools/lint.py`, specs and codegen diff, generated docs, host and converter tests: seconds; run it before every hand-off |
| `make check` | THE gate: `make quick` plus the converter's tests on a sanitizer build, the EBOOT builds, `-fanalyzer` and clang-tidy, the link check, PPSSPPHeadless smoke runs |
| `tools/check.sh [quick] --json` | one JSON document: per step name, ok, seconds, violations |
| `make data-check GAME_JP=… GAME_EN=… KOHD=… [ORACLE_FROM=DIR]` | the converter on the owner's copies (outside the gate; outputs outside the repository); a DATA_OUT without the JP census's oracle tables (`coverage.json`, `evidence.json`: only the reference traces make them) takes them from ORACLE_FROM, an earlier DATA_OUT of the same copy and census (its census.json equal but for the copy's folder, the tables carrying its commands; copied, never over other tables, the command table rendered here), else it is refused before any work (`tools/package.py oracle`) |
| `make data-check GAME_EN=… [INPUTS_ONLY=1]` | the Steam mode (the EN Steam copy alone, ruling LR-336): the copy told by its hashes, its inventory, census and channels, and one conversion into DATA_OUT/steam; `tools/package.sh run --inputs DATA_OUT --out OUT --game EN` takes its inputs |
| `uv run --locked --project converter python -I tools/steamprofile.py shots\|write\|identify ...` | the Steam mode's profile tables from both copies (`write`: the owner's cameras carried to the EN copy's shots by content into framing-steam.json, the EN pictures' hints into hints-steam.json; `--check` compares) and the EN copy told by its hashes (`identify`) |
| `tools/package.sh run --inputs DATA_OUT --out OUT --game … --en-game … [--measured FILE] [--json]` | the fast package for the PSP: one conversion through the converter's cache (with data-check's measured GE times, its `MEASURED`, by default), the opening's timeline, host run and PPSSPP smoke, and the card tree OUT/tree for `tools/psp.sh deploy --port N`; it takes a data-check's inputs only when their stamp (DATA_OUT/inputs.json, written by data-check; `INPUTS_ONLY=1 tools/data-check.sh` writes just the inputs and it, into a fresh DATA_OUT with `ORACLE_FROM=<an earlier DATA_OUT>`) matches this tree; the full data-check stays the acceptance check |
| `uv run --locked --project converter utsusemi <command> [--json]` | the converter's command line: with `--json` one document (`spec/schemas/cli/`); exit `0` ok, `1` failed, `2` usage, `3` missing input |
| `uv run --locked --project converter utsusemi retrace --game … --trace DIR [--json]` | re-run a standard reference trace with its own inputs and write beside it the side files T-TRACE reads (`background.jsonl`, `returns.jsonl`); a replaced standard trace needs it (data-check's digest check names it) |
| `uv run --locked --project converter utsusemi frame-review --ir … --jp … --en … --jp-inventory … --en-inventory …` | the framing review page on the loopback interface only (the owner's cameras and movie aspects into the profile's `framing.json`; it reads `lower --traces`' `shots.json` and the profile's `hints.json`, which `utsusemi align --shown` writes) |
| `uv run --locked --project converter utsusemi picture-review --ir … --jp … --en … --jp-inventory … --en-inventory …` | the picture review page on the loopback interface only (the owner's choice between the copies' pictures the classifier left open, into the `decided` column of the profile's `pictures.json`, which `utsusemi align` keeps; it reads `lower --traces`' `shot-pictures.json` and `units/`); `utsusemi align --shown` then makes `hints.json` again, which the package takes each picture's copy from |
| `uv run --locked --project converter python -I tools/uimock.py --en … --jp … --census … --package … --eboot … --out … [--built]` | the interface mock-ups: the EN copy's art relaid per screen, drawn by the uimock EBOOT (the gate builds it) in PPSSPPHeadless, one PNG per screen into OUT outside the repository, each checked against its composite (`tools/uimockkit`) |
| `uv run --locked --project converter python -I tools/slice.py guide --package PKG --out RUN [--json]` | the owner's guide facts for Check 3 from a package and its host run (`RUN/hostrun.txt`): the times of what to watch, the choices, the effects, the perf.txt counters the PSP should write, into `RUN/guide.json` outside the repository; it fails when the host run's trace differs from the timeline |
| `uv run --locked --project converter python -I tools/window.py prices\|select\|entry\|host\|hw\|ppsspp\|rebase\|same ... [--json]` | session windows on the PSP (ruling LR-199): every frame of every session the PSP can run priced by the cost model, the riskiest windows (or a to-measure list's sites) chosen into a batch of PSP minutes, each run's host run and pad script (`session <root>` with its entry state), the runs back to back over PSPLink or in PPSSPPHeadless checked against their host steps and the model's prices by site, outputs outside the repository |
| `uv run --locked --project converter python -I tools/sitetimes.py --run TELEMETRY STEPS PACKAGE [--run ...] --prices SITE_PRICES --out MEASURED` | the PSP runs' GE p99 and misses by site (full runs and session windows, each from its hwlink telemetry, its session's steps.jsonl with the host run beside it and the package it ran; the frames put to the sites a conversion's site_prices.json draws at by the run judge's own attribution) into one measured-times file (`utsusemi-measured/4`, outside the repository) |
| `uv run --locked --project converter python -I tools/bands.py MEASURED DATA_OUT/ir/site_prices.json` | the cost model's error bands per class of frame from those runs against a conversion's site prices, written into MEASURED; the next `utsusemi lower\|convert --measured MEASURED` (data-check: `MEASURED=`) takes a remedy only at a certain-over or measured-over site and lists the rest to measure in `ir/to_measure.json` |
| `uv run --locked --project converter python -I tools/gamenames.py cite\|scan\|names\|name ... --data DATA_OUT [--kohd KOHD --copy DIR ...]` | game names (G-DATA-2: the repository writes a game file's name only as its hash): `cite <hash>:<line>` opens the census file a citation names (a hash-named link, no name printed); `scan` and `names --check` are data-check's searches; `names --write` regenerates the gate's denylist (the profile's `names.json`, keyed hashes under the names key, which lives only on the owner's Mac: `$UTSUSEMI_NAMES_KEY` or the data folder's `names.key`; without it `lint.py data` skips the keyed search in one line and checks the name forms); `name <hash>` prints a name to the terminal only |
| `uv run --locked --project converter utsusemi make-psp --version hd+steam --jp … --en … [--kohd …] --out NEW --eboot EBOOT [--any-homebrew-version] [--progress] [--json]` | a player's conversion (no developer tool): the copies told by the profile's per-file hashes before anything else (a wrong copy refused in seconds), inventories, the profile checks, alignment, channels, convert with the profile's dispatch facts, pacing and measured times, and the card's folder NEW/PSP/GAME/utsusemi with the packs and the product EBOOT (`make -C engine`) under the game's name, its icon and background cut from the copy's title screen (`cli/xmbart.py`; the published EBOOT holds no picture); `utsusemi-patcher` is its window |
| `uv run --locked --project converter python -I tools/shipmeasured.py MEASURED [--check]` | the PSP's measured times into the game profile (`measured.json`, what make-psp takes); data-check runs `--check` |
| `tools/publish.sh export --out DIR [--update --message TEXT] [--author …] [--dry-run] [--json]`, `tools/publish.sh audit --tree DIR` | the public release: a new repository (or one commit on top of an earlier export) of this tree minus `tools/release.toml`'s exclusions, committed only after its audit (G-DATA-2 keyed, secrets, licences, the owner's personal data) |
| `uv run --locked --project converter python -I tools/bundle.py build --out DIR \| check --bundle DIR \| finish --bundle DIR\|ZIP --eboot EBOOT --out DIR [--json]` | the player's bundle (macOS arm64, Windows x64): `build` puts it together for the platform it runs on from the pins and this repository, without the EBOOT (`.github/workflows/bundle.yml`, started by hand, does it on both); `check` tries an unpacked one in a clean environment; `finish`, on the owner's Mac, compares it with its own assembly, adds the EBOOT (`make -C engine`), the bytecode and the macOS app's ad hoc signature, searches every file as the release audit does (a finding: no zip) and writes the zip and its SHA-256 |
| `tools/psp.sh status\|deploy\|verify\|logs\|run [--json]` | a connected PSP: USB mode or PSPLink |
| `tools/psp.sh deploy\|logs --port N`, `shot --port N --out FILE`, `ps\|mem --port N [--json]` | the PSP over PSPLink alone (no USB mode): deploy only what changed through our copier (`tools/linkcp`: large blocks, each file read back for a CRC-32; a pack of the same content restamped in place); fetch what the PSP wrote, checked by size; the screen as PNG; threads and modules; memory, power and clocks. Each is one short session under the link's lock: refused while a run (`psp.sh run`, `slice.py hw`) holds it, another client holds a channel or a run folder is being written; no command ever leaves PSPLink for the XMB |
| `uv run --locked --project converter python -I tools/rates.py RESULTS [--toml] [--json]` | the GE rates from a Check 3 result file with item 12 (each rate from two cases; one not standing above its noise refused), and with `--toml` the cost model's `[[derive]]` entries citing them |
| `tools/setup.sh [--install] [--json]` | this machine against the pins; installs only with `--install` |
| `tools/codegen.py`, `tools/gendocs.py` | regenerate code and documentation from the specs (`--check` diffs) |

Every check prints one line per violation, `path:line: RULE-ID message (docs/design/<doc>.md#<anchor>)`;
the anchor explains the rule and what to do.

## Where facts live

- Specs (`spec/*.toml`): bytecode, formats, errors, VRAM, modules (layers, deps, threads, RAM),
  cost model, test thresholds, BGI coverage. The one source of every design number; a derived value
  carries its inputs and the gate recomputes it. The converter's JSON documents: `spec/schemas/cli/`.
- Generated, never edited by hand: `engine/src/gen/`, `engine/src/base/us_errors.{h,c}`,
  `converter/src/utsusemi/gen/`, `docs/generated/`, `docs/design/adr/README.md`, every
  `<!-- gen:… -->` block (a generated file carries the G-GEN-1 banner).
- Why: the decision records (`docs/design/adr/`, no numbers) and the design's prose, which cites:
  `[r:]` a hardware result (Stage 0's or Check 3's), `[s1:]` a Stage 1 output, `[s:]` a spec value
  (`docs/design/README.md`).
- Properties and their tests: `docs/design/invariants.md`; a test names the IDs it proves
  (`# INV-SCR-2`), and the gate fails on an invariant whose owner exists and no test names.
- Pinned versions: `converter/uv.lock` and `tools/versions.toml` only.

## Hardware is the authority

Real PSP-3000 hardware is the authority for timing, Media Engine behaviour, Memory Stick speed and GE
edge cases. Only PPSSPP's software renderer at 1× [s:tests:check.T-PIX.ppsspp_render_scale=1] is a GE
stand-in: 64 [s:tests:check.T-GE-PARITY.matching_count=64] of 72 [s:tests:check.T-GE-PARITY.total=72]
readback CRCs equal the PSP's (alpha writes, destination-alpha composite, depal filters; T-GE-PARITY in
the gate); the OpenGL and Vulkan renderers matched far fewer in the Stage 0 GUI runs; the tiled in-place
filter and dither patterns need the PSP. Results: `bench/results/2026-11-28/`.

## Recipes

Add an op:
1. Name the decision record of its mechanism, or write one in `docs/design/adr/` (no numbers).
2. Add its `[[op]]` to `spec/bytecode.toml` (code in its group, waits, operands with types, `adr`,
   `use_min`, `doc`); a BGI command lowering to it goes to `spec/bgi-coverage.toml`.
3. Run `tools/codegen.py` (decoder, encoder) and `tools/gendocs.py` (`docs/generated/bytecode.md`).
4. Write the handler (`engine/src/play`) and the lowering (`utsusemi.bgi`), each with tests that name
   the invariants they prove.
5. `make quick`.

Add a module:
1. Write the decision record that says why it exists (`Governs:` names it).
2. Add it to `spec/modules.toml`: layer, `deps` (lower layers only), threads, `ram_bytes`, licence,
   source, `adr`, `doc`.
3. Create `engine/src/<m>/<m>.h` (every declaration commented, `us_<m>_*` names), its `README.md`
   with an empty `<!-- gen:module -->` block and a short how and why, and `engine/tests/test_<m>.c`.
4. Run `tools/codegen.py` (`us_budget.h`) and `tools/gendocs.py` (the README block, the tables).
5. `make quick`.

Add an error code:
1. Add an `[[error]]` to `spec/errors.toml`: `US_E_*` name, family, the next `n`, severity, a
   message in our own words, a hint for developers.
2. Run `tools/codegen.py` (`engine/src/base/us_errors.{h,c}`, `utsusemi/gen/errors.py`).
3. Return it from the function that detects it (`US_MUST_CHECK`); log the raw firmware code beside it.
4. Run `tools/gendocs.py` (`docs/generated/errors.md`).
5. `make quick`.

## Never

- Edit a generated file: change its spec or source and regenerate.
- Weaken the gate: no skipped step, relaxed flag, `|| true` or allowlist entry that hides a real
  violation, no `--no-verify`. A red check is fixed at its cause.
- Put game data in the repository, or write a number that is a fact without its citation.
- Read GPL source while writing the code of the same function (L-CR-1).

## Layout and toolchain

`bench/` Stage 0 hardware benchmarks (frozen; `bench/results/` also holds Check 3's result files); `engine/` the runtime; `converter/` the converter
(uv; the package in `converter/src/utsusemi/`); `spec/` the specs; `tools/` gate, lint, generators,
scripts; `docs/design/` the design; `docs/generated/` generated facts; `.tools/` locally built tools
(ignored).
The PSP toolchain is the PSPDEV prebuilt release of `tools/versions.toml` `[pspdev]` at `~/pspdev`;
Makefiles set `PSPDEV ?= $(HOME)/pspdev` and prepend `$(PSPDEV)/bin` to `PATH` themselves: do not edit
shell profiles. Python runs as `uv run --locked --project converter python -I` (the interpreter of
`converter/.python-version`). PPSSPP: the GUI app at the `[ppsspp]` tag for manual runs, the
headless build from source into `.tools/` (`tools/build-ppsspp-headless.sh`).

## Language

Code, comments, commit messages, agent briefs and reports: English. Text addressed to the owner:
Russian.
