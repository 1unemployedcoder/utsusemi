<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Working with agents

The owner's goal: the published engine should be easy to maintain and read, and most people
will work on it with agents (PLAN.md «Этап 2», 2026-11-28). The design therefore treats an
agent as a first-class reader: small files, one place for each fact, machine-checked rules
with messages that say what to do, and JSON on every tool.

## 1. Root instructions

- `AGENTS.md` at the root is the canonical instruction file (read by most agent tools);
  `CLAUDE.md` contains `@AGENTS.md` plus nothing project-specific of its own. Contents, ≤ 150
  lines [s:tests:docs.agents_md_lines=150]: the two programs and the boundary; the data rule; the clean-room rule (L-CR-1
  verbatim); the commands (`make quick`, `make check`, `make data-check`, `tools/psp.sh`);
  where facts live (specs, generated docs, ADRs, invariants); how to add an op, a module, an
  error code (each a short numbered recipe that ends in `make quick`); what never to do (edit
  generated files, weaken the gate, touch game data in the repo).
- The owner-facing `PLAN.md` stays in Russian and is not an agent instruction file.

## 2. Per-module README

Every runtime module (`engine/src/<m>/README.md`) and converter package has a README whose
top block is generated from `spec/modules.toml` (layer, responsibility, deps, threads, RAM
budget, ADRs, invariants that name it, its tests) between `<!-- gen:module -->` markers, and
whose hand-written part says how the module works and why (≤ 100 lines [s:tests:docs.module_readme_hand_lines=100]). `gendocs --check`
keeps the generated block current.

## 3. One fast check with clear errors

`make quick` — format check, `tools/lint.py` (all rules, each proven on its seeded-violation fixtures, G-FIX-1), spec validation and codegen diff,
`gendocs --check`, runtime host tests, converter unit tests. Target under 60 s [s:tests:gate.quick_seconds_target=60] on this Mac
(measured by the tooling wave; the full `make check` adds the EBOOT builds and PPSSPP runs).
Every violation is one line:

```
engine/src/scene/scene.c:120: C-MEM-1 malloc is not allowed; take memory from the module arena (docs/design/style.md#c-mem-1)
spec/bytecode.toml: T-SPEC op OBJ_FOO has no ADR (docs/design/testing.md#t-spec)
```

Every check script with `--json` prints
`{"ok": false, "violations": [{"rule": "C-MEM-1", "path": "...", "line": 120, "message": "...", "doc": "..."}]}`;
`tools/check.sh quick --json` (the form of `make quick` that make cannot take) prints one document with,
per step, its name, ok, seconds and those violations.

## 4. JSON interfaces

| Tool | JSON |
|---|---|
| `utsusemi <command> --json` (converter) | one document per run; schemas in `spec/schemas/cli/<command>.json`; exit 0/1/2/3 |
| `tools/lint.py --json`, `tools/codegen.py --check --json`, `tools/gendocs.py --check --json` | violations as above |
| `tools/check.sh --json` | per step: name, ok, seconds, violations |
| `tools/psp.sh <cmd> --json` | §7 |
| runtime result/trace files | `key=value` result files (the bench format, parsed by `tools/results.py`), JSONL traces (one event per line: `{"key": [file, rev, src, sub], "op": "MSG", "t": 1234, ...}`) |

## 5. Specs with code generation

| Spec | Generated C | Generated Python | Generated docs |
|---|---|---|---|
| `spec/bytecode.toml` | `engine/src/gen/us_ops.{h,c}` (enum, operand structs, validating decoder, handler table type) | `utsusemi/gen/ops.py` (dataclasses, encoder, decoder) | `docs/generated/bytecode.md` |
| `spec/formats.toml` | `us_formats.h` (packed structs, `_Static_assert` sizes/offsets, LE readers) | `gen/formats.py` | `formats.md` |
| `spec/errors.toml` | `engine/src/base/us_errors.{h,c}` (the error codes are `base`'s vocabulary: `base` returns them and `gen` depends on `base`) | `gen/errors.py` | `errors.md` |
| `spec/vram.toml` | `us_vram.h` | `gen/vram.py` | `vram.md` |
| `spec/modules.toml` | `us_budget.h` (arena sizes, module parameters, the thread table) | lint configuration | `modules.md`, module README blocks |
| `spec/cost-model.toml` | `us_cost.h` (the blur's parameters) | `gen/cost.py` | `cost-model.md` |
| `spec/tests.toml` | `us_tests.h` (`[check3]` and the preload plan's figure: the Check 3 program's numbers) | `gen/tests.py` | — |
| `spec/bgi-coverage.toml` | — | `bgi` lowering tables | `bgi-coverage.md` |

`tools/codegen.py` is plain Python (stdlib `tomllib`, no template engine); generated files are
committed (an agent sees them) and the gate regenerates and diffs them (G-GEN-1, ADR-0046).

## 6. Pinned versions and setup from scratch

`tools/setup.sh` (idempotent, `--json`): checks macOS and Xcode clang; installs nothing
silently — it reports and, with `--install`, fetches: PSPDEV at the release pinned in
`tools/versions.toml` (with the tarball's SHA-256) into `~/pspdev`; `uv` environment
(`uv sync --locked`: the Python of `converter/.python-version`, numpy, pytest, ruff, mypy,
clang-format, clang-tidy, shellcheck, reuse); PPSSPPHeadless at the pinned tag
(`tools/build-ppsspp-headless.sh`); OpenBGI tools and the reference player
at the pinned commit (`tools/build-openbgi*.sh`); PSPLink's PSP side (`tools/build-psplink.sh`); the OFL fonts from pinned URLs checked by SHA-256; Homebrew `lame`, `x264`, `ffmpeg`, `make`, `libusb` at the
versions in `tools/versions.toml` (a mismatch is an error with the exact `brew` command). The
result is a JSON report of every component with its version.

## 7. A connected PSP: `tools/psp.sh`

| Subcommand | Does | Notes |
|---|---|---|
| `status` | is the PSP mounted in USB mode (`/Volumes/<name>/PSP`) or reachable through PSPLink | JSON: mode, volume, free space; through PSPLink the PSP's memory partitions (`meminfo`); PSPLink's build and its resident modules; while the link is busy (below) who holds it, and the PSP is asked nothing |
| `deploy` | copies the EBOOT folder and the packs, only files whose SHA-256 differs from the build manifest; deletes `._*`; a pack is hashed with its package id and header CRC zeroed, as the converter's manifest hashes it (ruling LR-4), so a pack whose content the card holds from an earlier build gets only its header rewritten; each title keeps the record of its last deploy (`deployed.json`) | the card is written only by the PSP, through the adapter's reader path (Photofast risk 7): in USB mode, or by our copier under PSPLink |
| `deploy --port N` | the same without USB mode, written by the PSP itself through our copier (`tools/linkcp`, loaded by PSPLink's `ld`: large reads of `host0:` on a reader thread beside the card's writes, every read and write checked, each file then read back from the card for its size and CRC-32, which the Mac compares with the build's); PSPLink's own `cp` is not used for the build: it moves a small buffer per USB exchange and ends done whatever its writes did (psplink/shell.c `cp_cmd`); only what the card does not hold by its listed size and its title's record is sent, and a pack whose content the record holds under another package id gets only its header written in place (the copier's patch, read back); the card's names are compared whatever their case (FAT; the PSP lists a lowercase short name macOS wrote upper case: LR-186's `card_bytes null` was `se00.usp` sought among `SE00.USP`); a fresh listing checks every size; the record is rewritten, by the copier too, only once all are good (`--size-only`: no read-back; `--full`: no record read, every file sent, after files reached the card other than by a deploy, whose records then no longer tell what the card holds); `--dry-run` lists what it would copy, restamp and remove; reports the copies' and the read-back's MiB/s on the PSP's clock (USB mode's deploy reports its own, flushed to the card) | removes only inside the build's titles; the copier unloads itself after its end line (a returning program would make PSPLink reset) and the deploy checks it left PSPLink's module list |
| `verify` | hashes every pack on the card against the manifest, its header's package id and CRC too | the Mac-side integrity check (resources.md §2) |
| `run PROGRAM` | PSPLink: starts `usbhostfs_pc` once (serving `psp3000-data/out/psp/link/` as the PSP's `host0:`), stages the EBOOT's own program (or a PRX) in a run folder there and starts it (`ld`), `--package` as its `argv[1]` (`ms0:/PSP/GAME/<folder>/` keeps the reads on the card), `--pad` its pad script; first lists the modules loaded after PSPLink's own (`left`: what a previous program left) and refuses to start a second copy of a program still loaded; `--follow` streams its output and stops at its exit, an exception, or the Check 3 program's end line: `unloaded` (it gave everything back and unloaded itself, which PSPLink's module list then confirms: no `reset` before the next run) or `parked` (a thread of it could still run: `reset`), recorded in the run folder (`end.json`) (works under PSPLink's memory layout, so it is for behaviour, not for measurements; PLAN.md risk 8) | falls back to "start it from the XMB" instructions when PSPLink is not reachable; a run that parked or whose module stayed is a finding (its exit code says so) |
| `logs` | fetches what the PSP writes (`results/`, `crash.txt`, traces, the frame-counter build's `perf.txt`, `flash.log`, `hwlink/`) into `psp3000-data/out/psp/<date>/`; with `--port` the PSP copies them to `host0:` itself, each checked by its size on the card (PSPLink's shell holds no digest command); `--stream` follows the running program's stdout and stderr | |
| `shot --out FILE` | the screen as PNG: PSPLink's `scrshot` (a BMP of the frame on screen) converted on the Mac | during a run only with `--during-run`: the frame-counter build's own `dump.req` (nothing on the shell), else `scrshot` beside the run when no client holds the shell |
| `ps`, `mem` | the threads (`thlist v`: status, priorities, stack and its free bytes, run clocks) and modules (`modlist v`: text address and sizes); the memory partitions (`meminfo`) and the power and clocks (`power`) | one JSON document each |
| `exception` | the current exception through PSPLink: EPC, the return address and BadVAddr mapped to function and `file:line` (`psp-addr2line`, `psp-nm`) on the ELF the run's PRX came from; refused when that ELF was rebuilt since | |
| `reset`, `stop` | PSPLink restarts (ending the program); the `usbhostfs_pc` `run` started ends | `reset` takes no key: `reset vsh`/`updater` reboot into another mode and are refused |
| `hwtest` | deploys and, after the owner runs it, fetches and compares the hardware regression results (T-HW-REG) | |

The guard (`tools/pspkit/link.py`). PSPLink dropped twice on 2026-12-07 while the Mac polled it every minute (ruling
LR-138), and once most likely because a test's `pspsh -e exit` reached it, which leaves it for the XMB (LR-140, LR-142,
inferred); a new connection to a channel's port makes `usbhostfs_pc` close the client before it; and a run that
measures must not share the link. So every command is
one short shell session and none polls; `exit`/`quit`, `poweroff`, `modexec` and `reset KEY` are refused before they
are sent (only the bare `reset`, which reloads PSPLink in place); and every command that talks to PSPLink or its server
takes the link's lock (`link.lock` in the link folder, an flock its holder's death releases), which `run` and
`slice.py hw` keep for their whole run: it is refused while another holds the lock, while another client holds one of
the channels (lsof: nothing is sent on the port to find out), or while a run folder was written within the last
seconds (a program writing its channel, whoever started it) unless that run ended: its output's last line is an end
line or `run` recorded its end (ruling LR-178: the guard refused a reset because the park line itself was a second
old). A program PSPLink started ends best by giving back what it holds and unloading itself (psplinkusb's own loader
ends so: `sceKernelSelfStopUnloadModule`, bootstrap/main.c), not by exiting (PSPLink hooks the exit and reloads itself)
or parking for a `reset`: on 2026-12-10 a `reset` beside a parked Check 3 run whose mixer, loader and reader still ran
left PSPLink silent until the owner restarted it (engine/hwtest/unload.c). What that reset is (psplinkusb
psplink/main.c exit_reset and psplinkReset; the shell's `reset` calls the same): a kernel thread of PSPLink's prints
its reset line, suspends every user thread where it stands (sceKernelSuspendAllUserThreads: none is stopped, none
waited for) and reboots into PSPLink's EBOOT from the card (sceKernelLoadExecVSHMs2). PSPLink's own threads (the shell
and the USB host file system's) outrank every thread of ours, so no thread of ours can starve them; what the reboot can
meet is a thread of ours suspended inside a firmware call: the 2026-12-12 skip window, whose QUIT came with the loader
reading the card and whose build then exited, left PSPLink silent, the only window run ended so by then whose loader
was busy in its last frame; every other whose hand-over was recorded handed back (ruling LR-256). So both programs
PSPLink starts end a link run one way (ruling LR-257; engine/tests/psp/linkend.h, linked into both): their threads
stopped first (the Check 3 program's load; the frame-counter build through app's exit path, INV-SYS-10), then the GE
drained and pspgu's callbacks off, the movie library ended, snd's decoders and SRC channel, sys's threads, power slot,
modules, memory and volatile partition given back, the end line (`check3: link run unloaded`, `hwlink: link run
unloaded`) and the unload, or the park line when a thread could still run; never the exit. The Mac's followers
(`psp.sh run --follow`, `window.py hw`, `slice.py hw`: pspkit.ops.end_of) end on that line and take the hand-over as
the module gone from PSPLink's list, its shell carrying on; a module still there refuses the next load. The emulator
runs the frame-counter build's link run through engine/tests/psp/linkld, PSPLink's `ld` in its place, which sees the
module go (the gate's smoke).

PSPLink's PSP side (psplinkusb, BSD-3-Clause) is built by `tools/build-psplink.sh` from the commit the pinned PSPDEV
release built its host tools (`pspsh`, `usbhostfs_pc`) from (`tools/versions.toml` `[psplinkusb]`, which
`tools/setup.sh` checks against the release's `build.txt`); the script stages its card folder outside the repository.
What it keeps loaded is two kernel modules (the shell and the USB host file system) and their two kernel threads:
the kernel partition's memory, not the program's; its loader EBOOT, the one user module, unloads itself once the shell
runs, and the loader's PARAM.SFO asks for the same extra RAM as ours (`MEMSIZE=1`), so the program PSPLink starts sees
the user partition of system.md §5 whole. `status` prints the modules' bytes as built and, with the PSP connected,
the partitions as the PSP reports them, which is the check of that reading.

The frame-counter build (`engine/tests/psp/perf`, its README) carries a debug channel over the folder it was started
from: a pad script it reads (presses timed by frame, the title, the session, the op count, or each wait for the
player; `boot first`, a first boot with the card's system record unread; `session <root>` with `var` lines, a session
started directly at a unit with its entry state, as the whole game's host runs start them), a telemetry file it writes
while it runs (a row per frame and per op, the session's start state), frame dumps as pictures on request, and a QUIT.
Under PSPLink that folder is on the Mac, so `tools/slice.py hw` runs the opening from the title from a first boot (the
timeline's start) and compares its op rows with the converter's timeline past every divergence, each divergence and
each shift of the run's times listed with its site (T-HOSTRUN on the PSP), and `tools/window.py hw` runs session
windows back to back (ruling LR-199: the sessions that hold the windows the cost model ranks riskiest, each run's
frames checked against the model's prices by site); without PSPLink the same
build reads and writes the card (`slice.py hw --stage`, then `--channel` on the folder `logs` fetched). The gate runs
the channel in PPSSPPHeadless on the synthetic package (`engine/tests/psp/perf/smoke.sh`), from New game and started
directly, the two runs' op rows and frame dumps equal.

## 8. Conventions that help agents

- Rule IDs, invariant IDs, test IDs and ADR IDs are stable and greppable; code comments cite
  them where a decision shows (`// ADR-0030`, `// INV-GPU-1`).
- Files ≤ 800 lines [s:tests:check.G-SIZE-1.file_lines=800], functions ≤ 80 [s:tests:check.G-SIZE-1.function_lines=80] (G-SIZE-1).
- Every public function documents its threads and errors (C-DOC-1).
- Facts are never copied into prose: cite or generate (D-FACT-1).
- The host build runs layers 0–4 on the Mac, so most changes are testable without a PSP.
