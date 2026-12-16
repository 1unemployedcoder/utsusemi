#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The fast package (brief 425, lane LOOP; ruling LR-185): one conversion through the converter's cache, the opening's
# timeline, host run and PPSSPP smoke, and the card tree for `tools/psp.sh deploy --port N --build OUT/tree`, on a
# data-check's inputs when they are what this tree would write (their stamp, DATA_OUT/inputs.json). The logic is
# tools/package.py (S-2); this wrapper runs it on the converter's interpreter.
#   tools/package.sh run --inputs DATA_OUT --out OUT --game JP --en-game EN [--cache DIR] [--measured FILE] [--json]
#   tools/package.sh inputs --data DATA_OUT (--check | --write [--commit SHA]) [--json]
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
exec uv run --locked --project "$root/converter" python -I -B "$root/tools/package.py" "$@"
