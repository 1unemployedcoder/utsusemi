<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Utsusemi — Stage 2 design

The complete design of the PSP-3000 runtime **Utsusemi** and its Mac-side converter for the
Subarashiki Hibi port, written before any engine code (PLAN.md «Этап 2»). Documents are in
English; the owner's overview is `README.ru.md`. Machine-readable specs are in `spec/` at the
repository root (`architecture.md` §1).

## Reading order

1. `architecture.md` — the two programs, layers, modules, threads, frame lifecycle, ownership of
   shared GPU resources; `spec/modules.toml` is its machine-checked form.
2. `invariants.md` — the properties everything else must keep, with enforcement and tests.
3. `subsystems/` — `script.md`, `render.md`, `text.md`, `audio.md`, `video.md`,
   `resources.md`, `system.md`, `ui.md`, `converter.md`.
4. `spec/bytecode.toml` (<!-- gen:count:ops -->73<!-- /gen:count:ops --> ops) and `spec/bgi-coverage.toml` (<!-- gen:count:coverage.commands -->137<!-- /gen:count:coverage.commands -->/137 census commands [s1:jp/census/census.json#totals.distinct_commands=137], with
   BGI's blocking per command); `spec/formats.toml`, `spec/errors.toml`, `spec/vram.toml`.
5. `style.md` — code style with a rule ID, a reason and an automatic check per rule.
6. `testing.md`, `check3.md`.
7. `reconciliation.md`, `provenance.md`, `profile.md`.
8. `agents.md`, `generated-docs.md`.
9. `adr/` — <!-- gen:count:adrs -->90<!-- /gen:count:adrs --> decision records, without numbers (`adr/README.md` is the index).
10. `analysis/` — the clean-room notes: the only place GPL sources are named.

## Acceptance (PLAN.md Stage 2 table)

| Row | Satisfied by | Note |
|---|---|---|
| Кодстайл C и Python с автоматической проверкой формата | `style.md` (rules, pinned tools, inline configs), `testing.md` T-FMT/T-LINT/T-STATIC | the checks are specified here and built by the tooling wave; "the gate fails on a violation" becomes true then |
| Архитектура: слои, модули, правила зависимостей | `architecture.md`, `spec/modules.toml`, `style.md` A-DEP-1/2, `invariants.md` INV-ARCH-* | dependency violations caught by `lint.py deps` (tooling wave) |
| Системный дизайн каждой подсистемы с бюджетами | `subsystems/*.md`; budgets: `render.md` §6 (GE), `resources.md` §5 (RAM, closes to the byte), `spec/vram.toml` (VRAM: one static allocation), `architecture.md` §6 (CPU per phase), `audio.md` §2 | Stage 0 citations are pinned to their result file and verified; the remaining uncited numbers are for the tooling wave's detector to list; the synthetic worst frame is estimated over budget — remedies apply in both Check 3 branches, item 3 measures the real worst frames |
| Спецификация байткода покрывает перепись | `spec/bytecode.toml`, `spec/bgi-coverage.toml` | <!-- gen:count:coverage.commands -->137<!-- /gen:count:coverage.commands -->/137 [s1:jp/census/census.json#totals.distinct_commands=137]: <!-- gen:count:coverage.op -->107<!-- /gen:count:coverage.op --> lowered, <!-- gen:count:coverage.folded -->17<!-- /gen:count:coverage.folded --> folded, <!-- gen:count:coverage.data -->3<!-- /gen:count:coverage.data --> data, <!-- gen:count:coverage.refused -->10<!-- /gen:count:coverage.refused --> refused with reasons; base tokens covered (checked against `commands.json` in this wave) |
| Журнал решений | `adr/` | every module and op names an existing ADR; no ADR carries a number (both checked in this wave) |
| Конвертер сверен с правилами | `reconciliation.md` | <!-- gen:count:reconciliation -->31<!-- /gen:count:reconciliation --> items with file:line, change and acceptance |
| Происхождение кода и лицензия | `provenance.md` | licence decided by the owner (MIT, GPL only for the OpenBGI patches); P-1 and P-2 closed (wave 2), P-3 open |
| Профиль игры публикуем | `profile.md` | rule, existing checks, keyed hashes before publication (R-13) |
| Удобство для агентов | `agents.md` | AGENTS.md, module READMEs, `make quick`, JSON everywhere, codegen, setup, `tools/psp.sh` |
| Документация-факты генерируется | `generated-docs.md`, citation syntax below | every Stage 0 citation pinned to its result file and verified in this wave |
| Утверждение владельцем | `README.ru.md` | |
| (process, PLAN.md:112) invariants | `invariants.md` | <!-- gen:count:invariants -->73<!-- /gen:count:invariants --> invariants, one owner module each, traceability checked by the gate (T-TRACE-INV); <!-- gen:count:invariant-gaps -->6<!-- /gen:count:invariant-gaps --> findings (GAP) listed |
| (process) test strategy, Check 3 | `testing.md`, `check3.md` | |

## Citations

Numbers that are facts carry their source inline, so the tooling wave can verify or generate
them (`generated-docs.md` §2):
- `[r:<file>:<key>=<value>]` — a hardware result key in the named result file under
  `bench/results/`: Stage 0's of `2026-11-28/` (`bench`, `audio`, `check2`, `mem1`, `sys`, `vpsmf`,
  `vnal`) and Check 3's of `2026-12-07/` and `2026-12-09/` (the Check 3 program's fourth and fifth runs on the PSP,
  `check3.md`); `<file>` is the file's name without its timestamp where no other file has that stem, else its full name
  (`check3_20261207_212453`, `check3_20261209_222153`: a program's re-run writes a second file of its stem, which a
  stem alone cannot pick); a
  key whose part says `milli` holds thousandths of its unit (`ns_px_milli`); verified by the gate;
- `[s1:<path>#<field>]` — a Stage 1 output under `psp3000-data/out/` (outside the repository;
  verified by data-check);
- `[s:<spec>:<dotted.path>=<value>]` — a value of `spec/<spec>.toml`, the one source of a design
  number (a budget, a limit, a period, a threshold of `spec/tests.toml`, a derived value of
  `spec/cost-model.toml`); verified by the gate, rewritten in place by `tools/gendocs.py` when the
  spec changes;
- `[d: <formula>]` — a number derived here, with its formula;
- `file:line` — code in this repository, read in this session.

## Glossary

- **Canvas** — the 480×360 scene space [s:bytecode:canvas.width=480] [s:bytecode:canvas.height=360] (source 1280×960 × 3/8 [s:bytecode:canvas.source_width=1280] [s:bytecode:canvas.source_height=960] [s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8]). **Camera** — the 480×272 window [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272]
  into it, chosen per shot. **Shot** — the interval between two full-screen transitions.
- **Unit** — one compiled source scenario file. **Site key** — `(file, revision, src_offset,
  sub)`, the stable identity of an op.
- **Scene band / window band** — layers below / above the message window; effects apply to the
  scene band.
- **Stream / clip** — MP3 decoded by us on `sceAudiocodec` / ADPCM played by SAS.
- **Layout R** — the measured audio design: our streams + SAS mixed into one channel.
- **Branch nA/nB** — the two outcomes of Check 3 item n, both specified.
