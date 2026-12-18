# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The reference's traces a DATA_OUT holds (`jp/trace*`: the reference player's runs, measured once; data-check never
makes them) and how a data-check's DATA_OUT gets them (ruling LR-380, used by `tools/package.py oracle`): its own where
it holds trace folders, else those of ORACLE_FROM, an earlier DATA_OUT, cloned copy-on-write and each named with its
digest. The full data-check's timeline reads them (`utsusemi lower --traces DATA_OUT/jp`: the auto traces' delay per
byte and T-TRACE, the skip traces' pacing and skip check), so with `need` a run left without a trace of each pace of
TRACE_PACES is refused, and a DATA_OUT's own traces are never mixed with another's; the fast package's inputs
(INPUTS_ONLY) go on without them (ruling LR-378). Nothing returned or raised names game data: the trace folders' own
names (`trace`, `trace-auto`, ...) are ours, the scenes under them are only cloned."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

TRACES = "jp"  # under a DATA_OUT: the folder whose trace* folders hold the reference's traces
TRACE_GLOB = "trace*"
TRACE_PACES = ("auto", "skip")  # the paces the full data-check's timeline reads
NO_TRACES = (
    "{d} holds no trace folder and {lender} no {paces} reference trace: the full data-check's timeline reads the "
    "reference's auto and skip traces, which the reference player measures once and data-check never runs; name an "
    "earlier DATA_OUT holding them with ORACLE_FROM=<DIR> (its jp/trace* folders are cloned) or clone them into {d}"
)


class RefusedError(Exception):
    """A run the full check would leave without the reference traces it reads (the message says what to name)."""


def clone(src: Path, dest: Path) -> None:
    """A copy-on-write clone (APFS), a plain copy where the file system has none."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["cp", "-cR", str(src), str(dest)], capture_output=True, check=False).returncode != 0:
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copyfile(src, dest)


def folder_digest(folder: Path) -> str:
    """A folder's SHA-256 over its files in sorted order, each as its posix path under the folder, a NUL and its
    bytes."""
    h = hashlib.sha256()
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(f.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        with f.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    return h.hexdigest()


def trace_folders(data: Path) -> list[Path]:
    """The reference's trace folders under a DATA_OUT (TRACES/TRACE_GLOB)."""
    return sorted(p for p in (data / TRACES).glob(TRACE_GLOB) if p.is_dir())


def paces_lacking(data: Path) -> list[str]:
    """The paces of TRACE_PACES of which the DATA_OUT holds no reference trace (`bgi.tracecheck.trace_files`)."""
    from utsusemi.bgi import tracecheck

    return [pace for pace in TRACE_PACES if not tracecheck.trace_files(data / TRACES, pace)]


def reference_traces(data: Path, source: Path | None, preflight: bool, need: bool) -> dict[str, Any]:
    """DATA_OUT's reference traces (the module text): its own where it holds trace folders, else ORACLE_FROM's
    (`source`) cloned into it (not under `preflight`: then only what would be taken); `need` (the full check) refuses
    a run left without a trace of each pace. The document's `traces` part; a refusal raises RefusedError."""
    if trace_folders(data):
        lacking = paces_lacking(data)
        if need and lacking:
            raise RefusedError(
                f"{data / TRACES} holds trace folders with no {' and '.join(lacking)} reference trace: the full "
                "data-check's timeline reads both paces (its own traces are never mixed with ORACLE_FROM's)"
            )
        return {"from": None, "copied": []}
    lacking = paces_lacking(source) if source is not None else list(TRACE_PACES)
    if lacking:
        if need:
            lender = f"ORACLE_FROM={source}" if source is not None else "no ORACLE_FROM is named, so"
            raise RefusedError(NO_TRACES.format(d=data / TRACES, lender=lender, paces=" and ".join(lacking)))
        return {"from": None, "copied": []}  # INPUTS_ONLY: the fast package converts without them (ruling LR-378)
    assert source is not None
    lent = trace_folders(source)
    if preflight:
        return {"from": str(source), "copied": []}
    part = data / f".{TRACES}-traces.part"  # outside the JP folder: a clone cut short is never read as a trace
    shutil.rmtree(part, ignore_errors=True)
    for t in lent:
        clone(t, part / t.name)
        (part / t.name).replace(data / TRACES / t.name)
    shutil.rmtree(part, ignore_errors=True)
    folders = {t.name: folder_digest(data / TRACES / t.name) for t in lent}
    return {"from": str(source), "copied": [t.name for t in lent], "folders": folders}
