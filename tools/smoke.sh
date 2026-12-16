#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Runs one Stage 0 EBOOT in PPSSPPHeadless in smoke mode and checks that it finished,
# exited cleanly and wrote its result file.
#
#   tools/smoke.sh <card folder | EBOOT.PBP> <game dir name> <work dir> [timeout s] [key=value ...]
#
# A card folder (tools/stage.sh) is copied whole, media included. The run gets its own
# HOME, so PPSSPP's memory stick (~/.ppsspp) is <work>/home/.ppsspp and the EBOOT sits at
# ms0:/PSP/GAME/<game dir name>/ exactly as on the card; the owner's real PPSSPP data is
# never touched. A smoke.txt marker next to the EBOOT selects reduced sizes and skips the
# interactive steps (each skip is recorded with its reason). Every key=value given after
# the timeout must appear as a line of the result file: checks the emulator can honestly
# make (our muxer, decoders, mixer, save round trip), not hardware facts. The watchdog must be
# armed and must not have fired.
set -euo pipefail

src="$1"
name="$2"
work="$3"
timeout_s="${4:-600}"
shift 4 || shift $#
expects=("$@")

root="$(cd "$(dirname "$0")/.." && pwd)"
headless="$root/.tools/ppsspp/PPSSPPHeadless"
[[ -x "$headless" ]] || { echo "smoke: $headless missing (run tools/build-ppsspp-headless.sh)"; exit 1; }

rm -rf "$work"
mkdir -p "$work"
work="$(cd "$work" && pwd)"  # PPSSPP needs absolute paths for HOME and the EBOOT
game="$work/home/.ppsspp/PSP/GAME/$name"
mkdir -p "$game"
if [[ -d "$src" ]]; then
    cp -R "$src/." "$game/"
else
    cp "$src" "$game/EBOOT.PBP"
fi
echo "smoke" > "$game/smoke.txt"
log="$work/headless.log"

start=$(date +%s)
set +e
HOME="$work/home" "$headless" --graphics=software --timeout="$timeout_s" "$game/EBOOT.PBP" > "$log" 2>&1
rc=$?
set -e
elapsed=$(( $(date +%s) - start ))

fail() {
    echo "smoke[$name]: FAIL: $*"
    echo "---- last lines of $log"
    tail -n 30 "$log"
    exit 1
}

[[ $rc -eq 0 ]] || fail "PPSSPPHeadless exit code $rc"
if /usr/bin/grep -q '^TIMEOUT' "$log"; then fail "timed out after ${timeout_s}s"; fi
shopt -s nullglob
results=("$game"/results/*.txt)
[[ ${#results[@]} -eq 1 ]] || fail "expected one result file in $game/results, found ${#results[@]}"
res="${results[0]}"
/usr/bin/grep -qx 'bench.done=1' "$res" || fail "result file lacks bench.done=1 (did not finish)"
/usr/bin/grep -qx 'bench.aborted=0' "$res" || fail "run was aborted"
/usr/bin/grep -qx 'env.smoke=1' "$res" || fail "smoke mode was not detected"
if /usr/bin/grep -q '^bench.error=' "$res"; then fail "$(/usr/bin/grep '^bench.error=' "$res")"; fi
if /usr/bin/grep -q '^bench.result_buffer_overflow=' "$res"; then fail "result buffer overflow"; fi
/usr/bin/grep -qx 'watchdog.armed=1' "$res" || fail "the watchdog was not armed"
if /usr/bin/grep -q '^watchdog.fired=' "$res"; then fail "the watchdog fired: $(/usr/bin/grep '^watchdog.stage=' "$res")"; fi
[[ ! -e "$game/mstest.bin" ]] || fail "Memory Stick test file was not deleted"
[[ ! -e "$game/sleeptest.bin" ]] || fail "sleep test file was not deleted"
for e in ${expects[@]+"${expects[@]}"}; do
    /usr/bin/grep -qxF "$e" "$res" || fail "expected '$e', got '$(/usr/bin/grep -F "${e%%=*}=" "$res" | head -n 1)'"
done

lines=$(wc -l < "$res" | tr -d ' ')
verdicts=$(/usr/bin/grep -cE '=(pass|fail)$' "$res" || true)
fails=$(/usr/bin/grep -cE '=fail$' "$res" || true)
skips=$(/usr/bin/grep -cE '=skipped' "$res" || true)
echo "smoke[$name]: ok in ${elapsed}s, $lines result lines, $verdicts verdicts ($fails fail in the emulator; not hardware results), $skips skipped, ${#expects[@]} expectations met"
echo "smoke[$name]: result file $res"
