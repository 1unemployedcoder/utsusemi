#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Build PSPLink's PSP side (psplinkusb, BSD-3-Clause) with the pinned PSPDEV into .tools/psplinkusb/ and stage its
# card folder (docs/design/agents.md section 7): the shell tools/psp.sh drives the PSP through over USB. The host
# side (pspsh, usbhostfs_pc) comes with the PSPDEV release, built from the same commit (tools/versions.toml
# [psplinkusb]).
#
# Idempotent: .tools/psplinkusb/STAMP records the commit and the SHA-256 of every staged file; a stamp of the
# pinned commit whose files still have those digests is kept. --force rebuilds. The source is fetched at the pinned
# commit only (a shallow fetch of that one commit) and checked pristine; the build runs in a copy of it
# (.tools/psplinkusb/build), so the checkout never holds an object file.
#
# Result: .tools/psplinkusb/card/PSP/GAME/PSPLINK/ (EBOOT.PBP, psplink.prx, usbhostfs.prx, usbgdb.prx,
# psplink_user.prx, psplink.ini, LICENSE), copied to --card DIR (default: the owner's data folder,
# psp3000-data/out/psp/psplink-card, outside the repository), the folder the owner copies to the card's root.
#
#   tools/build-psplink.sh [--force] [--card DIR]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { uv run --locked --project "$ROOT/converter" python -I "$ROOT/tools/versions.py" get "$1"; }
COMMIT="$(pin psplinkusb.commit)"   # tools/versions.toml
REPO_URL="$(pin psplinkusb.repo)"
PSPDEV="${PSPDEV:-$HOME/pspdev}"
DEST="$ROOT/.tools/psplinkusb"
SRC="$DEST/src"
BUILD="$DEST/build"
CARD="$DEST/card/PSP/GAME/PSPLINK"
STAMP="$DEST/STAMP"
OUT_CARD="$HOME/Projects/life/psp3000-data/out/psp/psplink-card"
# the release set of the upstream Makefile.psp `release` target: the loader EBOOT, the shell, the USB host file
# system, the debugger stub, the user-mode helper, the configuration
FILES=(bootstrap/EBOOT.PBP psplink/psplink.prx usbhostfs/usbhostfs.prx usbgdb/usbgdb.prx
    psplink_user/psplink_user.prx psplink/psplink.ini LICENSE)

force=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --force) force=1; shift ;;
        --card) OUT_CARD="$2"; shift 2 ;;
        *) echo "usage: tools/build-psplink.sh [--force] [--card DIR]" >&2; exit 2 ;;
    esac
done
case "$OUT_CARD" in
    "$ROOT"|"$ROOT"/*) echo "build-psplink: --card must lie outside the repository" >&2; exit 2 ;;
esac

log() { printf '[build-psplink] %s\n' "$*"; }
digest() { shasum -a 256 "$1" | cut -d' ' -f1; }

stamped() {
    [[ -f "$STAMP" ]] && grep -qx "commit=$COMMIT" "$STAMP" || return 1
    local f
    for f in "${FILES[@]}"; do
        [[ -f "$CARD/${f##*/}" ]] && grep -qx "sha256.${f##*/}=$(digest "$CARD/${f##*/}")" "$STAMP" || return 1
    done
}

stage_out() {
    mkdir -p "$OUT_CARD/PSP/GAME"
    rm -rf "$OUT_CARD/PSP/GAME/PSPLINK"
    cp -R "$CARD" "$OUT_CARD/PSP/GAME/PSPLINK"
    log "card folder: $OUT_CARD/PSP/GAME/PSPLINK (copy PSP/GAME/PSPLINK to the card's root)"
}

if [[ $force -eq 0 ]] && stamped; then
    log "up to date: commit=$COMMIT"
    stage_out
    exit 0
fi

for tool in git gmake shasum; do
    command -v "$tool" >/dev/null || { log "$tool not found"; exit 1; }
done
[[ -x "$PSPDEV/bin/psp-gcc" && -x "$PSPDEV/bin/psp-config" ]] || { log "PSPDEV not found at $PSPDEV"; exit 1; }

# 1. Source: the pinned commit alone, pristine.
if [[ ! -d "$SRC/.git" ]]; then
    rm -rf "$SRC"
    git init --quiet "$SRC"
    git -C "$SRC" remote add origin "$REPO_URL"
fi
if [[ "$(git -C "$SRC" rev-parse -q --verify HEAD 2>/dev/null || true)" != "$COMMIT" ]]; then
    log "fetching $REPO_URL @ ${COMMIT:0:12}"
    git -C "$SRC" fetch --quiet --depth 1 origin "$COMMIT"
    git -C "$SRC" checkout --quiet --detach FETCH_HEAD
fi
[[ "$(git -C "$SRC" rev-parse HEAD)" == "$COMMIT" ]] || { log "checkout of $COMMIT failed"; exit 1; }
"$ROOT/tools/git-pristine.sh" "$SRC" || { log "the checkout is not exactly $COMMIT"; exit 1; }

# 2. Build the PSP side in a copy of the tree, with the pinned toolchain first on PATH.
rm -rf "$BUILD"
mkdir -p "$BUILD"
git -C "$SRC" archive HEAD | tar -x -C "$BUILD"
log "building the PSP side with $PSPDEV"
export PSPDEV
PATH="$PSPDEV/bin:$PATH" gmake -C "$BUILD" -f Makefile.psp all > "$DEST/build.log" 2>&1 \
    || { tail -n 30 "$DEST/build.log"; log "build failed, see $DEST/build.log"; exit 1; }
# the loader's EBOOT (upstream's `release` rule of bootstrap/Makefile: PARAM.SFO with MEMSIZE=1, then pack-pbp)
[[ -s "$BUILD/bootstrap/EBOOT.PBP" ]] || { log "bootstrap/EBOOT.PBP missing after the build"; exit 1; }

# 3. Stage the card folder and stamp it.
rm -rf "$DEST/card"
mkdir -p "$CARD"
{
    printf 'commit=%s\n' "$COMMIT"
    for f in "${FILES[@]}"; do
        [[ -s "$BUILD/$f" ]] || { log "$f missing after the build"; exit 1; }
        cp "$BUILD/$f" "$CARD/${f##*/}"
        printf 'sha256.%s=%s\n' "${f##*/}" "$(digest "$CARD/${f##*/}")"
    done
} > "$STAMP.tmp"
mv "$STAMP.tmp" "$STAMP"
log "built: $CARD"
stage_out
