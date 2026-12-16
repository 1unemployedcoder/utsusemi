<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Generated documentation

Owner decision, 2026-11-28: «генерируем прозу детерменированно о фактах из кода, чтобы не
следить за ней». Facts are generated from their sources; hand-written prose explains only why.

## 1. What is generated from what

| Fact | Source | Output | Generator |
|---|---|---|---|
| modules, layers, dependencies (table + Mermaid graph), thread affinity, RAM budgets (with the pool remainder) | `spec/modules.toml` | `docs/generated/modules.md`; module README blocks | `tools/gendocs.py` |
| ops, operands, encoding | `spec/bytecode.toml` | `docs/generated/bytecode.md` | gendocs |
| census coverage (without counts) | `spec/bgi-coverage.toml` + the profile's judgements | `docs/generated/bgi-coverage.md` | gendocs |
| census coverage with call counts | the above + `commands.json` (game-derived) | `psp3000-data/out/docs/bgi-coverage-counts.md` (outside the repo) | data-check |
| binary formats | `spec/formats.toml` | `docs/generated/formats.md` | gendocs |
| VRAM map and configurations | `spec/vram.toml` | `docs/generated/vram.md` | gendocs |
| error codes and messages | `spec/errors.toml` | `docs/generated/errors.md` | gendocs |
| converter CLI options and JSON documents | the argparse parser (`utsusemi.cli.build_parser`) and `spec/schemas/cli/<command>.json` | `converter/README.md` block | gendocs (R-19, R-18) |
| tool versions | `uv.lock`, `tools/versions.toml` | `docs/generated/tools.md` | gendocs |
| Stage 0 / Check 3 measurements cited by the design | `bench/results/*/*.txt` | `docs/generated/measurements.md` (every cited key with its value and file) | gendocs |
| GE cost-model constants | the result keys named in `spec/cost-model.toml` (tooling wave) | `docs/generated/cost-model.md`; `utsusemi/gen/cost.py` | codegen |
| style rules index | `docs/design/style.md` rule tables | `docs/generated/rules.md` (ID → check) | gendocs |
| invariants traceability | `docs/design/invariants.md` + INV IDs in test sources | `docs/generated/invariants.md` (ID → owner → tests; fails on an invariant without a test) | gendocs |
| ADR index | front matter of `docs/design/adr/*.md` | `docs/design/adr/README.md` | gendocs |
| budgets of the game (card, RAM working set, frame cost top 20 [s:modules:converter.ir.params.cost_top_frames=20]) | pass 10 of the converter: `ir.cost` (`lower`) and its budget part, `ir.budget`, on the package as written (`convert`) | `psp3000-data/out/ir/` and `psp3000-data/out/repro/a/budget.json` (outside the repo) | data-check |

## 2. How the gate keeps them true

- `tools/gendocs.py --check` regenerates every output in memory and fails on any difference,
  printing the stale file and block (`make quick` and `make check`).
- Generated blocks inside hand-written files are delimited by
  `<!-- gen:<name> -->` … `<!-- /gen:<name> -->`; anything between them is overwritten.
- Citations in hand-written prose are checked by `tools/lint.py cite`:
  - `[r:<file>:<key>=<value>]` — `<file>` is the result file's stem without its timestamp
    (`bench`, `audio`, `check2`, `mem1`, `sys`, `vpsmf`, `vnal`); the value must equal that key in
    that one file (gate). A key present in several files with different values (e.g.
    `sys.save.dialog_roundtrip`: `fail` in `sys`, `pass` in `check2`) can only be cited with its
    file;
  - `[s1:<path>#<field>…]` — Stage 1 outputs outside the repository (checked by data-check,
    which has them; the gate checks only the syntax);
  - `[s:<spec>:<dotted.path>=<value>]` — a value of `spec/<spec>.toml` (e.g.
    `[s:modules:runtime.audio.params.grain_samples=1024]`): the value must equal that field (exact;
    integers in any base, floats as TOML reads them) in the gate (`lint.py cite`);
    `tools/gendocs.py --write` rewrites the value in place when the spec changes and `--check`
    fails on a stale one. Every design number without a measurement or a Stage 1 source lives in
    the spec of its consumer (a runtime module's parameter in `spec/modules.toml` under that module,
    a value both programs share in the format, bytecode or VRAM spec, a test threshold in
    `spec/tests.toml`, a derived GE cost in `spec/cost-model.toml`) and the prose cites it;
  - `<!-- gen:count:<name> -->N<!-- /gen:count:<name> -->` — a count of entries of the repository
    (ops, coverage decisions, ADRs, invariants, reconciliation items), written by gendocs and checked
    by `lint.py cite` now;
  - `[d: <formula>]` — a derived number with its formula inline; the tooling wave moves each
    derivation into `spec/cost-model.toml` or the budget step and replaces the bracket by a
    generated fragment.
- **Uncited numbers**: the same tool flags any number in design prose and module READMEs that
  is neither inside a citation, a code span, a generated block or an identifier, nor on the
  allowlist of non-facts (stage, item, section, option and question numbers; IDs; dates in a
  status line). Each hit is cited, moved into a generated block, or reworded.
- **Decision records carry no numbers** (PLAN.md «журнал решений, без цифр»; D-ADR-1): an ADR
  states the decision and the reason and points to the design document that holds the cited
  figures; `lint.py adr` fails on any digit outside the allowed ID patterns.
- **Invariant traceability**: `docs/generated/invariants.md` (ID → owner → tests) is generated
  from `invariants.md` and from the INV IDs named in test sources; the gate fails on an
  invariant no test names (T-TRACE-INV).
- Game-derived facts (counts, sizes) may appear in repo docs only as citations; they are not
  content (PLAN.md already cites them) but they change with the data, so data-check verifies
  them.

## 3. What stays hand-written

Decision records (`adr/`), the "why" sections of the design documents and module READMEs,
`AGENTS.md`, the owner's `PLAN.md` and overviews. They cite generated tables instead of copying
numbers (D-FACT-1, D-WHY-1).

## 4. Status of this wave's documents

The design documents are hand-written now, with every factual number cited in the syntax above
so that the tooling wave can mechanically (a) verify every `[r:…]`, (b) replace tables that
restate specs (`architecture.md` §3, the VRAM tables of `render.md` §4, the error list) with
generated blocks, and (c) move each `[d:…]` formula into a generated model.
