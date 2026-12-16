# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The whole game's GE pass (tools/wholegame.py `gepaths`, `gepass`): every render path the game's sessions use reaches
PPSSPP's GE at least once, with a frame dump at its first use and at every unit's first frame.

A render path (`path_key`) is a drawing op (spec/bytecode.toml `draws` other than never) with its operands' path: an
enum, flag set or named target as it is, an object target as one, a scale below, at or above one, a level none, part or
all, another number zero or not, an asset by its kind (a source asset or the kind of a derived one), a list by its
length (none, one, more), a symbol by its presence; per unit
(`(unit hash, key)`), and a unit's first frame (`ENTRY`). `firsts` gives a session's first use of each path from its
timeline steps: the time of the dump that shows it (`AFTER_US` past the op's start, or past its end for an op that
draws at its end), never past the session's end.

`cover` chooses the sessions (greedy, by paths newly covered per second of this Mac): a session runs from its start to
its last dump with the GE off but within `LEAD_US` before each dump (the slice driver's `ge_lead`: the dump comes from
a frame the GE drew), so its cost is its frames to that dump at the GE-off rate and its windows' frames at the GE-on
rate. Only SNAP holds GE output across frames (spec/vram.toml) and every list sets its own state, so a window's frames
are the frames of a run with the GE on throughout but for the frame buffer's alpha byte, which no pass reads before it
writes it (measured: build/ge-window-proof.txt); a transition whose snapshot was taken with the GE off is flagged in its
dumps (change word bit 2). `records` reads a run's dumps; `png` writes a dump's colour as a picture (the snapshots stay
under the run folder, outside the repository: game frames)."""

from __future__ import annotations

import heapq
import struct
import zlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir.clock import VBLANK_US

ENTRY = "(entry)"  # a unit's first frame
AFTER_US = 100_000  # a path's dump this long past its first use: its change drawn
LEAD_US = 1_000_000  # the GE on this long before each dump
OFF_FPS = 9000  # the GE-off rate per emulator measured on the whole game beside other work (record 429)
ON_FPS = 500  # the GE-on rate per emulator, eight at once (measured on the opening's windows)
DUMP_HEAD = 192  # engine/tests/us_test_slice.h SLICE_DUMP_HEAD
SCREEN = (480, 272)
STALE = 4  # the dump's change word: the snapshot it composites was taken with the GE off


def _part(o: g.Operand, v: object) -> str:
    if v is None:
        return "none"
    if o.kind in ("enum", "flags"):
        return str(v)
    if o.kind == "target":
        return str(v) if isinstance(v, int) and v >= g.LIMITS["objects"] else "obj"
    if isinstance(v, ir.AssetRef):
        return v.identity.split(":", 1)[0]  # "src", or a derived asset's kind (our own words)
    if isinstance(v, ir.Val):
        return ("0" if v.payload == 0 else "n") if v.kind == g.ValKind.IMM else v.kind.name.lower()
    if isinstance(v, bool | int):
        return _number(o, int(v))
    return type(v).__name__


def _number(o: g.Operand, v: int) -> str:
    if o.type == "scale":  # 16.16: drawn minified, at its size or magnified
        return "lt1" if v < 1 << 16 else "1" if v == 1 << 16 else "gt1"
    if o.type == "level":  # none, part, all (the GE's blend or its shortcut)
        return "0" if v == 0 else "full" if v >= o.hi else "part"
    return "0" if v == 0 else "n"


def path_key(op: ir.Op) -> str | None:
    """A drawing op's render path (see the module text); None for an op that never draws."""
    spec = ir.spec_of(op.name)
    if spec.draws == "never":
        return None
    parts = [op.name, *(f"{o.name}={_part(o, v)}" for o, v in zip(spec.fixed, op.args, strict=False))]
    if spec.list_name:
        items = op.args[-1]
        n = len(items) if isinstance(items, tuple) else 0
        parts.append(f"{spec.list_name}#{min(n, 2)}")
    return " ".join(parts)


def _key_at(item: object, name: str) -> str | None:
    """The render path of the op `name` at a body item: the op itself, or the batch's op of that name (its staged
    camera or its commit: a step names which)."""
    ops = list(item.ops()) if isinstance(item, ir.Batch) else [item] if isinstance(item, ir.Op) else []
    return next((path_key(op) for op in ops if op.name == name), None)


def draws_at_end(op_name: str) -> bool:
    return ir.spec_of(op_name).draws in ("end", "deferred")


def firsts(steps: Iterable[Any], units: Mapping[str, Any], unit_hash: Any, end_us: int) -> dict[tuple[str, str], int]:
    """A session's first use of each render path and each unit's first frame (`steps`: its timeline steps, `units` its
    units by name, `unit_hash` a unit name's hash): per (unit hash, key) the time of the dump that shows it, before
    the session's end `end_us`."""
    out: dict[tuple[str, str], int] = {}
    keys: dict[tuple[str, int, str], str | None] = {}
    last = max(0, end_us - VBLANK_US)
    for st in steps:
        u = unit_hash(st.unit)
        if (u, ENTRY) not in out:
            out[(u, ENTRY)] = min(st.us + AFTER_US, last)
        site = (st.unit, st.index, st.op)
        if site not in keys:
            keys[site] = _key_at(units[st.unit].body[st.index], st.op)
        key = keys[site]
        if key is not None and (u, key) not in out:
            at = st.us_end if draws_at_end(st.op) else st.us
            out[(u, key)] = min(at + AFTER_US, last)
    return out


# ---- the sessions chosen -----------------------------------------------------------------------------------------


def cost_s(dumps: Sequence[int]) -> float:
    """A run's seconds on one emulator: its frames to its last dump with the GE off, its windows' with the GE on."""
    if not dumps:
        return 0.0
    windows = min(len(dumps) * LEAD_US, max(dumps)) // VBLANK_US
    return (max(dumps) // VBLANK_US) / OFF_FPS + windows / ON_FPS


def cover(sessions: Mapping[int, Mapping[Any, int]]) -> list[tuple[int, dict[Any, int]]]:
    """The sessions that cover every path any of them uses, greedily by paths newly covered per second (`cost_s`),
    each with the paths it is to show and their dump times, in the order chosen."""
    left = {p for got in sessions.values() for p in got}
    heap: list[tuple[float, int]] = []
    for k, got in sessions.items():
        heap.append((-len(got) / max(cost_s(list(got.values())), 1e-3), k))
    heapq.heapify(heap)
    chosen: list[tuple[int, dict[Any, int]]] = []
    while left and heap:
        _, k = heapq.heappop(heap)
        new = {p: t for p, t in sessions[k].items() if p in left}
        if not new:
            continue
        ratio = len(new) / max(cost_s(list(new.values())), 1e-3)
        if heap and ratio < -heap[0][0]:
            heapq.heappush(heap, (-ratio, k))  # its bound was stale: try the next best first
            continue
        chosen.append((k, new))
        left -= new.keys()
    return chosen


def plan_text(root: int, host_plan: str, dumps: Sequence[tuple[int, int]]) -> str:
    """The EBOOT's plan of a GE run: the root, the host run's state and answers, the frames to the last dump and a
    second, the GE's lead and the dumps (time, id) in time order."""
    keep = [x for x in host_plan.splitlines() if x.startswith(("var ", "answer "))]
    last = max(t for t, _ in dumps)
    lines = [f"root {root}", *keep, f"frames {(last + 1_000_000) // VBLANK_US}", f"ge_lead {LEAD_US}"]
    lines += [f"dump {t} {i}" for t, i in sorted(dumps)]
    return "\n".join(lines) + "\n"


def timeout_s(dumps: Sequence[int]) -> int:
    """PPSSPPHeadless's timeout for a GE run: five times its cost, at least two minutes."""
    return max(120, int(5 * cost_s(dumps)))


# ---- the dumps ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Record:
    """A dump: its id, whether the GE drew its frame (its pixels follow), its change word, where its pixels lie."""

    id: int
    drawn: bool
    change: int
    at: int


def records(path: Path) -> Iterator[Record]:
    """The dump records of a run's dumps.bin (the slice driver's: engine/tests/us_test_slice.h)."""
    if not path.is_file():
        return
    with path.open("rb") as f:
        at = 0
        while head := f.read(DUMP_HEAD):
            if len(head) < DUMP_HEAD or head[:4] != b"USDP":
                return
            n = struct.unpack_from("<I", head, 20)[0]
            yield Record(struct.unpack_from("<I", head, 4)[0], n > 0, struct.unpack_from("<I", head, 96)[0], at)
            f.seek(n, 1)
            at += DUMP_HEAD + n


def png(path: Path, dumps: Path, r: Record) -> None:
    """Dump `r`'s colour (its rows' RGB; the alpha byte the GE left is not the picture) as a PNG at `path`."""
    w, h = SCREEN
    with dumps.open("rb") as f:
        f.seek(r.at + DUMP_HEAD)
        rgba = f.read(w * h * 4)
    rgb = bytearray(w * h * 3)
    for c in range(3):
        rgb[c::3] = rgba[c::4]
    rows = b"".join(b"\0" + rgb[y * w * 3 : (y + 1) * w * 3] for y in range(h))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    head = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    body = chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + body)


# ---- a run's verdict and the runs folded -------------------------------------------------------------------------


def verdict(
    k: int,
    planned: Sequence[int],
    dumps: Sequence[Record],
    res: Mapping[str, str],
    trace: Mapping[str, Any],
    exit_code: int,
    timed_out: bool,
) -> dict[str, Any]:
    """Session `k`'s GE run: the dumps planned (path ids) and those whose frame the GE drew (stale ones apart), its end
    (a timeout, a crash, an error, a panic, the plan's frames not reached) and its trace against the timeline
    (`slicekit.whole.Compare.result`; the timeline running on past the plan's frames is no divergence)."""
    where = str(trace.get("last_site", "-"))
    ends: dict[str, Any] = {}
    if timed_out:
        ends["timeout"] = where
    elif exit_code != 0 or res.get("done") != "1":
        ends[f"crash (exit {exit_code})"] = where
    if res.get("panic"):
        ends[f"panic {res['panic']}"] = where
    if res and res.get("error") != "US_OK":
        ends[f"error {res.get('error')}"] = where
    if res and res.get("plan") != "pass":
        ends["plan not read"] = where
    d = trace.get("divergence")
    if d is not None and not (d.get("runtime") == "(end)" and res.get("frames_out") == "1"):
        ends[f"divergence {d.get('timeline')} -> {d.get('runtime')}"] = str(d.get("site"))
    for name, c in (trace.get("time") or {}).items():
        ends[f"time {name}"] = c["first"][0]["site"] if c.get("first") else where
    drawn = sorted({r.id for r in dumps if r.drawn})
    return {
        "k": k,
        "planned": len(planned),
        "drawn": drawn,
        "stale": sorted({r.id for r in dumps if r.drawn and r.change & STALE}),
        "missed": sorted(set(planned) - set(drawn)),
        "ends": ends,
        "frames": int(res.get("frames", "0") or 0),
        "ok": not ends and set(drawn) >= set(planned),
    }


def summary(rows: Sequence[Mapping[str, Any]], paths: Sequence[Sequence[str]], sessions: int) -> dict[str, Any]:
    """The GE runs folded: the paths (their units, the units' first frames) and those a frame the GE drew showed, the
    paths not shown (first few by unit and key), the stale dumps, the findings by class with their sessions and sites,
    the frames."""
    covered = {i for r in rows for i in r["drawn"]}
    entries = {i for i, (_, key) in enumerate(paths) if key == ENTRY}
    findings: dict[str, list[tuple[int, str]]] = {}
    for r in rows:
        for name, site in r["ends"].items():
            findings.setdefault(name, []).append((int(r["k"]), site))
    missing = [list(paths[i]) for i in range(len(paths)) if i not in covered]
    return {
        "sessions_used": sessions,
        "sessions_run": len(rows),
        "paths": len(paths),
        "paths_covered": len(covered),
        "units": len({u for u, _ in paths}),
        "unit_first_frames": len(entries),
        "unit_first_frames_covered": len(entries & covered),
        "render_paths": len(paths) - len(entries),
        "render_paths_covered": len(covered - entries),
        "stale_dumps": sum(len(r["stale"]) for r in rows),
        "missing_first": missing[:10],
        "findings": {n: {"sessions": len(v), "first": v[:5]} for n, v in sorted(findings.items())},
        "frames": sum(int(r["frames"]) for r in rows),
    }
