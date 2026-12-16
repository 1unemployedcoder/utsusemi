# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The owner's guide facts for Check 3 on the PSP (ruling LR-106): what the opening shows when, and what the
frame-counter build should count, from the host run of the opening on a package (`slice.py guide`).

Inputs: the host run (RUN/hostrun.txt, `slice.py hostrun`: its ops with their virtual start and end, which T-HOSTRUN
makes the timeline's (RUN/hostrun.json `trace.equal`), each residency stall's first frame, each frame diag counted a
stall in, the drawn frames' minified layers where their count changes, the counters), the timeline's steps (each op's
site: `sites`) and the package's units (each op's operands decoded at the host run's unit and word: `codes`). Times
count from New game, the session's start: its first op's virtual start, on the virtual clock (a stall holds it).

The facts (`facts`): each unit's first entry, the choices, the luminance filter (a `FILTER` of the `LUMA` kind, to
its `FILTER_OFF`), the first `QUAKE`, `SHAKE` and `SWAY` with their counts, the rule transitions, the transitions
whose batch moves the camera (a staged `CAMERA` to another y or scale: T-PIX's camera-moved transitions), the time
drawn frames show a minified layer (a variant above its drawn scale, the GE's bilinear: render.md section 10, T-PIX's
minified class) with the stretches that hold most of it (minified spans less than `GAP_US` apart joined), and the
perf.txt counters the frame-counter build (engine/tests/psp/perf) should write at the slice's end: the frames the
session takes on the vblank, the host run's stalls and clip misses, no underrun, the stalls by class with their sites
(a unit block's wait at a `CALL` with no lead-in, ruling LR-102; a draw's picture not resident; play's own read or
slot). Units and sites by the FNV-1a 64 of their file names, counts and times only."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.ir.clock import VBLANK_US
from utsusemi.psp import bytecode as bc

from . import package as pkg
from .expect import VM_OPS

GAP_US = 60_000_000  # minified spans closer than this are one stretch
STRETCHES = 4  # the stretches with the most minified time the facts name
FIRST = 10  # the first times a long list names
TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
STAGED = int(g.CameraFlags.STAGED)
LUMA = int(g.Filter.LUMA)


@dataclass
class HostRun:
    """A host run's output as the facts read it: its ops (unit index, word, name, start, end), its stalls' first
    frames (unit index, word, op, what it waits for), the frames diag counted a stall in (unit index, word, op), the
    minified layers' count where it changes (count, scene us), the counters (stalls, clip misses)."""

    ops: list[tuple[int, int, str, int, int]] = field(default_factory=list)
    stalls: list[tuple[int, int, str, str]] = field(default_factory=list)
    counted: list[tuple[int, int, str, str]] = field(default_factory=list)  # with the class its stall line gave
    minified: list[tuple[int, int]] = field(default_factory=list)
    counters: tuple[int, int] = (-1, -1)


def parse(lines: Iterable[str]) -> HostRun:
    """A host run's lines (engine/tests/test_play.c `hostrun`); a frame counted with no stall line just before it is
    a draw's (render found a picture missing: no `stall` line names it)."""
    r = HostRun()
    last: tuple[int, int, str] | None = None
    for line in lines:
        x = line.split()
        if not x:
            continue
        if x[0] == "op" and len(x) == 6:
            r.ops.append((int(x[1]), int(x[2]), x[3], int(x[4]), int(x[5])))
        elif x[0] == "stall" and len(x) == 5:
            r.stalls.append((int(x[1]), int(x[2]), x[3], x[4]))
            last = (int(x[1]), int(x[2]), x[4])
            continue
        elif x[0] == "counted" and len(x) == 4:
            what = last[2] if last is not None and last[:2] == (int(x[1]), int(x[2])) else "draw"
            r.counted.append((int(x[1]), int(x[2]), x[3], what))
        elif x[0] == "minified" and len(x) == 3:
            r.minified.append((int(x[1]), int(x[2])))
        elif x[0] == "counters" and len(x) == 3:
            r.counters = (int(x[1]), int(x[2]))
        last = None
    return r


def hms(us: int) -> str:
    """A virtual time from New game as h:mm:ss."""
    s = max(0, us) // 1_000_000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def codes(package: Path) -> dict[int, tuple[int, ...]]:
    """Every unit's code words by its index (the script directory's units, formats.toml [script.unit]); an op's
    operands are `ops.decode(words, word)`'s."""
    data = (package / pkg.SCRIPT_PACK).read_bytes()
    h = gf.PackHeader.unpack(data)
    out: dict[int, tuple[int, ...]] = {}
    for i, index in enumerate(pkg.directory(package).blocks):
        e = gf.PackIndexEntry.unpack(data, h.index_offset + gf.PackIndexEntry.FORMAT.size * (index - h.asset_first))
        at = h.data_offset + e.sector * pkg.SECTOR
        code = bc.sections(data[at : at + e.size])["code"]
        out[i] = tuple(int.from_bytes(code[k : k + 4], "little") for k in range(0, len(code), 4))
    return out


def sites(run: HostRun, steps: Iterable[Mapping[str, Any]], units: Mapping[int, str]) -> dict[tuple[int, int], str]:
    """Each run op's site (`<unit hash>:<source offset>`, `<unit hash>:w<word>` for an op no source command made),
    its ops paired with the timeline's steps in order (the VM's own ops stepped over, as T-HOSTRUN pairs them)."""
    want = [w for w in steps if w["op"] not in VM_OPS]
    got = [o for o in run.ops if o[2] not in VM_OPS]
    out: dict[tuple[int, int], str] = {}
    for (u, w, name, _, _), st in zip(got, want, strict=False):
        if st["op"] != name:
            break
        src = st.get("src")
        out[(u, w)] = f"{st['u']}:{src:#x}" if src is not None else f"{units.get(u, '?')}:w{w}"
    return out


def _second(x: tuple[int, int]) -> int:
    return x[1]


def _first(times: list[int], t0: int) -> dict[str, Any]:
    return {"count": len(times), "first": hms(times[0] - t0) if times else None}


def _stretches(spans: list[tuple[int, int]], t0: int) -> list[dict[str, Any]]:
    """The minified spans joined where under `GAP_US` apart, the `STRETCHES` with the most minified time, by time."""
    joined: list[list[int]] = []  # from, to, minified us
    for a, b in spans:
        if joined and a - joined[-1][1] < GAP_US:
            joined[-1][1] = b
            joined[-1][2] += b - a
        else:
            joined.append([a, b, b - a])
    top = sorted(sorted(joined, key=lambda j: -j[2])[:STRETCHES])
    return [
        {"from": hms(a - t0), "to": hms(b - t0), "minified_s": round(m / 1e6), "share": round(m / max(b - a, 1), 2)}
        for a, b, m in top
    ]


def facts(
    run: HostRun, units: Mapping[int, str], op_at: Callable[[int, int], g.Op], site: Callable[[int, int], str]
) -> dict[str, Any]:
    """The guide's facts from a host run (see the module text); `units` each unit index's hash, `op_at` an op's
    decoded operands at (unit index, word), `site` its site."""
    ops = [o for o in run.ops if o[2] not in VM_OPS]
    t0 = ops[0][3] if ops else 0
    end = max((o[4] for o in ops), default=t0)
    entered: dict[int, int] = {}
    by_name: dict[str, list[int]] = {}
    luma: list[tuple[int, int | None]] = []
    camera: tuple[int, int] | None = None
    staged: tuple[int, int] | None = None
    moved: list[int] = []
    for u, w, name, start, _ in ops:
        entered.setdefault(u, start)
        by_name.setdefault(name, []).append(start)
        if name == "CAMERA":
            c = op_at(u, w)
            assert isinstance(c, g.CameraOp)
            if c.flags & STAGED:
                staged = (c.y, c.scale)
            else:
                camera = (c.y, c.scale)
        elif name in TRANSITIONS or name == "COMMIT_NOW":
            if staged is not None and name in TRANSITIONS and camera is not None and staged != camera:
                moved.append(start)
            camera = staged if staged is not None else camera
            staged = None
        elif name == "FILTER":
            f = op_at(u, w)
            assert isinstance(f, g.FilterOp)
            if f.kind == LUMA:
                luma.append((start, None))
        elif name == "FILTER_OFF" and luma and luma[-1][1] is None:
            luma[-1] = (luma[-1][0], start)
    spans = [
        (t, run.minified[k + 1][1] if k + 1 < len(run.minified) else end)
        for k, (n, t) in enumerate(run.minified)
        if n > 0
    ]
    minified = sum(b - a for a, b in spans)
    classes: dict[str, Counter[str]] = {}
    for u, w, _, what in run.counted:
        cls = {"block": "unit_block", "draw": "draw"}.get(what, f"play_{what}")
        classes.setdefault(cls, Counter())[site(u, w)] += 1
    return {
        "session": {"ops": len(ops), "end": hms(end - t0), "end_us": end - t0, "frames": -(-(end - t0) // VBLANK_US)},
        "units": [{"unit": units.get(u, "?"), "at": hms(t - t0)} for u, t in sorted(entered.items(), key=_second)],
        "choices": [hms(t - t0) for t in by_name.get("CHOICE", [])],
        "luminance_filter": [{"on": hms(a - t0), "off": None if b is None else hms(b - t0)} for a, b in luma],
        "effects": {n: _first(by_name.get(n, []), t0) for n in ("QUAKE", "SHAKE", "SWAY")},
        "rule_transitions": {n: _first(by_name.get(n, []), t0) for n in ("COMMIT_RULE", "BG_RULE")},
        "camera_moved_transitions": {"count": len(moved), "first": [hms(t - t0) for t in moved[:FIRST]]},
        "minified": {
            "seconds": round(minified / 1e6),
            "share": round(minified / (end - t0), 3) if end > t0 else 0.0,
            "stretches": _stretches(spans, t0),
        },
        "perf": {
            "frames": -(-(end - t0) // VBLANK_US),
            "stalls": run.counters[0],
            "clip_misses": run.counters[1],
            "underruns": 0,
            "stall_classes": {
                c: {"count": sum(n.values()), "sites": [f"{s} x{k}" if k > 1 else s for s, k in sorted(n.items())]}
                for c, n in sorted(classes.items())
            },
        },
    }
