#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Setup from scratch (docs/design/agents.md section 6): check this machine against the pins of
# tools/versions.toml and converter/uv.lock, and with --install fetch what is missing. Idempotent; check
# mode installs nothing. The logic is tools/setup.py (S-2); this bootstrap only needs uv, which runs it
# on the converter's interpreter.
#   tools/setup.sh [--install] [--json]
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
install=0
for arg in "$@"; do
    [[ "$arg" == "--install" ]] && install=1
done
if ! command -v uv >/dev/null; then
    if [[ $install -eq 1 ]] && command -v brew >/dev/null; then
        brew install uv
    else
        echo '{"ok": false, "components": [{"name": "uv", "status": "missing", "have": "", "want": "tools/versions.toml [host] uv", "pinned_in": "tools/versions.toml", "fix": "brew install uv (or tools/setup.sh --install)"}]}'
        exit 1
    fi
fi
if [[ $install -eq 1 ]]; then
    (cd "$root/converter" && uv sync --locked)
fi
if [[ ! -x "$root/converter/.venv/bin/python" ]]; then
    echo '{"ok": false, "components": [{"name": "converter environment", "status": "missing", "have": "", "want": "converter/uv.lock", "pinned_in": "converter/uv.lock", "fix": "tools/setup.sh --install (uv sync --locked)"}]}'
    exit 1
fi
exec uv run --no-sync --project "$root/converter" python -I "$root/tools/setup.py" "$@"
