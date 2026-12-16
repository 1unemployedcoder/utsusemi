<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# The frame-counter build and its debug channel

The product EBOOT with test hooks (`main.c`; testing.md T-HW-PERF): the frame counters of `perf.txt`, the frame
recorder's `flash.log` (render.md section 11) and a debug channel through which the Mac drives and watches the PSP.
Nothing of it is in the product: the hooks are `us_app_env_t`'s, which the product's entry leaves empty.

## The channel

Its folder is the one the build was started from: the card's title folder from the XMB, or `host0:/<run>/` under
PSPLink, which is a folder on the Mac (`tools/psp.sh run`). With PSPLink, argv[1] names the package's folder apart
(`ms0:/PSP/GAME/<folder>/`: the reads stay on the card while the channel's files live on the Mac). The formats are
the header text of `engine/tests/us_test_hwlink.h`, which the build and its host test (`test_hwlink.c`) share.

| File | Who writes it | What |
|---|---|---|
| `pad.txt` | the Mac (`tools/slice.py hw`, `tools/window.py hw`) or the owner | presses, a frame dump, the end or a fault (the probe of PSPLink's exception path), each at an anchor: a frame, the title's n-th frame, the session's n-th frame, the op count, or each wait for the player; `boot first`: the build boots as a first boot, the card's system record unread (a run compared with the timeline starts where it does); `session <root>` and `var <word> <value>`: the session at that unit started directly once the boot is done, its entry state stored before its first step |
| `dump.req` | the Mac, any time | asks for a frame dump: the build's writer looks for it every 60 [s:tests:check.T-HW-PERF.dump_poll_frames=60] frames while the GE is idle, at most 60 [s:tests:check.T-HW-PERF.dump_poll_late_frames=60] more with it drawing, removes it, and main takes the dump at its next frame |
| `hwlink/telemetry.txt` | the build | a row per frame (counters, the last op, the GE's display lines, flags) and per op (trace.txt's form), whether the session starts from the card's system record or a first boot's state, each save request's start and end by kind (app's own, the player's, the safe point's save in the background: `slicekit.hw.saves` puts misses and time taken from main to each background save), each background save's utility start by why (`ustart`: a still frame, urged, the
bound; ruling LR-296: the judge checks the starts against the host run's model of each frame's picture and classes a
missed frame whose screen did not move as `still`), the presses, the dumps, the channel's own writes, a fatal stop, the exit path's `quiet` row, a link run's `link` row, the end |
| `hwlink/threads.txt` | the build's writer thread | while each background save's first frames run, every thread's run time per sample and the time none of them ran (where a late hand-over's time went: lane CPUFRAME) |
| `hwlink/dump_<frame>.bmp` | the build's writer | the frame on screen, which main holds there while the writer makes the picture from it; the recorder's frames go to `flash.log` with it |
| `perf.txt`, `flash.log`, `crash.txt` | the build | as before, now in the channel's folder |

A run ends (the script's QUIT, or the end once a direct session is done) as HOME's quit ends the product: perf.txt,
diag.txt and flash.log written, then app's exit path (`us_app_quit`: the mixer's thread returned, the loader parked
with every file closed, the GE drained; no frame row after the QUIT's) and the `quiet` row with those facts. Started
from the XMB it then writes the `end` row and exits. A link run (argv[1] given: PSPLink's `ld`) never exits, which
PSPLink would turn into its reset (every user thread suspended where it stands, then a reboot from the card: the skip
window whose QUIT came with the loader reading the card left PSPLink silent, ruling LR-256): it gives everything back
and unloads itself as the Check 3 program does (engine/tests/psp/linkend.h, ruling LR-257), the `link` row (the way,
whether everything was given back, the files open, the module's threads left, the user partition as before boot)
and the `end` row written first, then `hwlink: link run unloaded` on stdout, on which the Mac's follower ends and finds
the module gone; `hwlink: link run parked` when a thread could still run (only `tools/psp.sh reset` frees it).
INV-SYS-10; `tools/slice.py hwcheck` fails a run without a quiet `quiet` row and, with `--link`, one whose `link` row
is not a clean unload; the gate's smoke runs a link run's end in the emulator through engine/tests/psp/linkld, which
loads the build's PRX as `ld` does and sees its module go.

The rows are written in blocks (handed over at least once a second while rows wait), never by main: a thread of the
channel's own (`hl_writer`, priority 0x6F, below every runtime thread) appends each block main hands over, so the
link's latency never falls in a frame (lane CPUFRAME: main's own writes took it up to 18 ms in the frames they fell
in); each append's bytes and time are the `io` row after it, and at the run's end main stops the writer, then writes
the last rows itself. The writer appends only while the GE is idle: gpu tells main once the fence has returned and
before the vblank it waits for (`us_app_hooks_t idle`), and an append starts only while at least `HL_WRITE_ROOM_US`
are left before that vblank (lane CPUFRAME: on the PSP the link's USB transfers slowed the GE's draws they overlapped,
which raised the GE's per-site p99 the cost loop measures); a hand-over main is refused, every block still to be
written, has the oldest appended at once, counted as `hwlink_forced` in perf.txt. stdout carries one line per event
(boot, a session, a dump, a stop, the end): `tools/psp.sh logs --stream` shows them under PSPLink.

While a session plays main makes no file or link call at all (lane PERFIO): in a PSP session window the worst frames
were main's open of `dump.req` over PSPLink's host0, once a second, waiting behind the writer's appends. The writer does those errands (`engine/tests/us_test_hlwrite.h` `hl_errands`): it looks for `dump.req`,
makes a dump's picture and appends the recorder's text for `flash.log`, and puts the stdout lines main queues; main
writes `perf.txt` and `diag.txt` only at an end (a session's end record, the QUIT, the fatal path), before the writer
starts and after it stops. A dump holds its frame (ruling LR-299: the build keeps no picture of its own, whose memory
would come out of the cache pool): main waits in the frame's hook while the writer converts the frame buffer on screen,
which no list draws until main goes on, a few rows at a time into the rows' buffer the build always had, and appends
them, the GE perhaps drawing; at most `HL_DRAIN_US`, after which the picture is cut short. The hold's vblanks fall in
the next frame's row, so the judge leaves the dump's frame and the next out of every count and time
(`slicekit.hw.dump_held`: `frames`, the sites of `slicekit.windowcheck.sites`, tools/sitetimes.py's misses). The build checks it: `iowatch.c` wraps every firmware file call the build links (`-Wl,--wrap`; the
Makefile fails a link that leaves one unwrapped) and counts main's while a session plays, from app's PLAY to the
session's end record or the run's end (`engine/tests/us_test_iowatch.h`); perf.txt carries the count, the frame of the
first and the sites (`hwlink_main_io`, `hwlink_main_io_frame`, `hwlink_main_io_sites`), and `tools/slice.py hwcheck`
fails a run with any. The link (tools/psp.mk) says the pool the budget's figures leave the build and refuses one that
leaves fewer blocks than the planned pool the boot takes, which perf.txt's `pool_blocks` confirms on the run (ruling
LR-304: that check, not a cap on the build's static memory, keeps its pool the product's).

## Runs

- PSPLink: `tools/slice.py hw --eboot <build>/EBOOT.PBP --package PKG --out RUN --on-card ms0:/PSP/GAME/<folder>/`
  starts the opening from the title after a first boot and compares the op rows with `RUN/steps.jsonl` past every
  divergence (`slicekit.hw.compare`: aligned by unit, word and name with the host run's words, each divergence and each
  shift of the run's times listed with its site, the equal share). Lane HWRUN3 found why the r42 run stopped at its
  11th op: it started from the card's system record, whose seen flags held a frame yield and whose global flag took
  another branch; the run itself was the runtime's right answer to that state.
- The card alone: `tools/slice.py hw --stage <card title folder> ...` writes `pad.txt`; after the run from the XMB,
  `tools/psp.sh logs` fetches the folder and `tools/slice.py hw --channel <that folder> ...` compares it.
- Session windows (ruling LR-199): `tools/window.py hw` runs a list of sessions back to back, each a run of its own
  that starts its session directly (`session <root>` and its `var` lines, as tools/wholegame.py's host runs start every
  session of the whole game: test_play.c `hostrun ... plan`), plays it to its run's last op (`op n QUIT`) or, with no
  QUIT, to its end, whose system save done the title asks the session hook and the build writes its end as QUIT does.
  This entry runs the product's loop itself (us_app_run's boot, threads and frames) to start the session between two
  frames, after app's own start and before the next step; ui's title never shows (the session hook). Each run's op
  rows are compared with its host steps and its frames with the cost model's prices by site (`slicekit.windowcheck`).
- The gate: `make -C engine/tests/psp/perf OUT=<dir> PKG=<dir> smoke` (`smoke.sh`) runs the build in PPSSPPHeadless on
  a short scenario the product plays (`package.py`: T-HOSTRUN's `seen` scene, its New game the header's entry, the
  title back within seconds; ruling LR-142), files only, and checks the channel's own working (`tools/slice.py hwcheck`);
  then the same session started directly, whose op rows and frame dumps equal the New game run's (`tools/window.py
  same`).

The GE's and the CPU's times are given in display lines (the list's hand-over, the line and vblank at which the CPU
reached the fence, the fence's return, as the frame recorder's display facts have them): the CPU's is measured, and a
frame is the GE's where the fence returned more than a line after the CPU reached it (`slicekit.hw.ge_longer`). The flag
`HL_F_FENCE` (the fence's line moved) alone is a coin when the CPU is the longer side, because the line may move during
the fence's own calls (lane HITCHGE: the r38 run's three-sway frames, about 64 ms of CPU, carried it in half of them).
Each frame row also gives the wall time of the frame's phases (input, loader installs, VM step, fx, ui, draw: app.h
`us_app_phase_t`) and the main, loader and audio threads' run time since the row before (the kernel's run clocks), so a
CPU frame over the period is put to its work (`slicekit.hw.frames`: `cpu_over_by_phase`, `phase_us_max`, `run_us_max`).
