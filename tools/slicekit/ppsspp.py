# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The whole game in PPSSPPHeadless (tools/wholegame.py `ppsspp`): each session the host runs (`slicekit.whole`) run
again by the whole game's test EBOOT (engine/tests/psp/whole: the slice's driver with the session's plan, the runtime
in test mode as the trace oracle, every engine module on the PSP's CPU, firmware and threads, no list given to the GE)
on an emulated Memory Stick of its own, and its trace compared with the host run's.

A worker's card (`Card`) is staged once: PPSSPPHeadless's HOME under the run folder (the owner's PPSSPP data is never
touched), the EBOOT and the package's files (hard links) in its title folder. Each session then starts on a first
boot's card (no save data, no save state: `fresh`), with its plan beside the EBOOT (`plan_text`: the root, then the
host run's plan, the state it is entered with, the answers and the frames at most).

Both runs print, after each op (`op <unit> <word> <name> <start> <end>`), the capture its start took (`capture ...`),
the held capture's CRC32 (`cap <crc> ...`: the digest of the state a save there stores) and the window's text
(`text ...`); `compare` pairs the two traces op by op with those lines (a record each) as they stream: a difference of
unit, word or name ends the pairing (a divergence); a difference of times is counted where it is the op's own (its
start off by more than the op before it ended off, or its length off), and each record's capture, CRC and text lines
are compared. `verdict` adds the EBOOT's end (its error, a panic, a crash or a timeout, the plan's frames run out) and
its counters against the host run's (residency stalls, clip misses, underruns, the answers taken). `summary` folds the
sessions into classes with counts and first sites (`slicekit.whole.Class`), the CRC-equal share, the frames and the
time. Units and sites appear by the FNV-1a 64 of their file names only."""

from __future__ import annotations

import shutil
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any

from .whole import Class

TITLE = "utsusemi_whole"  # the title folder on the emulated card
PLAN = "whole-plan.txt"
TRACE = "trace.txt"
RESULTS = "slice.txt"
DUMPS = "dumps.bin"
EXTRAS = ("capture", "cap", "text")  # the lines after an op both runs print
TIMEOUT_MIN_S = 120  # PPSSPPHeadless's timeout: at least this, else the plan's frames at FRAMES_PER_S_FLOOR
FRAMES_PER_S_FLOOR = 2000  # a tenth of the rate measured on the opening (about 20 000 frames a second)


# ---- the emulated card -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Card:
    """A worker's emulated Memory Stick: PPSSPPHeadless's HOME and the title folder the EBOOT runs from."""

    home: Path

    @property
    def game(self) -> Path:
        return self.home / ".ppsspp" / "PSP" / "GAME" / TITLE

    def stage(self, eboot: Path, package: Path) -> None:
        """The EBOOT and the package's files (hard links: the package is the owner's data, never copied) in the title
        folder, anew."""
        shutil.rmtree(self.home, ignore_errors=True)
        self.game.mkdir(parents=True)
        shutil.copyfile(eboot, self.game / "EBOOT.PBP")
        for f in sorted(package.iterdir()):
            if f.suffix == ".usp" or f.name == "manifest.json":
                (self.game / f.name).hardlink_to(f)

    def fresh(self, plan: str) -> None:
        """A first boot's card for the next session: no save data or save state of an earlier one (its system record
        holds seen flags and global variables, which change a session's trace), no earlier trace or dumps, the
        plan."""
        psp = self.home / ".ppsspp" / "PSP"
        for folder in ("SAVEDATA", "PPSSPP_STATE"):
            shutil.rmtree(psp / folder, ignore_errors=True)
        for name in (TRACE, RESULTS, DUMPS):
            (self.game / name).unlink(missing_ok=True)
        (self.game / PLAN).write_text(plan, encoding="utf-8")


def plan_text(root: int, host_plan: str, mode: str | None = None) -> str:
    """The EBOOT's plan (engine/tests/us_test_slice.h): the session's root, then the host run's plan as it is, then the
    skip check's key when one is given (`mode`: `slicekit.skip.MODES`; the host run takes it as its mode argument)."""
    return f"root {root}\n{host_plan}" + (f"mode {mode}\n" if mode is not None else "")


def timeout_s(host_plan: str) -> int:
    """PPSSPPHeadless's timeout for a session: its plan's frames at a tenth of the measured rate, at least
    TIMEOUT_MIN_S (a session that runs past it is a finding, never a longer wait). The host run of the same plan has
    the same bound: the host build runs a session faster than the emulator (r50's 733 sessions: every one within a
    tenth of this bound)."""
    frames = next((int(x.split()[1]) for x in host_plan.splitlines() if x.startswith("frames ")), 0)
    return frames_timeout_s(frames)


def frames_timeout_s(frames: int, per_s: int = FRAMES_PER_S_FLOOR) -> int:
    """The bound of a run of `frames` frames at `per_s` frames a second, at least TIMEOUT_MIN_S."""
    return max(TIMEOUT_MIN_S, frames // per_s)


def results(path: Path) -> dict[str, str]:
    """The EBOOT's results (slice.txt's `slice.<key>=<value>` lines); empty when it wrote none."""
    if not path.is_file():
        return {}
    pairs = (x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x)
    return {k.removeprefix("slice."): v for k, v in pairs}


# ---- the traces compared -----------------------------------------------------------------------------------------


def comparable(line: str) -> bool:
    """A line both runs print the same way: an op's or one of the lines after it."""
    head = line.split(" ", 1)[0]
    return head == "op" or head in EXTRAS


def records(lines: Iterable[str]) -> Iterator[tuple[list[str], dict[str, list[str]]]]:
    """The trace's records: each op's fields and the lines after it by kind (lines before the first op dropped)."""
    cur: tuple[list[str], dict[str, list[str]]] | None = None
    for line in lines:
        x = line.split()
        if not x:
            continue
        if x[0] == "op" and len(x) == 6:
            if cur is not None:
                yield cur
            cur = (x[1:], {})
        elif x[0] in EXTRAS and cur is not None:
            cur[1][x[0]] = x[1:]
    if cur is not None:
        yield cur


def compare(k: int, host: Iterable[str], emu: Iterable[str], site: Callable[[int, int], str]) -> dict[str, Any]:
    """Session `k`'s two traces compared record by record (see the module text); `site` gives an op's (unit, word)
    its site. Returns the records paired (and per unit index those of its ops), the first divergence, the classes of
    difference (`Class.doc` with the site list), the captures' CRCs compared and equal."""
    classes: dict[str, Class] = {}
    by_unit: Counter[int] = Counter()
    paired = caps = caps_equal = 0
    carry = 0
    last = ("-", "-")
    divergence: dict[str, Any] | None = None
    for h, e in zip_longest(records(host), records(emu)):
        if h is None or e is None:
            divergence = {
                "index": paired,
                "host": "(end)" if h is None else h[0][2],
                "emu": "(end)" if e is None else e[0][2],
                "site": last[1],
            }
            break
        (hop, hx), (eop, ex) = h, e
        if hop[:3] != eop[:3]:
            divergence = {"index": paired, "host": hop[2], "emu": eop[2], "site": site(int(hop[0]), int(hop[1]))}
            break
        paired += 1
        by_unit[int(hop[0])] += 1
        name = hop[2]
        last = (name, site(int(hop[0]), int(hop[1])))
        ds, de = int(eop[3]) - int(hop[3]), int(eop[4]) - int(hop[4])
        if ds != carry:
            classes.setdefault(f"{name} start", Class()).add(k, last[1], ds - carry)
        if de != ds:
            classes.setdefault(f"{name} length", Class()).add(k, last[1], de - ds)
        carry = de
        if "cap" in hx or "cap" in ex:
            caps += 1
            caps_equal += hx.get("cap") == ex.get("cap")
        for kind in EXTRAS:
            if hx.get(kind) != ex.get(kind):
                classes.setdefault(f"{kind} {name}", Class()).add(k, last[1], 1)
    return {
        "paired": paired,
        "paired_by_unit": dict(sorted(by_unit.items())),
        "divergence": divergence,
        "last_site": last[1],
        "classes": {n: {**c.doc(), "site_list": sorted(c.sites)} for n, c in sorted(classes.items())},
        "caps": caps,
        "caps_equal": caps_equal,
    }


def verdict(
    k: int,
    cmp: Mapping[str, Any],
    res: Mapping[str, str],
    host: Mapping[str, Any],
    exit_code: int,
    timed_out: bool,
    residency: bool = True,
) -> dict[str, Any]:
    """Session `k`'s PPSSPP result: the traces' comparison `cmp`, the EBOOT's results `res`, its end and counters
    against the host run's (`host`: `slicekit.whole.Compare.result`), PPSSPPHeadless's exit code and whether it timed
    out. `equal`: the traces pair to their ends without a difference and the EBOOT ended as the host run did. Without
    `residency` the stall and clip-miss counters are not compared: in skip mode reading falls behind the loader by
    design, the residency stalls keeping the trace (resources.md section 6), so they follow each run's loader."""
    where = str(cmp["last_site"])
    ends: dict[str, Class] = {}

    def end(name: str) -> None:
        ends.setdefault(name, Class()).add(k, where, 0)

    if timed_out:
        end("timeout")
    elif exit_code != 0 or res.get("done") != "1":
        end(f"crash (exit {exit_code})")
    if res.get("panic"):
        end(f"panic {res['panic']}")
    error = res.get("error", "")
    host_end = str(host.get("end", ""))
    out = res.get("frames_out") == "1"
    if res and error != "US_OK":
        end(f"error {error}")
    if out != (host_end == "US_E_WATCHDOG"):  # the host run ends there at its plan's frames (test_play.c)
        end("frames run out" if out else "frames not run out")
    if res.get("plan") not in (None, "pass"):
        end("plan not read")
    counters = host.get("counters") or [0, 0]
    answers = host.get("answers") or [0, 0]
    compared = (
        ("stalls", res.get("stalls"), counters[0]),
        ("clip misses", res.get("clip_misses"), counters[1]),
        ("underruns", res.get("underruns"), 0),
        ("answers taken", res.get("answers_taken"), answers[0]),
    )
    for name, got, want in compared[0 if residency else 2 :]:
        if res and got is not None and int(got) != int(want):
            ends.setdefault(name, Class()).add(k, where, int(got) - int(want))
    docs = {n: {**c.doc(), "site_list": sorted(c.sites)} for n, c in sorted(ends.items())}
    return {
        "k": k,
        **cmp,
        "ends": docs,
        "exit": exit_code,
        "timed_out": timed_out,
        "error": error,
        "frames": int(res.get("frames", "0") or 0),
        "equal": cmp["divergence"] is None and not cmp["classes"] and not docs,
    }


# ---- the sessions folded -----------------------------------------------------------------------------------------


def summary(rows: Sequence[Mapping[str, Any]], sessions: int) -> dict[str, Any]:
    """The sessions' PPSSPP results folded: the sessions run and equal, the frames, the records paired, the CRCs
    compared and equal (the share), the divergences, the classes of difference and the ends over every session
    (occurrences, distinct sites, the largest, the first sites)."""
    diverge: dict[str, Class] = {}
    classes: dict[str, Class] = {}
    ends: dict[str, Class] = {}
    for r in rows:
        k = int(r["k"])
        d = r["divergence"]
        if d is not None:
            diverge.setdefault(f"{d['host']} -> {d['emu']}", Class()).add(k, str(d["site"]), int(d["index"]))
        for target, got in ((classes, r["classes"]), (ends, r["ends"])):
            for name, c in got.items():
                target.setdefault(name, Class()).merge(c)
    caps = sum(int(r["caps"]) for r in rows)
    caps_equal = sum(int(r["caps_equal"]) for r in rows)

    def docs(cs: Mapping[str, Class]) -> dict[str, Any]:
        return {n: c.doc() for n, c in sorted(cs.items(), key=lambda kv: -kv[1].n)}

    return {
        "sessions": sessions,
        "run": len(rows),
        "equal": sum(1 for r in rows if r["equal"]),
        "frames": sum(int(r["frames"]) for r in rows),
        "ops_paired": sum(int(r["paired"]) for r in rows),
        "caps_compared": caps,
        "caps_equal": caps_equal,
        "caps_equal_share": round(caps_equal / caps, 6) if caps else None,
        "divergences": docs(diverge),
        "classes": docs(classes),
        "ends": docs(ends),
    }


# ---- the chapter of the fan translation --------------------------------------------------------------------------


def chapter(rows: Sequence[Mapping[str, Any]], units: Mapping[int, str], hashes: Iterable[str]) -> dict[str, Any]:
    """The sessions that enter the units `hashes` (the fan translation's chapter: the game profile's KoHD files; `rows`
    as `wholegame.py ppsspp` writes them, `units` the package's unit index -> hash): per unit the sessions that enter
    it, those rooted at it, its ops paired between the runs, the sessions among them whose host run equals the
    timeline and whose EBOOT run equals the host run, the ends of the others, the pages shown with a glyph or a name
    plate outside its area (the host run's page checks)."""
    want = set(hashes)
    out: dict[str, Any] = {}
    for h in sorted(want):
        entering = [r for r in rows if any(units.get(int(u)) == h for u in r["emu"]["paired_by_unit"])]
        out[h] = {
            "sessions": len(entering),
            "rooted": sum(1 for r in entering if r.get("root") == h),
            "ops_paired": sum(
                int(n) for r in entering for u, n in r["emu"]["paired_by_unit"].items() if units.get(int(u)) == h
            ),
            "host_equal": sum(1 for r in entering if r["host"]["equal"]),
            "emu_equal": sum(1 for r in entering if r["emu"]["equal"]),
            "host_ends": sorted({str(r["host"]["end"]) for r in entering}),
            "pages_outside": sorted({p for r in entering for p in r["host"]["pages"]["outside_list"] if p[:16] == h}),
            "plates_outside": sorted({p for r in entering for p in r["host"]["pages"]["plate_list"] if p[:16] == h}),
        }
    return out
