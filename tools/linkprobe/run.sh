#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Runs the link probe in PPSSPPHeadless (software renderer) and checks its result file: it must
# exit cleanly and write linkprobe.txt with every newlib check passing (ADR-0089).
#
#   tools/linkprobe/run.sh <EBOOT.PBP> <work dir> [timeout s]
#
# The run gets its own HOME, so the emulated Memory Stick is <work>/home/.ppsspp and the EBOOT
# sits at ms0:/PSP/GAME/utsusemi_linkprobe/; the owner's PPSSPP data is never touched.
set -euo pipefail

eboot="$1"
work="$2"
timeout_s="${3:-60}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
headless="$root/.tools/ppsspp/PPSSPPHeadless"
[[ -x "$headless" ]] || { echo "linkprobe: $headless missing (run tools/build-ppsspp-headless.sh)"; exit 1; }

rm -rf "$work"
mkdir -p "$work"
work="$(cd "$work" && pwd)"
game="$work/home/.ppsspp/PSP/GAME/utsusemi_linkprobe"
mkdir -p "$game"
cp "$eboot" "$game/EBOOT.PBP"
log="$work/headless.log"

set +e
HOME="$work/home" "$headless" --graphics=software --timeout="$timeout_s" "$game/EBOOT.PBP" > "$log" 2>&1
rc=$?
set -e

fail() {
    echo "linkprobe: FAIL: $*"
    echo "---- last lines of $log"
    tail -n 20 "$log"
    exit 1
}

[[ $rc -eq 0 ]] || fail "PPSSPPHeadless exit code $rc"
if /usr/bin/grep -q '^TIMEOUT' "$log"; then fail "timed out after ${timeout_s}s"; fi
res="$game/linkprobe.txt"
[[ -s "$res" ]] || fail "no result file $res"
[[ "$(head -n 1 "$res")" == "probe.format=utsusemi-linkprobe/1" ]] || fail "unexpected first line in $res"
for key in probe.format_functions probe.string_functions probe.stdio_file; do
    /usr/bin/grep -qx "$key=pass" "$res" || fail "$(/usr/bin/grep "^$key=" "$res" || echo "$key missing")"
done
/usr/bin/grep -qx 'probe.done=1' "$res" || fail "the probe did not finish"
if /usr/bin/grep -q '=fail$' "$res"; then fail "$(/usr/bin/grep '=fail$' "$res")"; fi
[[ ! -e "$game/linkprobe.tmp" ]] || fail "the probe's temporary file was not deleted"
echo "linkprobe: ok, $(wc -l < "$res" | tr -d ' ') result lines, newlib formatting, strings and stdio pass"
