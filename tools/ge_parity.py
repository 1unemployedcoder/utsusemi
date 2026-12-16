# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""GE stand-in regression check (CLAUDE.md, testing.md T-GE-PARITY): compares the readback CRC keys
(`*crc*`) of the PSP's Stage 0 bench result file with those of the gate's PPSSPPHeadless smoke run
of the same bench (software renderer, 1x), prints matching/total, and fails when a key of the
recorded baseline (spec/tests.toml check.T-GE-PARITY.matching) no longer matches, or when the
baseline's counts disagree with its list.

    ge_parity.py <PSP bench result file> <emulator bench result file> [--json]

--json prints one document {"ok", "violations": [{"rule", "path", "line", "message", "doc"}]}
(docs/design/agents.md section 3) instead of the text lines. Exit 0 clean, 1 failed, 2 usage.
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import results

ROOT = Path(__file__).resolve().parent.parent
SPEC = "spec/tests.toml"
DOC = "docs/design/testing.md#t-ge-parity"


def crcs(path: Path) -> dict[str, str]:
    return {e.key: e.value for e in results.load(path).entries if "crc" in e.key.lower()}


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    psp, emu = crcs(Path(args[0])), crcs(Path(args[1]))
    base = tomllib.loads((ROOT / SPEC).read_text(encoding="utf-8"))["check"]["T-GE-PARITY"]
    matching = sorted(k for k in psp if emu.get(k) == psp[k])
    bad = []
    if len(base["matching"]) != base["matching_count"] or len(psp) != base["total"]:
        bad.append(f"{SPEC} check.T-GE-PARITY: counts {base['matching_count']}/{base['total']} disagree")
    bad += [f"{k} no longer matches the PSP" for k in base["matching"] if k not in matching]
    if as_json:
        found = [{"rule": "T-GE-PARITY", "path": SPEC, "line": 0, "message": b, "doc": DOC} for b in bad]
        print(json.dumps({"ok": not bad, "violations": found}, sort_keys=True))
    else:
        print(f"ge_parity: {len(matching)}/{len(psp)} readback CRCs of the emulator equal the PSP's")
        for b in bad:
            print(f"{SPEC}: T-GE-PARITY {b} ({DOC})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
