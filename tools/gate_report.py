# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The JSON document of `tools/check.sh --json` (docs/design/agents.md section 4): per step its name,
whether it passed, its seconds and its violations (the checkers' own --json documents, read from the
step's log; a failed step without one gets a single violation naming its log and the step's entry
in docs/design/testing.md).

    gate_report.py STEPS_TSV     STEPS_TSV: one line per step run, `name<TAB>status<TAB>seconds<TAB>log`
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

TESTING = "docs/design/testing.md"
# every step of tools/check.sh -> the test of docs/design/testing.md section 1 it runs
STEP_DOC = {
    "format": "t-fmt",
    "static": "t-static",
    "lint": "t-lint",
    "specs": "t-spec",
    "docs": "t-docs",
    "host-tests": "t-unit-c",
    "converter": "t-unit-py",
    "converter-ub": "t-unit-py",
    "tools": "t-lint-fix",
    "eboots": "t-bench",
    "analyze": "t-static",
    "sfo": "t-bench",
    "media": "t-bench",
    "av-media": "t-bench",
    "headless": "t-smoke",
    "tool-media": "t-bench",
    "smoke": "t-bench",
    "ge-parity": "t-ge-parity",
    "link": "t-link-guard",
}


def step_doc(name: str) -> str:
    return f"{TESTING}#{STEP_DOC[name]}"


def _violations(name: str, log: Path, ok: bool) -> list[dict[str, Any]]:
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    for line in reversed(text.strip().split("\n")):
        if line.startswith("{") and '"violations"' in line:
            try:
                found: list[dict[str, Any]] = json.loads(line)["violations"]
                return found
            except (json.JSONDecodeError, KeyError):
                break
    if ok:
        return []
    msg = "the step failed; its log says why"
    return [{"rule": "GATE", "path": str(log), "line": 0, "message": msg, "doc": step_doc(name)}]


def report(tsv: Path) -> dict[str, Any]:
    steps = []
    for line in tsv.read_text(encoding="utf-8").splitlines():
        name, status, seconds, log = line.split("\t")
        ok = status == "0"
        steps.append(
            {
                "name": name,
                "ok": ok,
                "seconds": round(float(seconds), 1),
                "violations": _violations(name, Path(log), ok),
            }
        )
    return {"ok": all(s["ok"] for s in steps) and bool(steps), "steps": steps}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    doc = report(Path(argv[0]))
    print(json.dumps(doc, sort_keys=True))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
