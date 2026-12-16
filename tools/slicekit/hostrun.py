# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-HOSTRUN on the real package: the host build's session (engine/tests/test_play.c `hostrun`, the whole session over
the real pack, loader, cache, scene, text and VM, with the PSP's budgets) against the converter's timeline of the same
session (`expect`), and what the host run reports beside its trace: each capture's bytes against capture_bytes (ruling
LR-54: the third cause of "offers no save", measured on the real game), each page's glyphs against its text area,
diag's stall counters and the most blocks the cache's pool held at once (pinned or being read: what pass 9's working
set bounds, INV-MEM-3).

The traces are compared op by op as T-HOSTRUN compares them (the VM's own ops aside: they take no time and the
timeline steps over them): the names in order, each op's virtual start and end. A difference of names ends the
comparison (the sequences no longer pair up); a difference of times is counted by op and goes on."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, Any

from utsusemi.gen import params

from .expect import VM_OPS

CAPTURE_BYTES = params.RUNTIME_PLAY_PARAMS_CAPTURE_BYTES
TIMEOUT = "TIMEOUT"  # a session's end when its bound ended it (`bounded`): a finding, never a longer wait

Out = IO[str] | int | None  # where a child's output goes (a file, subprocess.STDOUT, None: this process's own)


def kill(p: subprocess.Popen[Any]) -> None:
    """SIGKILL to `p` and every process it started: `p` runs in a process group of its own (`start_new_session`)."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(p.pid, signal.SIGKILL)


def bounded(cmd: Sequence[str], timeout_s: float, stdout: Out, stderr: Out = subprocess.STDOUT) -> tuple[int, bool]:
    """`cmd` run to its end, or killed with everything it started once it has run `timeout_s` seconds: its exit code
    and whether its bound ended it. An exception here (SystemExit on a SIGTERM included) kills it too: nothing it
    started outlives the run."""
    with subprocess.Popen(list(cmd), stdout=stdout, stderr=stderr, start_new_session=True) as p:
        try:
            return p.wait(timeout_s), False
        except subprocess.TimeoutExpired:
            kill(p)
            return p.wait(), True
        except BaseException:
            kill(p)
            raise


@dataclass
class Run:
    """A host run's output, parsed: the ops (unit index, word, name, start, end), the captures (ok, the three
    sections' bytes, the error), the pages (unit index, page, style, glyphs, outside, px, the plate's outside and px),
    the counters, the pool's most blocks held at once and its blocks, the end; the host model's runs of frames showing
    one picture (`still`: first and last drawn us; ruling LR-296) and the proof of play's still word (`stillcheck`:
    frames it called still, of them changed within the horizon, runs printed)."""

    ops: list[tuple[int, int, str, int, int]] = field(default_factory=list)
    captures: list[tuple[bool, int, int, int, str]] = field(default_factory=list)
    pages: list[tuple[int, int, int, int, int, int, int, int]] = field(default_factory=list)
    stalls: int = -1
    clip_misses: int = -1
    pool_peak: int = 0
    pool_blocks: int = 0
    end: str = ""
    panic: str = ""
    still: list[tuple[int, int]] = field(default_factory=list)
    stillcheck: tuple[int, int, int] | None = None


def parse(lines: Iterable[str]) -> Run:
    r = Run()
    for line in lines:
        x = line.split()
        if not x:
            continue
        if x[0] == "op" and len(x) == 6:
            r.ops.append((int(x[1]), int(x[2]), x[3], int(x[4]), int(x[5])))
        elif x[0] == "capture" and len(x) == 6:
            r.captures.append((x[1] == "1", int(x[2]), int(x[3]), int(x[4]), x[5]))
        elif x[0] == "page" and len(x) == 9:
            r.pages.append((int(x[1]), int(x[2]), int(x[3]), int(x[4]), int(x[5]), int(x[6]), int(x[7]), int(x[8])))
        elif x[0] == "counters" and len(x) == 3:
            r.stalls, r.clip_misses = int(x[1]), int(x[2])
        elif x[0] == "pool" and len(x) == 3:
            r.pool_peak, r.pool_blocks = max(r.pool_peak, int(x[1])), int(x[2])
        elif x[0] == "still" and len(x) == 3:
            r.still.append((int(x[1]), int(x[2])))
        elif x[0] == "stillcheck" and len(x) == 4:
            r.stillcheck = (int(x[1]), int(x[2]), int(x[3]))
        elif x[0] == "hostrun:" and len(x) == 2:
            r.end = x[1]
        elif x[0] == "panic":
            r.panic = " ".join(x[1:])
    return r


def compare(
    run: Sequence[tuple[int, int, str, int, int]], want: Sequence[Mapping[str, Any]], units: Mapping[int, str]
) -> dict[str, Any]:
    """The traces compared (see the module text): the ops compared, the first difference of names (its index, both
    names and the site the timeline gives), and per op name the ops whose start or end differ, with the largest
    differences (us) and the first such op's site."""
    got = [(units.get(u, "?"), name, s, e) for u, _, name, s, e in run if name not in VM_OPS]
    exp = [w for w in want if w["op"] not in VM_OPS]
    times: Counter[str] = Counter()
    worst: dict[str, int] = {}
    first: dict[str, dict[str, Any]] = {}
    diverge: dict[str, Any] | None = None
    n = 0
    for k, (g, w) in enumerate(zip(got, exp, strict=False)):
        if g[1] != w["op"]:
            diverge = {"index": k, "runtime": g[1], "timeline": w["op"], "site": _site(w)}
            break
        n = k + 1
        ds, de = g[2] - int(w["us"]), g[3] - int(w["end"])
        if ds or de:
            times[g[1]] += 1
            worst[g[1]] = max(worst.get(g[1], 0), abs(ds), abs(de))
            first.setdefault(g[1], {"index": k, "site": _site(w), "start_us": ds, "end_us": de})
    return {
        "runtime_ops": len(got),
        "timeline_ops": len(exp),
        "compared": n,
        "equal": diverge is None and not times and len(got) == len(exp),
        "first_divergence": diverge,
        "time_differences": {k: {"ops": v, "worst_us": worst[k], "first": first[k]} for k, v in sorted(times.items())},
    }


def _site(w: Mapping[str, Any]) -> str:
    return f"{w['u']}:{w['src']:#x}" if w.get("src") is not None else f"{w['u']}:-"


def captures(caps: Sequence[tuple[bool, int, int, int, str]]) -> dict[str, Any]:
    """The captures against capture_bytes: taken, kept, refused by error, the largest one's bytes, those over."""
    sizes = [a + b + c for _, a, b, c, _ in caps]
    refused = Counter(err for ok, *_, err in caps if not ok)
    return {
        "capture_bytes": CAPTURE_BYTES,
        "taken": len(caps),
        "kept": sum(1 for ok, *_ in caps if ok),
        "refused": dict(sorted(refused.items())),
        "largest_bytes": max(sizes, default=0),
        "largest_scene_bytes": max((b for _, _, b, _, _ in caps), default=0),
        "over": sum(1 for s in sizes if s > CAPTURE_BYTES),
    }


def pages(rows: Sequence[tuple[int, int, int, int, int, int, int, int]], units: Mapping[int, str]) -> dict[str, Any]:
    """The pages the MSGs showed: how many (distinct by unit and page); those with a glyph of the page's text outside
    its area, by style, and the most pixels beyond it, the first few such pages' sites (unit hash, page index); and
    likewise those whose name plate has a glyph outside the plate's area."""
    seen: dict[tuple[int, int], tuple[int, int, int, int, int]] = {}
    for u, page, style, _, out, px, plate_out, plate_px in rows:
        old = seen.get((u, page), (style, 0, 0, 0, 0))
        seen[(u, page)] = (style, max(old[1], out), max(old[2], px), max(old[3], plate_out), max(old[4], plate_px))
    over = {k: v for k, v in seen.items() if v[1] > 0}
    plates = {k: v for k, v in seen.items() if v[3] > 0}
    return {
        "msgs": len(rows),
        "pages": len(seen),
        "pages_outside": len(over),
        "by_style": dict(sorted(Counter(("nvl" if v[0] else "adv") for v in over.values()).items())),
        "most_px": max((v[2] for v in over.values()), default=0),
        "first": [f"{units.get(u, '?')}:{p}" for (u, p) in sorted(over)[:10]],
        "plates_outside": len(plates),
        "plate_most_px": max((v[4] for v in plates.values()), default=0),
        "plate_first": [f"{units.get(u, '?')}:{p}" for (u, p) in sorted(plates)[:10]],
    }


def same_run(
    run: Sequence[tuple[int, int, str, int, int]], host: Sequence[tuple[int, int, str, int, int]]
) -> dict[str, Any]:
    """Two runs of the runtime on one package compared op by op (each op's unit, word, name, start and end; the EBOOT's
    against the host's, whose op times the dumps were scheduled on: INV-SCR-4 makes them one trace) over the shorter
    one: the ops compared, whether they all agree, the first that does not (its index and both ops)."""
    n = min(len(run), len(host))
    first = next((k for k in range(n) if run[k] != host[k]), None)
    doc: dict[str, Any] = {"compared": n, "equal": first is None, "first_difference": None}
    if first is not None:
        doc["first_difference"] = {"index": first, "run": list(run[first]), "host": list(host[first])}
    return doc
