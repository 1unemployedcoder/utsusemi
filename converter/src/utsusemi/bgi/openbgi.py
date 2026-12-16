# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (OpenBGI runs as an external program only).
"""OpenBGI as an external tool (built by tools/build-openbgi.sh at the pinned commit).

Only its command-line tools are run (`scn --scan`, `scn -d`, `bpc -D/-R`), through `common.run`, which
refuses a binary that is not the pinned build (INV-CONV-2); they read the game's files and write where
they are told. The engine itself (and `--detect`, which writes a games table into the user's Library)
is never started from here.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import common
from ..common import ConverterError, JsonObject, JsonValue, as_json_object

DEFAULT_BIN = common.REPO_ROOT / ".tools" / "openbgi" / "bin" / "openbgi"


class OpenBgiError(ConverterError):
    pass


def find_binary(explicit: str | os.PathLike[str] | None = None) -> Path:
    """The OpenBGI tools binary (an explicit path, $UTSUSEMI_OPENBGI, or the build's), checked against
    the pin: ToolMissingError when absent, ToolVersionError when it is not the pinned build."""
    cand = Path(explicit) if explicit else Path(os.environ.get("UTSUSEMI_OPENBGI", DEFAULT_BIN))
    return common.resolve("openbgi", cand)


def stamp() -> dict[str, str]:
    s = DEFAULT_BIN.parent.parent / "STAMP"
    out: dict[str, str] = {}
    if s.is_file():
        for line in s.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    return out


def run(binary: Path, args: list[str], timeout: int = 600) -> common.CompletedText:
    return common.run("openbgi", args, executable=binary, text=True, timeout=timeout)


@dataclass(frozen=True)
class Command:
    """One row of the game's dispatch table: token, program module, handler name (our label), the arguments it
    pops, the results it pushes, the handler's address and its parameter names."""

    token: int
    module: str
    name: str
    args: int
    result: int
    handler: int
    params: tuple[str, ...]

    def as_dict(self) -> JsonObject:
        d = as_json_object(asdict(self))
        d["token"] = f"0x{self.token:03x}"
        d["handler"] = f"0x{self.handler:04x}"
        return d


_ROW = re.compile(r"^\s*0x([0-9a-fA-F]+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+0x([0-9a-fA-F]+)\s*(.*)$")


def parse_scan(text: str) -> dict[int, Command]:
    """The table `openbgi scn --scan` prints: token module name args result handler [params]."""
    table: dict[int, Command] = {}
    for line in text.splitlines():
        if line.lstrip().startswith(";") or not line.strip():
            continue
        m = _ROW.match(line)
        if not m:
            raise OpenBgiError(f"unparsed --scan line: {line[:80]!r}")
        tok = int(m.group(1), 16)
        params = [p for p in m.group(7).strip().split("|") if p] if m.group(7).strip() else []
        table[tok] = Command(
            tok, m.group(2), m.group(3), int(m.group(4)), int(m.group(5)), int(m.group(6), 16), tuple(params)
        )
    if not table:
        raise OpenBgiError("--scan printed no commands")
    return table


def scan(binary: Path, programs: Path) -> tuple[str, dict[int, Command]]:
    p = run(binary, ["scn", "--scan", str(programs)])
    if p.returncode != 0:
        raise OpenBgiError(f"scn --scan failed ({p.returncode}): {p.stderr.strip()[:300]}")
    return p.stdout, parse_scan(p.stdout)


def decompile_scenario(binary: Path, programs: Path, archive: Path, name: str, out: Path) -> JsonObject:
    """`scn -d` (verified by compiling back, OpenBGI's default) of one archive entry."""
    out.parent.mkdir(parents=True, exist_ok=True)
    p = run(binary, ["scn", "-d", "-s", str(programs), "-o", str(out), "--arc", str(archive), name])
    notes = [ln for ln in (p.stderr + p.stdout).splitlines() if ln.strip()]
    return {
        "exit": p.returncode,
        "notes": list[JsonValue](notes),
        "asm_blocks": sum("token blocks" in n for n in notes),
    }


def roundtrip_programs(binary: Path, archive: Path) -> JsonObject:
    p = run(binary, ["bpc", "-R", "--arc", str(archive)])
    lines = [ln for ln in (p.stdout + p.stderr).splitlines() if ln.strip()]
    m = re.search(r"(\d+) programs?, (\d+) failed", p.stdout + p.stderr)
    return {
        "exit": p.returncode,
        "programs": int(m.group(1)) if m else None,
        "failed": int(m.group(2)) if m else None,
        "tail": list[JsonValue](lines[-3:]),
    }


def decompile_program(binary: Path, archive: Path, name: str, out: Path) -> JsonObject:
    out.parent.mkdir(parents=True, exist_ok=True)
    p = run(binary, ["bpc", "-D", "-o", str(out), "--arc", str(archive), name])
    notes = [ln for ln in (p.stderr + p.stdout).splitlines() if ln.strip()]
    return {"exit": p.returncode, "notes": list[JsonValue](notes[-3:])}
