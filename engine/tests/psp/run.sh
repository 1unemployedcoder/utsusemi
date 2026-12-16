#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Runs one engine test EBOOT (engine/tests/psp/<module>/) in PPSSPPHeadless's software renderer (ADR-0016) and
# checks its result file: the EBOOT must exit cleanly and write <name>.txt next to itself, whose first line is
# <name>.format=utsusemi-psptest/1 and which holds <name>.done=1, no <name>.panic line and no line ending in
# =fail; every key=value given after the timeout must be one of its lines. Each --file is copied beside the EBOOT
# first (a smoke's synthetic media). The one runner of the engine's module smokes (engine/tests/psp/<m>/).
#
#   engine/tests/psp/run.sh [--file <path>]... <EBOOT.PBP> <name> <work dir> [timeout s] [key=value ...]
#
# The run gets its own HOME, so the emulated Memory Stick is <work>/home/.ppsspp and the EBOOT sits at
# ms0:/PSP/GAME/utsusemi_<name>/; the owner's PPSSPP data is never touched.
set -euo pipefail

files=()
while [[ "${1:-}" == "--file" ]]; do
    files+=("$2")
    shift 2
done
eboot="$1"
name="$2"
work="$3"
timeout_s="${4:-60}"
shift 4 || shift $#
expects=("$@")

root="$(cd "$(dirname "$0")/../../.." && pwd)"
headless="$root/.tools/ppsspp/PPSSPPHeadless"
[[ -x "$headless" ]] || { echo "$name: $headless missing (run tools/build-ppsspp-headless.sh)"; exit 1; }

rm -rf "$work"
mkdir -p "$work"
work="$(cd "$work" && pwd)"  # PPSSPP needs absolute paths for HOME and the EBOOT
game="$work/home/.ppsspp/PSP/GAME/utsusemi_$name"
mkdir -p "$game"
cp "$eboot" "$game/EBOOT.PBP"
for f in ${files[@]+"${files[@]}"}; do
    cp "$f" "$game/"
done
log="$work/headless.log"

set +e
HOME="$work/home" "$headless" --graphics=software --timeout="$timeout_s" "$game/EBOOT.PBP" > "$log" 2>&1
rc=$?
set -e

res="$game/$name.txt"
fail() {
    echo "$name: FAIL: $*"
    echo "---- last lines of $log"
    tail -n 20 "$log"
    if [[ -s "$res" ]]; then
        echo "---- $res"
        cat "$res"
    fi
    exit 1
}

[[ $rc -eq 0 ]] || fail "PPSSPPHeadless exit code $rc"
if /usr/bin/grep -q '^TIMEOUT' "$log"; then fail "timed out after ${timeout_s}s"; fi
[[ -s "$res" ]] || fail "no result file $res"
[[ "$(head -n 1 "$res")" == "$name.format=utsusemi-psptest/1" ]] || fail "unexpected first line in $res"
if /usr/bin/grep -q "^$name\.panic=" "$res"; then fail "$(/usr/bin/grep "^$name\.panic=" "$res")"; fi
/usr/bin/grep -qx "$name.done=1" "$res" || fail "the EBOOT did not finish"
if /usr/bin/grep -q '=fail$' "$res"; then fail "$(/usr/bin/grep '=fail$' "$res" | tr '\n' ' ')"; fi
for e in ${expects[@]+"${expects[@]}"}; do
    /usr/bin/grep -qxF "$e" "$res" || fail "expected '$e', got '$(/usr/bin/grep -F "${e%%=*}=" "$res" | head -n 1)'"
done
echo "$name: ok, $(wc -l < "$res" | tr -d ' ') result lines, ${#expects[@]} expectations met"
