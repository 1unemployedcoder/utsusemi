#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Builds one card folder: <dest>/<dir>/EBOOT.PBP plus the media files that EBOOT reads
# (<dest>/<dir>/media/). Used by `make` (build/deploy/PSP/GAME) and by the gate's smoke runs,
# so the emulator sees exactly what the card gets.
#
#   tools/stage.sh <EBOOT.PBP> <dir> <media dir> <dest>
set -euo pipefail

eboot="$1"
dir="$2"
media="$3"
dest="$4"

case "$dir" in
    subahibi_bench|subahibi_mem1) files=() ;;
    subahibi_audio) files=(params.txt loop.mp3 loop_marker.raw mp3loop.mp3 bgm_a.mp3 bgm_b.mp3
                           voice.vag se_click.vag se_chirp.vag sasloop.vag) ;;
    subahibi_vpsmf) files=(params.txt mov30.pmf mov25.pmf mov30.mp3 mov25.mp3) ;;
    subahibi_vnal) files=(params.txt mov30.nal mov25.nal mov30.mp3 mov25.mp3) ;;
    subahibi_sys) files=(params.txt bgm_a.mp3) ;;
    subahibi_check2) files=(params.txt bgm_a.mp3 bgm_b.mp3 loop.mp3 mp3loop.mp3
                            mov30.pmf mov25.pmf mov30.mp3 mov25.mp3) ;;
    *) echo "stage: unknown card folder $dir"; exit 1 ;;
esac

out="$dest/$dir"
rm -rf "$out"
mkdir -p "$out"
cp -X "$eboot" "$out/EBOOT.PBP"
if [[ ${#files[@]} -gt 0 ]]; then
    mkdir -p "$out/media"
    for f in "${files[@]}"; do
        [[ -s "$media/$f" ]] || { echo "stage: $media/$f missing (run tools/gen_media.py)"; exit 1; }
        cp -X "$media/$f" "$out/media/$f"
    done
fi
