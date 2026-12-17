#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Build the OpenBGI command-line tools (scn, bpc, dump, --extract) into .tools/openbgi/.
#
# OpenBGI (https://github.com/Cytlan/openbgi, GPL-2.0) is used as an external tool by the
# converter (external programs only, run through utsusemi.common.run; no OpenBGI code is copied
# into the repository).
# Pinned upstream commit: it reads this game's 1.647 dispatch table (the system programs, `scn --scan`),
# decompiles and round-trips every scenario file of the JP HD edition and EN Steam copies, and
# round-trips every system program (`bpc -R`). The galhack/Subahibi_iOS fork (based on the
# older upstream 901469b) adds a 1.647 engine profile for *running* the game; the tools this
# converter needs do not depend on it.
#
# The macOS build needs FreeType (static, built once by OpenBGI's `make freetype`); the tarball
# is fetched here from the first mirror that answers and checked against the SHA-256 in
# tools/versions.toml (the value OpenBGI's build expects). Movies are not needed by the tools
# (MOVIES=none).
#
# Idempotent: .tools/openbgi/STAMP records the commit and the SHA-256 of the binary this build
# wrote (`sha256.openbgi=`); an existing binary of that commit whose digest matches is kept.
# --force rebuilds. The converter runs the binary only when the stamp names the pinned commit and
# the binary has the recorded digest (utsusemi.common.run, INV-CONV-2).
#
# Result: .tools/openbgi/bin/openbgi
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { uv run --locked --project "$ROOT/converter" python -I "$ROOT/tools/versions.py" get "$1"; }
COMMIT="$(pin openbgi.commit)"   # tools/versions.toml
REPO_URL="$(pin openbgi.repo)"
FT_VERSION="$(pin freetype.version)"
FT_SHA256="$(pin freetype.sha256)"
FT_MIRRORS=(
    "https://download.savannah.gnu.org/releases/freetype/freetype-$FT_VERSION.tar.xz"
    "https://download-mirror.savannah.gnu.org/releases/freetype/freetype-$FT_VERSION.tar.xz"
    "https://downloads.sourceforge.net/project/freetype/freetype2/$FT_VERSION/freetype-$FT_VERSION.tar.xz"
)
DEST="$ROOT/.tools/openbgi"
SRC="$DEST/src"
BIN="$DEST/bin/openbgi"
STAMP="$DEST/STAMP"
FT_TARBALL="$DEST/freetype-$FT_VERSION.tar.xz"

force=0
[[ "${1:-}" == "--force" ]] && force=1

log() { printf '[build-openbgi] %s\n' "$*"; }

digest() { shasum -a 256 "$1" | cut -d' ' -f1; }
if [[ $force -eq 0 && -x "$BIN" && -f "$STAMP" ]] && grep -qx "commit=$COMMIT" "$STAMP" \
    && grep -qx "sha256.openbgi=$(digest "$BIN")" "$STAMP"; then
    log "up to date: $(tr '\n' ' ' < "$STAMP")"
    exit 0
fi

[[ "$(uname -s)" == "Darwin" ]] || { log "this script builds the macOS binary only"; exit 1; }
for tool in git make cc curl shasum python3; do
    command -v "$tool" >/dev/null || { log "$tool not found"; exit 1; }
done
case "$(uname -m)" in
    arm64) ARCH=arm64 ;;
    x86_64) ARCH=x86_64 ;;
    *) log "unsupported machine $(uname -m)"; exit 1 ;;
esac

mkdir -p "$DEST/bin"

# 1. Source at the pinned commit.
if [[ ! -d "$SRC/.git" ]]; then
    log "cloning $REPO_URL"
    rm -rf "$SRC"
    git clone --quiet "$REPO_URL" "$SRC"
fi
if [[ "$(git -C "$SRC" rev-parse HEAD)" != "$COMMIT" ]]; then
    git -C "$SRC" cat-file -e "$COMMIT^{commit}" 2>/dev/null || git -C "$SRC" fetch --quiet origin
    git -C "$SRC" checkout --quiet --detach "$COMMIT"
fi
[[ "$(git -C "$SRC" rev-parse HEAD)" == "$COMMIT" ]] || { log "checkout of $COMMIT failed"; exit 1; }
"$ROOT/tools/git-pristine.sh" "$SRC" || { log "the checkout is not exactly $COMMIT"; exit 1; }

# 2. FreeType tarball, checksum-verified.
if [[ ! -f "$FT_TARBALL" ]] || [[ "$(shasum -a 256 "$FT_TARBALL" | cut -d' ' -f1)" != "$FT_SHA256" ]]; then
    rm -f "$FT_TARBALL"
    for url in "${FT_MIRRORS[@]}"; do
        log "fetching $url"
        if curl -fsSL --max-time 120 -o "$FT_TARBALL.part" "$url" \
            && [[ "$(shasum -a 256 "$FT_TARBALL.part" | cut -d' ' -f1)" == "$FT_SHA256" ]]; then
            mv "$FT_TARBALL.part" "$FT_TARBALL"
            break
        fi
        rm -f "$FT_TARBALL.part"
    done
    [[ -f "$FT_TARBALL" ]] || { log "FreeType $FT_VERSION: no mirror delivered the expected tarball"; exit 1; }
fi

# 3. Build (the tools are part of the one program).
MAKE_ARGS=(PLATFORM=macos "ARCH=$ARCH" MACOS_CC=cc MOVIES=none VORBIS=stb "PKGCONF=python3 tools/pkgconfig.py")
if [[ ! -f "$SRC/deps/freetype/macos-$ARCH/lib/libfreetype.a" ]]; then
    log "building FreeType $FT_VERSION"
    make -C "$SRC" "${MAKE_ARGS[@]}" "FREETYPE_TARBALL=$FT_TARBALL" freetype > "$DEST/freetype.log" 2>&1 \
        || { tail -n 20 "$DEST/freetype.log"; log "FreeType build failed, see $DEST/freetype.log"; exit 1; }
fi
log "building OpenBGI @ ${COMMIT:0:12}"
make -C "$SRC" -j"$(sysctl -n hw.ncpu)" "${MAKE_ARGS[@]}" > "$DEST/build.log" 2>&1 \
    || { tail -n 30 "$DEST/build.log"; log "build failed, see $DEST/build.log"; exit 1; }

built="$SRC/bin/macos/openbgi-$ARCH"
[[ -x "$built" ]] || { log "$built missing after the build"; exit 1; }
cp "$built" "$BIN.tmp"
mv "$BIN.tmp" "$BIN"
version="$("$BIN" --version 2>&1 | head -n 1)"
printf 'commit=%s\nversion=%s\narch=%s\nsha256.openbgi=%s\n' "$COMMIT" "$version" "$ARCH" "$(digest "$BIN")" > "$STAMP"
log "done: $BIN ($version)"
