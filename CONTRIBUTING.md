<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Contributing

Read [`AGENTS.md`](AGENTS.md) first. It is written for human contributors and coding agents alike. It covers:

- the data rule: no byte of the game, and nothing derived from it, ever enters the repository, a test, a log or an
  issue. Tests use synthetic data only;
- the clean-room rule for GPL sources (OpenBGI, PPSSPP): read them only in a separate analysis step that produces a
  fact note, and never transcribe, translate or paraphrase GPL code;
- the commands, where each fact lives, and the recipes for adding an op, a module or an error code.

Before you hand in a change, run `make quick`, then `make check` (the gate). A red check is fixed at its cause. Do
not skip a step, relax a flag, or add an allowlist entry that hides a real violation.

New files carry an SPDX licence header naming MIT and the copyright line (copy them from a neighbouring file), and
source files also carry a provenance line. Code is MIT, except `tools/patches/openbgi/`, which is GPL-2.0-only. Add yourself to `AUTHORS`
when you contribute.

Code, comments, commit messages and documentation are in English.
