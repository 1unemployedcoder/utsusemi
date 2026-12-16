#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Build the reference player of Stage 1 into .tools/openbgi-player/: upstream OpenBGI
# (https://github.com/Cytlan/openbgi, GPL-2.0) at the commit tools/build-openbgi.sh pins, with the
# local patches of tools/patches/openbgi/ applied in file-name order (each says why), for this Mac:
#
#   bin/openbgi            the player: AppKit window, Metal picture, AudioToolbox sound, movies by
#                          the bundled FFmpeg. Run it with --overlay so nothing is written into the
#                          game's folder (`uv run utsusemi play` does that).
#   bin/openbgi-headless   the deterministic test host (upstream's `make headless`: no window, a
#                          clock of its own, frames and sound to files), used by `utsusemi trace`.
#
# Why upstream and not the galhack/Subahibi_iOS fork: the fork is OpenBGI v0.1 (901469b), which
# upstream's v1.0 rebuilt (no path to upstream's fixes); its Mac application is a Mac Catalyst
# Xcode project (this Mac has the Command Line Tools only); and it changes the game's behaviour
# (progress repair, chapter menu, skipped maker logo). What the fork learned about the 1.647
# executable that upstream lacks is in 0001, with credit.
#
# The headless host is a Linux target upstream; on macOS it builds from the same POSIX files as
# the macOS player (BGI_MACOS selects their macOS paths: machine, native, process, font, audio)
# without the AppKit/Metal files. Its movies use the macOS FFmpeg build (the same static
# libraries).
#
# FreeType comes from the tools build (built there once, checksum-pinned tarball); FFmpeg is
# fetched and checksum-checked at the version upstream's build pins (`make ffmpeg`), built once.
#
# Idempotent: .tools/openbgi-player/STAMP records the commit, the SHA-256 of every patch and of the
# two binaries this build wrote (`sha256.openbgi=`, `sha256.openbgi-headless=`); a build of the same
# inputs whose binaries still have those digests is kept. --force rebuilds. The converter runs a
# binary only when the stamp names the pinned commit and the binary has the recorded digest
# (utsusemi.common.run, INV-CONV-2).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS="$ROOT/.tools/openbgi"
DEST="$ROOT/.tools/openbgi-player"
SRC="$DEST/src"
PATCHES="$ROOT/tools/patches/openbgi"
STAMP="$DEST/STAMP"

force=0
[[ "${1:-}" == "--force" ]] && force=1
log() { printf '[build-openbgi-player] %s\n' "$*"; }

[[ "$(uname -s)" == "Darwin" ]] || { log "this script builds the macOS binaries only"; exit 1; }
case "$(uname -m)" in
    arm64) ARCH=arm64 ;;
    x86_64) ARCH=x86_64 ;;
    *) log "unsupported machine $(uname -m)"; exit 1 ;;
esac

# the pinned commit and FreeType: the tools build (also builds FreeType once)
"$ROOT/tools/build-openbgi.sh"
COMMIT="$(sed -n 's/^commit=//p' "$TOOLS/STAMP")"
[[ ${#COMMIT} -eq 40 ]] || { log "no commit in $TOOLS/STAMP"; exit 1; }
FT_LIB="$TOOLS/src/deps/freetype/macos-$ARCH"
[[ -f "$FT_LIB/lib/libfreetype.a" ]] || { log "$FT_LIB/lib/libfreetype.a missing (tools build incomplete)"; exit 1; }

shopt -s nullglob
patches=("$PATCHES"/*.patch)
shopt -u nullglob
[[ ${#patches[@]} -gt 0 ]] || { log "no patches in $PATCHES"; exit 1; }
want="commit=$COMMIT"$'\n'"arch=$ARCH"
for p in "${patches[@]}"; do
    want+=$'\n'"patch=$(basename "$p") $(shasum -a 256 "$p" | cut -d' ' -f1)"
done

digest() { shasum -a 256 "$1" | cut -d' ' -f1; }
if [[ $force -eq 0 && -x "$DEST/bin/openbgi" && -x "$DEST/bin/openbgi-headless" && -f "$STAMP" ]] \
    && [[ "$(sed '/^built=/d; /^sha256\./d' "$STAMP")" == "$want" ]] \
    && grep -qx "sha256.openbgi=$(digest "$DEST/bin/openbgi")" "$STAMP" \
    && grep -qx "sha256.openbgi-headless=$(digest "$DEST/bin/openbgi-headless")" "$STAMP"; then
    log "up to date: $COMMIT + ${#patches[@]} patches"
    exit 0
fi
for tool in git make cc python3 shasum; do
    command -v "$tool" >/dev/null || { log "$tool not found"; exit 1; }
done
mkdir -p "$DEST/bin"

# 1. Source: a clone of the tools' checkout (no network), reset to the commit, patched.
if [[ ! -d "$SRC/.git" ]]; then
    log "cloning $TOOLS/src"
    git clone --quiet --no-checkout "$TOOLS/src" "$SRC"
fi
git -C "$SRC" cat-file -e "$COMMIT^{commit}" 2>/dev/null || git -C "$SRC" fetch --quiet "$TOOLS/src"
git -C "$SRC" checkout --quiet --force --detach "$COMMIT"
git -C "$SRC" clean --quiet -fd    # untracked files of an earlier patch set; obj/ bin/ deps/ are ignored and stay
[[ "$(git -C "$SRC" rev-parse HEAD)" == "$COMMIT" ]] || { log "checkout of $COMMIT failed"; exit 1; }
"$ROOT/tools/git-pristine.sh" "$SRC" || { log "the checkout is not exactly $COMMIT before the patches"; exit 1; }
# --unidiff-zero: a hunk may end without trailing context where the upstream lines after it name a game file
# (G-DATA-2: no game name in the repository, the patches included); its leading context still places it
for p in "${patches[@]}"; do
    git -C "$SRC" apply --unidiff-zero --check "$p" || { log "$(basename "$p") does not apply to $COMMIT"; exit 1; }
    git -C "$SRC" apply --unidiff-zero "$p"
    log "applied $(basename "$p")"
done

# 2. Dependencies: FreeType (copied), FFmpeg (built once by upstream's `make ffmpeg`).
mkdir -p "$SRC/deps/freetype"
[[ -f "$SRC/deps/freetype/macos-$ARCH/lib/libfreetype.a" ]] || cp -R "$FT_LIB" "$SRC/deps/freetype/"
PKGCONF="python3 tools/pkgconfig.py"
MAC=(PLATFORM=macos "ARCH=$ARCH" MACOS_CC=cc MOVIES=bundled VORBIS=stb "PKGCONF=$PKGCONF")
if [[ ! -f "$SRC/deps/ffmpeg/macos-$ARCH/lib/libavcodec.a" ]]; then
    log "building FFmpeg (once)"
    make -C "$SRC" "${MAC[@]}" ffmpeg > "$DEST/ffmpeg.log" 2>&1 \
        || { tail -n 30 "$DEST/ffmpeg.log"; log "FFmpeg build failed, see $DEST/ffmpeg.log"; exit 1; }
fi

# 3. The player (macOS) and the headless host. Both must build without a warning; the only
# exception is Apple ld's note that -lm is named twice (FFmpeg's pkg-config libraries and the
# Makefile's own -lm), silenced by its own switch rather than filtered.
jobs="$(sysctl -n hw.ncpu)"
NODUP="-Wl,-no_warn_duplicate_libraries"
log "building the player @ ${COMMIT:0:12}"
LDFLAGS="$NODUP" make -C "$SRC" -j"$jobs" "${MAC[@]}" > "$DEST/build-macos.log" 2>&1 \
    || { tail -n 30 "$DEST/build-macos.log"; log "player build failed, see $DEST/build-macos.log"; exit 1; }
log "building the headless host"
FT="$SRC/deps/freetype/macos-$ARCH"
CFLAGS="-D_DARWIN_C_SOURCE -DBGI_MACOS" \
LDFLAGS="$NODUP -L$FT/lib -framework AudioToolbox -framework CoreFoundation -framework CoreText -framework CoreGraphics -framework ApplicationServices -framework CoreVideo -framework CoreMedia -framework VideoToolbox -framework Security" \
    make -C "$SRC" -j"$jobs" PLATFORM=headless "ARCH=$ARCH" CC=cc MOVIES=bundled VORBIS=stb "PKGCONF=$PKGCONF" \
        "FFMPEG_PREFIX=deps/ffmpeg/macos-$ARCH" "PKG_CONFIG=env PKG_CONFIG_PATH=$FT/lib/pkgconfig $PKGCONF" \
        > "$DEST/build-headless.log" 2>&1 \
    || { tail -n 30 "$DEST/build-headless.log"; log "headless build failed, see $DEST/build-headless.log"; exit 1; }
if /usr/bin/grep -n 'warning' "$DEST/build-macos.log" "$DEST/build-headless.log" | head -n 20 | /usr/bin/grep .; then
    log "the builds are not warning-free (see above)"
    exit 1
fi

for pair in "macos/openbgi-$ARCH:openbgi" "linux/openbgi-headless-$ARCH:openbgi-headless"; do
    built="$SRC/bin/${pair%%:*}"
    [[ -x "$built" ]] || { log "$built missing after the build"; exit 1; }
    cp "$built" "$DEST/bin/${pair#*:}.tmp"
    mv "$DEST/bin/${pair#*:}.tmp" "$DEST/bin/${pair#*:}"
done
printf '%s\nsha256.openbgi=%s\nsha256.openbgi-headless=%s\nbuilt=%s\n' "$want" "$(digest "$DEST/bin/openbgi")" \
    "$(digest "$DEST/bin/openbgi-headless")" "$("$DEST/bin/openbgi" --version 2>&1 | head -n 1)" > "$STAMP"
log "done: $DEST/bin/openbgi, $DEST/bin/openbgi-headless (${#patches[@]} patches)"
