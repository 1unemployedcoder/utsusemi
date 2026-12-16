#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The public release (the owner's decisions of 2026-12-13 and 2026-12-17): a new git repository with one audited
# commit, outside this repository. The logic is tools/publish.py; this wrapper runs it on the converter's interpreter.
#   tools/publish.sh export --out DIR [--from worktree|REV] [--author "NAME <EMAIL>"] [--committer "NAME <EMAIL>"]
#                           [--terms FILE] [--dry-run] [--json]
#   tools/publish.sh audit --tree DIR [--terms FILE] [--json]
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
exec uv run --locked --project "$root/converter" python -I -B "$root/tools/publish.py" "$@"
