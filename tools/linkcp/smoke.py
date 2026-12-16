# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The copier (tools/linkcp/main.c) as an EBOOT in PPSSPPHeadless, the gate's smoke step: its job beside it on the
emulated Memory Stick (its own HOME under WORK: the owner's PPSSPP data is never touched), synthetic files only. The
job: a copy of several blocks and a tail not a multiple of four (the pump's slots wrap, the CRC's byte loop runs), an
empty file, a copy over a longer file (it truncates), a patch of a file's first bytes (nothing else of it changes, its
size stays), a missing source and a patch of a missing destination (each its own status, the job going on). Checked:
the result file by pspkit.linkcp's parser (each status, the bytes, the size and CRC-32 read back against the file the
emulated card then holds and against what it must hold) and the card's files themselves. One line per violation;
exit 0 clean, 1 a violation.

    smoke.py EBOOT WORK [TIMEOUT_S]"""

from __future__ import annotations

import random
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pspkit import linkcp, ops

ROOT = Path(__file__).resolve().parents[2]
HEADLESS = ROOT / ".tools" / "ppsspp" / "PPSSPPHeadless"
TITLE = "utsusemi_linkcp"
BLOCK = 1 << 20  # main.c BLOCK
RULE = "LINKCP-SMOKE"


def payload(n: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(n)


def stage(game: Path) -> tuple[list[linkcp.Item], dict[str, tuple[str, bytes | None, int]]]:
    """The emulated card's folder and the job; per destination what it must hold after it (status, bytes, the bytes
    an item writes)."""
    files = {
        "src/big.bin": payload(3 * BLOCK + 12_345, 1),
        "src/empty.bin": b"",
        "src/small.bin": payload(1000, 2),
        "src/head.bin": payload(64, 3),
        "dst/old.bin": payload(5 * BLOCK, 4),  # copied over by small.bin
        "dst/pack.bin": payload(2 * BLOCK + 3, 5),  # patched by head.bin
    }
    for rel, data in files.items():
        (game / rel).parent.mkdir(parents=True, exist_ok=True)
        (game / rel).write_bytes(data)
    ms = f"ms0:/PSP/GAME/{TITLE}"
    head, pack = files["src/head.bin"], files["dst/pack.bin"]
    want: dict[str, tuple[str, bytes | None, int]] = {
        "dst/big.bin": ("ok", files["src/big.bin"], len(files["src/big.bin"])),
        "dst/empty.bin": ("ok", b"", 0),
        "dst/old.bin": ("ok", files["src/small.bin"], 1000),
        "dst/pack.bin": ("ok", head + pack[len(head) :], len(head)),
        "dst/missing.bin": ("open-src:", None, 0),
        "dst/nothere.bin": ("open-dst:", None, 0),
    }
    srcs = ["src/big.bin", "src/empty.bin", "src/small.bin", "src/head.bin", "src/missing.bin", "src/head.bin"]
    ops = ["copy", "copy", "copy", "patch", "copy", "patch"]
    items = [linkcp.Item(op, f"{ms}/{s}", f"{ms}/{d}") for op, s, d in zip(ops, srcs, want, strict=True)]
    (game / "linkcp-job.txt").write_text(linkcp.job(items, True), encoding="utf-8")
    return items, want


def check(game: Path, items: list[linkcp.Item], want: dict[str, tuple[str, bytes | None, int]]) -> list[str]:
    result = game / "linkcp-result.txt"
    if not result.is_file():
        return ["no result file (the copier did not run its job)"]
    try:
        done = linkcp.parse(result.read_text(encoding="utf-8"), len(items))
    except ops.OpsError as exc:
        return [str(exc)]
    bad = []
    for (rel, (status, data, nbytes)), x, d in zip(want.items(), items, done, strict=True):
        card = game / rel
        if d is None:
            bad.append(f"{rel}: no result line")
            continue
        if not d.status.startswith(status) or (status == "ok") != (d.status == "ok"):
            bad.append(f"{rel}: status {d.status}, not {status}")
        if data is None:
            if card.exists():
                bad.append(f"{rel}: written though its item failed")
            continue
        held = card.read_bytes() if card.is_file() else None
        if held is None:
            bad.append(f"{rel}: not on the card")
        elif len(held) != len(data):
            bad.append(f"{rel}: the card holds {len(held)} bytes, not the {len(data)} due")
        elif held != data:
            at = next(i for i, (a, b) in enumerate(zip(held, data, strict=True)) if a != b)
            bad.append(f"{rel}: the card's bytes differ from those due from offset {at}")
        covered = data if x.op == "copy" else data[:nbytes]
        if d.nbytes != nbytes or d.size != len(data) or d.crc != f"{zlib.crc32(covered):08x}":
            bad.append(f"{rel}: read back {d.nbytes} bytes, size {d.size}, crc {d.crc}: not the card's own")
    return bad


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__.splitlines()[-1].strip(), file=sys.stderr)
        return 2
    eboot, work = Path(argv[0]), Path(argv[1])
    timeout = int(argv[2]) if len(argv) == 3 else 120
    shutil.rmtree(work, ignore_errors=True)
    game = work / "home" / ".ppsspp" / "PSP" / "GAME" / TITLE
    game.mkdir(parents=True)
    shutil.copyfile(eboot, game / "EBOOT.PBP")
    items, want = stage(game)
    cmd = [str(HEADLESS), "--graphics=software", f"--timeout={timeout}", str(game / "EBOOT.PBP")]
    with (work / "headless.log").open("w", encoding="utf-8") as log:
        rc = subprocess.run(cmd, env={"HOME": str(work / "home")}, stdout=log, stderr=log, check=False).returncode
    text = (work / "headless.log").read_text(encoding="utf-8", errors="replace")
    bad = [f"PPSSPPHeadless exit code {rc}"] if rc != 0 else []
    bad += ["timed out"] if any(line.startswith("TIMEOUT") for line in text.splitlines()) else []
    bad += check(game, items, want)
    for b in bad:
        print(f"tools/linkcp/smoke.py:1: {RULE} {b} (docs/design/agents.md#7-a-connected-psp-toolspspsh)")
    if not bad:
        print(f"linkcp smoke: {len(items)} items as due ({work})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
