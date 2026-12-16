#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The frame-counter build's debug channel in PPSSPPHeadless (README.md beside this script; the gate's smoke step): the
# build staged as on the card, files only (no PSPLink), with the synthetic package's pack files, a pad script and a
# dump request beside it, then the channel's folder checked (tools/slice.py hwcheck): the script's first boot (the
# system row's 0), its CONFIRM on the title starts a session and its L turns auto mode on, a frame row for every frame
# to the script's QUIT, the run's exit through app's exit path (the `quiet` row, INV-SYS-10), the op rows, the
# requested dump (frame 0), two at the session's ops and one on the title's 40th frame once the session has ended, as
# whole BMPs, the request consumed, no bad line, no dropped row. Then the same session started directly (the pad's
# `session <root>`, the header's entry: ruling LR-199's session windows) on a fresh card: its start row, its end written
# once the session has ended (no QUIT in its script), and its op rows and the dumps at the same ops equal to the New
# game run's (tools/window.py same). Then, with LINKLD (PSPLink's `ld` in the emulator, engine/tests/psp/linkld), the
# same session as a link run whose QUIT comes while it plays (the PSP's skip window of ruling LR-256): the build's PRX
# loaded and started with the package's folder as `ld` starts it, its exit path, its giving back (the `link` row) and
# its module's unload, which the loader sees gone (ruling LR-257).
#
#   engine/tests/psp/perf/smoke.sh <EBOOT.PBP> <package dir> <work dir> [timeout s] [LINKLD EBOOT.PBP]
set -euo pipefail

eboot="$1"
pkg="$2"
work="$3"
timeout_s="${4:-180}"
linkld="${5:-}"
root="$(cd "$(dirname "$0")/../../../.." && pwd)"
headless="$root/.tools/ppsspp/PPSSPPHeadless"
[[ -x "$headless" ]] || { echo "perf smoke: $headless missing (run tools/build-ppsspp-headless.sh)"; exit 1; }

rm -rf "$work"
mkdir -p "$work"
work="$(cd "$work" && pwd)"
py() { uv run --locked --project "$root/converter" python -I -B "$@"; }
entry="$(py -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from slicekit import package
print(package.directory(Path(sys.argv[2])).header.entry)' "$root/tools" "$pkg")"

# run <name> <pad script> [link]: the build on a fresh card of its own under $work/<name>; its game folder in $game;
# with `link`, PSPLink's `ld` in the emulator as the EBOOT and the build's PRX as the program it loads
run() {
    game="$work/$1/home/.ppsspp/PSP/GAME/utsusemi_perf"
    mkdir -p "$game"
    if [[ "${3:-}" == link ]]; then
        cp "$linkld" "$game/EBOOT.PBP"
        cp "$(dirname "$eboot")/perf.prx" "$game/program.prx"
    else
        cp "$eboot" "$game/EBOOT.PBP"
    fi
    cp "$pkg"/*.usp "$game/"
    printf '%s' "$2" > "$game/pad.txt"
    set +e
    HOME="$work/$1/home" "$headless" --graphics=software --timeout="$timeout_s" "$game/EBOOT.PBP" \
        > "$work/$1/headless.log" 2>&1
    rc=$?
    set -e
    if [[ $rc -ne 0 ]] || /usr/bin/grep -q '^TIMEOUT' "$work/$1/headless.log"; then
        echo "perf smoke: PPSSPPHeadless exit $rc ($1)"; tail -n 20 "$work/$1/headless.log"; exit 1
    fi
}

# New game, auto mode, the waits answered, dumps at two of the session's ops and on the title once the session has
# ended, the end: package.py's scenario plays from about frame 60 to 140 in the emulator, its title dump 40 frames on;
# QUIT leaves twice that
title_game="$work/title/home/.ppsspp/PSP/GAME/utsusemi_perf"
mkdir -p "$title_game"
: > "$title_game/dump.req"
run title 'utsusemi-pad/1
boot first
title 30 CONFIRM
session 0 L
wait 0 CONFIRM
op 4 DUMP
op 12 DUMP
title 40 DUMP
frame 360 QUIT
'
py "$root/tools/slice.py" hwcheck --channel "$game" --presses 2 --dumps 4 --json

# the same session started directly; its end is the session hook's once the session has ended
run direct "utsusemi-pad/1
boot first
session $entry
session 0 L
wait 0 CONFIRM
op 4 DUMP
op 12 DUMP
"
py "$root/tools/slice.py" hwcheck --channel "$game" --presses 1 --dumps 2 --direct "$entry" --json
py "$root/tools/window.py" same --a "$title_game" --b "$game" --json

# the same session as a link run, QUIT while it plays: the exit path, everything given back, the module unloaded
if [[ -n "$linkld" ]]; then
    run link "utsusemi-pad/1
boot first
session $entry
session 0 L
wait 0 CONFIRM
op 8 QUIT
" link
    py "$root/tools/slice.py" hwcheck --channel "$game" --presses 1 --dumps 0 --direct "$entry" --link --json
    /usr/bin/grep -qx 'gone=1' "$game/linkld.txt" || {
        echo "perf smoke: the link run's module did not unload"; cat "$game/linkld.txt" 2>/dev/null; exit 1
    }
fi
