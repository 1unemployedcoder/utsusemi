#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The connected PSP (docs/design/agents.md section 7): status, deploy, verify, logs in USB mode or (deploy, logs with
# --port) over PSPLink, and through PSPLink shot, ps, mem, run, reset, exception, stop; every one with --json. The
# logic is tools/psp.py (S-2, with tools/pspkit); this wrapper runs it on the converter's interpreter and names the
# logs folder by today's date (psp3000-data/out/psp/<date>/ unless --out is given).
#   tools/psp.sh status|deploy|verify|logs [--volume DIR] [--build DIR] [--out DIR] [--json]
#   tools/psp.sh deploy|logs --port N [--build DIR] [--size-only|--dry-run] [--full] [--out DIR] [--json]
#   tools/psp.sh logs --stream [--seconds S] [--json]
#   tools/psp.sh shot --out FILE [--during-run] | ps | mem [--json]
#   tools/psp.sh run PROGRAM [--package PKG] [--pad FILE] [--follow] [--seconds S] [--json]
#   tools/psp.sh reset|exception [--elf ELF]|stop [--json]
# PSPLink's base port is --port, else UTSUSEMI_LINK_PORT, else usbhostfs_pc's 10000 (export UTSUSEMI_LINK_PORT=20000 when
# the live link runs there; the gate points it at its guard's ports: tools/linkguard.py, ruling LR-140).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
args=("$@")
if [[ "${1:-}" == "logs" && " $* " != *" --out "* ]]; then
    args+=(--out "$HOME/Projects/life/psp3000-data/out/psp/$(date +%Y-%m-%d)")
fi
exec uv run --locked --project "$root/converter" python -I "$root/tools/psp.py" "${args[@]}"
