#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Exit 0 when the git checkout DIR is exactly its commit: no unstaged change, no staged change and no
# untracked file (`git status --porcelain -uall` prints nothing; ignored files - build outputs - are
# allowed). Otherwise print the count and exit 1. The OpenBGI build scripts run it before they build, so
# a binary whose stamp names the pinned commit was built from that commit (and the patches) only.
#
#   tools/git-pristine.sh DIR
set -euo pipefail

[[ $# -eq 1 && -d "$1" ]] || { echo "usage: tools/git-pristine.sh DIR" >&2; exit 2; }
changes="$(git -C "$1" status --porcelain -uall)"
if [[ -n "$changes" ]]; then
    echo "$1: $(printf '%s\n' "$changes" | wc -l | tr -d ' ') local changes (staged, unstaged or untracked); refusing to build" >&2
    exit 1
fi
