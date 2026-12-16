#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Build PPSSPPHeadless from the official PPSSPP repository into .tools/ppsspp/.
#
# Idempotent: a finished build is recorded in .tools/ppsspp/STAMP (tag + commit);
# re-running with the same tag and an existing binary does nothing. A different tag,
# a missing binary or --force rebuilds. The clone is shallow, submodules included.
#
# Result: .tools/ppsspp/PPSSPPHeadless (symlink to the built binary).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { uv run --locked --project "$ROOT/converter" python -I "$ROOT/tools/versions.py" get "$1"; }
TAG="${PPSSPP_TAG:-$(pin ppsspp.tag)}"   # tools/versions.toml: the release of the GUI app on this Mac
REPO_URL="$(pin ppsspp.repo)"
DEST="$ROOT/.tools/ppsspp"
SRC="$DEST/src"
BUILD="$DEST/build"
BIN_LINK="$DEST/PPSSPPHeadless"
STAMP="$DEST/STAMP"

force=0
[[ "${1:-}" == "--force" ]] && force=1

log() { printf '[build-ppsspp-headless] %s\n' "$*"; }

if [[ $force -eq 0 && -x "$BIN_LINK" && -f "$STAMP" ]] && grep -qx "tag=$TAG" "$STAMP"; then
    log "up to date: $(tr '\n' ' ' < "$STAMP")"
    exit 0
fi

command -v cmake >/dev/null || { log "cmake not found"; exit 1; }
command -v ninja >/dev/null || { log "ninja not found"; exit 1; }
command -v git   >/dev/null || { log "git not found"; exit 1; }

mkdir -p "$DEST"

# 1. Source: reuse a clone of the right tag, otherwise clone fresh.
have_tag=""
if [[ -d "$SRC/.git" ]]; then
    have_tag="$(git -C "$SRC" describe --tags --exact-match 2>/dev/null || true)"
fi
if [[ "$have_tag" != "$TAG" ]]; then
    log "cloning $REPO_URL @ $TAG (shallow, with submodules)"
    rm -rf "$SRC" "$BUILD"
    git clone --depth 1 --branch "$TAG" --recurse-submodules --shallow-submodules \
        --jobs 8 "$REPO_URL" "$SRC"
else
    log "source present at $TAG; syncing submodules"
    git -C "$SRC" submodule update --init --recursive --depth 1 --jobs 8
fi

# 2. Configure + build only the headless target.
# PPSSPP's file utilities define _POSIX_SOURCE (provenance.md PF-9), which on current macOS SDKs hides fseeko/ftello/
# ftruncate; _DARWIN_C_SOURCE restores the full Darwin namespace without patching sources.
extra_flags=""
if [[ "$(uname -s)" == "Darwin" ]]; then
    extra_flags="-D_DARWIN_C_SOURCE"
fi
log "configuring"
cmake -S "$SRC" -B "$BUILD" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_FLAGS="$extra_flags" \
    -DCMAKE_CXX_FLAGS="$extra_flags" \
    -DHEADLESS=ON \
    -DUSE_DISCORD=OFF \
    -DUSE_MINIUPNPC=OFF \
    -DUSE_SYSTEM_LIBPNG=OFF \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5

log "building PPSSPPHeadless"
ninja -C "$BUILD" PPSSPPHeadless

# 3. Locate the binary (plain executable or app bundle, depending on platform rules).
bin=""
for cand in "$BUILD/PPSSPPHeadless" \
            "$BUILD/PPSSPPHeadless.app/Contents/MacOS/PPSSPPHeadless"; do
    if [[ -x "$cand" && -f "$cand" ]]; then bin="$cand"; break; fi
done
if [[ -z "$bin" ]]; then
    bin="$(find "$BUILD" -type f -name PPSSPPHeadless -perm -u+x | head -n 1)"
fi
[[ -n "$bin" ]] || { log "build finished but PPSSPPHeadless binary not found"; exit 1; }

ln -sfn "$bin" "$BIN_LINK"
commit="$(git -C "$SRC" rev-parse HEAD)"
printf 'tag=%s\ncommit=%s\nbinary=%s\n' "$TAG" "$commit" "$bin" > "$STAMP"
log "done: $BIN_LINK -> $bin"
"$BIN_LINK" --help 2>&1 | head -n 3 || true
