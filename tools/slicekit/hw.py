# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The opening on the PSP (tools/slice.py hw: T-HOSTRUN on hardware, PLAN.md Stage 3): the frame-counter build's debug
channel (engine/tests/us_test_hwlink.h, whose header text is the format) read on the Mac. Its telemetry is parsed; its
op rows are compared with the converter's timeline, the VM's own ops stepped over, as T-HOSTRUN compares them, but
past every difference of names (lane HWRUN3: one early difference hid a whole run): the two sequences of ops are
aligned by unit and name (`compare`), each run of ops only one side has is a divergence listed with its site, and the
ops paired on both sides are compared by time: the equal share, the differences by op, and each change of the run's
offset from the timeline listed once with its site (a shift), as a divergence's, a player's (the op after one the
player ends: a click wait, a choice, a menu, whose press comes a frame or two after the oracle's) or the PSP's own; and
again re-anchored at each player's op and each divergence, so the re-anchored count shows only what the PSP changed
itself. The run's start state is the telemetry's `system` row: the timeline starts from a first boot's, and a run
from the card's system record (its seen flags hold frame yields, its global flags take other branches) is not one to
compare (`start`). Its frames are summed up: the missed vblanks, the held frames, the misses whose fence returned past
the vblank as the GE's or the CPU's by the lines measured where the CPU reached the fence (utsusemi-hwlink/2; a /1
row has only the fence flag, a coin when the CPU is the longer side: lane HITCHGE), the GE's and the CPU's display
lines, the CPU frames over the period by the phase that took them, the phases' and the threads' largest times, diag's
counters, the channel's own writes, and the save requests by the `save` rows (lane SAVEPRIO): each of the safe point's
saves of the system record, which play on, with its frames, the misses at its start and in the frames after it, and the
time other threads took from main's phases meanwhile. And the pad script that drives the opening from the title.
Nothing here holds game data: unit indices, hashes and numbers."""

from __future__ import annotations

import difflib
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from utsusemi.gen import ops as g
from utsusemi.gen import params as gp
from utsusemi.gen import vram as gv

from .expect import VM_OPS
from .hostrun import Run as HostRun
from .hostrun import _site

FORMAT = "utsusemi-hwlink/2"
FORMATS = ("utsusemi-hwlink/1", FORMAT)  # /1 rows (the r38 run's) lack the CPU's line, the phases and the run times
LINES = 286  # display lines a frame (the PSP's 272 shown and its blanking)
PHASES = ("input", "loader", "step", "effects", "ui", "draw")  # app.h us_app_phase_t
THREADS = ("main", "loader", "audio")
DRAW_PARTS = ("plan", "layers", "composite", "effects", "window")  # render.h us_render_part_t
# the rows of numbers only, by their word: the Telemetry list they go to and their fields with the word
NUMBER_ROWS = {
    "press": ("presses", 4),
    "io": ("ios", 4),
    "draw": ("draws", 2 + len(DRAW_PARTS)),
    "ustart": ("ustarts", 3),
}
TELEMETRY = Path("hwlink") / "telemetry.txt"
HL_BMP_HEAD = 54  # a frame dump's BMP header (us_test_hwlink.h), then 24-bit rows of the screen
SCREEN_W, SCREEN_H = gv.SCREEN[0], gv.SCREEN[1]
# the frame row's flags (us_test_hwlink.h HL_F_*; tools/tests/test_hw.py holds the two equal)
FLAGS = {
    "SESSION": 0x01,
    "HELD": 0x02,
    "DRAWN": 0x04,
    "FENCE": 0x08,
    "STALE": 0x10,
    "RACE": 0x20,
    "WAITING": 0x40,
    "SCRIPT": 0x80,
}
# the ops the player ends (spec/bytecode.toml waits = "player"), less MSG, which auto mode ends by time (a reading
# without auto mode, window.py's held one, ends each MSG at a key: PRESSED_OPS)
PLAYER_OPS = frozenset(c.SPEC.name for c in g.OPS.values() if c.SPEC.waits == "player") - {"MSG"}
PRESSED_OPS = PLAYER_OPS | {"MSG"}
# the `save` rows' kinds (us_test_hwlink.h): app's own request (the boot's load, END's save: the clocks held), ui's the
# player waits for (a screen up), ui's that plays on (the safe point's save of the system record, in the background)
SAVE_KINDS = ("app", "player", "background")
# the frames from a background save's start (its own included) whose misses are counted as near it: the window the PSP
# opening runs' misses were put to the autosave in (lane SWAYSTART's 62 % of a run's misses), and lane SAVEPRIO's probe
SAVE_NEAR = 45
# why a background save's utility run started in a frame (the `ustart` rows, us_test_hwlink.h hl_ustart_kind_t; save.h
# us_save_starts_t, ruling LR-296): on a still frame, urged by what waits for it, at the still wait's bound
USTART_KINDS = ("still", "urged", "bound")
# the scene time a still start's word covers (spec/modules.toml runtime.save.params.still_horizon_frames vblanks)
STILL_HORIZON_US = gp.RUNTIME_SAVE_PARAMS_STILL_HORIZON_FRAMES * 16683
# the host model's runs of frames showing one picture (hostrun's `still` lines: their first and last drawn times, us)
Still = Sequence[tuple[int, int]]
LIST_MAX = 100  # the divergences and the shifts listed (all are counted)
NAMES_MAX = 8  # a divergence's ops named on each side
Op = tuple[int, int, str, int, int]


@dataclass(frozen=True)
class Frame:
    n: int
    elapsed: int
    scene_us: int
    ops: int
    unit: int
    word: int
    stalls: int
    clip_misses: int
    underruns: int
    kick: int
    vbl: int
    done: int
    flags: int
    end_vbl: int | None = None  # the CPU at the fence (utsusemi-hwlink/2): vblanks after the hand-over and the line
    end: int | None = None
    phase_us: tuple[int, ...] = ()  # app.h us_app_phase_t's wall times
    run_us: tuple[int, ...] = ()  # the main, loader and audio threads' run time since the row before


@dataclass
class Telemetry:
    format_ok: bool = False
    frames: list[Frame] = field(default_factory=list)
    ops: list[Op] = field(default_factory=list)
    presses: list[tuple[int, int, int]] = field(default_factory=list)  # frame, buttons, script line
    ios: list[tuple[int, int, int]] = field(default_factory=list)  # frame, bytes, us
    saves: list[tuple[int, int, int]] = field(default_factory=list)  # frame, kind (SAVE_KINDS), 1 started / 0 ended
    ustarts: list[tuple[int, int]] = field(default_factory=list)  # frame, why (USTART_KINDS): a background run's start
    dumps: list[int] = field(default_factory=list)
    # the `draw` rows (a heavy draw's parts, us_test_hwlink.h HL_DRAW_ROW_US): frame, then the us of DRAW_PARTS
    draws: list[tuple[int, ...]] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    end: int | None = None
    # the `quiet` row (INV-SYS-10): the exit path's microseconds after the QUIT, the files open at the QUIT, 1 the
    # loader parked, the files open at the exit, 1 the mixer's thread still running
    quiet: tuple[int, int, int, int, int] | None = None
    # the `link` row of a link run's end (engine/tests/psp/linkend.h; ruling LR-257): the way (1 unload, 2 park), 1
    # when everything was given back without error, the files open, the module's threads left, 1 the partition as before
    link: tuple[int, int, int, int, int] | None = None
    system: int | None = None  # the `system` row: 1 the card's system record was loaded, 0 a first boot's state
    started: tuple[int, int, int] | None = None  # the `start` row: frame, root unit, entry state's variables
    bad: int = 0  # rows that do not parse

    def add(self, line: str) -> None:
        x = line.split()
        if not x:
            return
        try:
            if x[0] in FORMATS and len(x) == 1:
                self.format_ok = True
            elif x[0] == "frame" and len(x) in (14, 14 + 2 + len(PHASES) + len(THREADS)):
                self.frames.append(_frame([int(n) for n in x[1:]]))
            elif x[0] == "op" and len(x) == 6:
                self.ops.append((int(x[1]), int(x[2]), x[3], int(x[4]), int(x[5])))
            elif x[0] in NUMBER_ROWS and len(x) == NUMBER_ROWS[x[0]][1]:  # rows of numbers only, kept as they are
                getattr(self, NUMBER_ROWS[x[0]][0]).append(tuple(int(n) for n in x[1:]))
            elif x[0] == "save" and len(x) == 4 and int(x[2]) < len(SAVE_KINDS) and x[3] in ("0", "1"):
                self.saves.append((int(x[1]), int(x[2]), int(x[3])))
            elif x[0] == "dump" and len(x) == 2:
                self.dumps.append(int(x[1]))
            elif x[0] == "stop" and len(x) == 3:
                self.stops.append(f"{x[1]} {x[2]}")
            elif x[0] == "end" and len(x) == 2:
                self.end = int(x[1])
            elif x[0] in ("quiet", "link") and len(x) == 7:  # the run's end: its exit path, a link run's giving back
                v = [int(n) for n in x[2:]]
                setattr(self, x[0], (v[0], v[1], v[2], v[3], v[4]))
            elif x[0] == "system" and len(x) == 3 and x[2] in ("0", "1"):
                self.system = int(x[2])
            elif x[0] == "start" and len(x) == 4:
                self.started = (int(x[1]), int(x[2]), int(x[3]))
            else:
                self.bad += 1
        except ValueError:
            self.bad += 1


def _frame(v: Sequence[int]) -> Frame:
    """A frame row's numbers: a utsusemi-hwlink/1 row's thirteen, or /2's with the CPU's line, the phases and the
    threads' run times."""
    f = Frame(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9], v[10], v[11], v[12])
    if len(v) == 13:
        return f
    k = 15 + len(PHASES)
    return replace(f, end_vbl=v[13], end=v[14], phase_us=tuple(v[15:k]), run_us=tuple(v[k : k + len(THREADS)]))


def parse(lines: Sequence[str]) -> Telemetry:
    t = Telemetry()
    for line in lines:
        t.add(line)
    return t


def start(t: Telemetry) -> str:
    """The session's start state by the `system` row: "first boot" (the timeline's), "the card's system record", or
    "unknown" (no row: a build before lane HWRUN3)."""
    return {None: "unknown", 0: "first boot", 1: "the card's system record"}[t.system]


class Stream:
    """The op rows as they arrive: kept for `compare`, the first difference of names in order said at once. `host`: the
    host run's ops of the same package (RUN/hostrun.txt), which give the timeline's steps their words."""

    def __init__(
        self, steps: Sequence[Mapping[str, Any]], units: Mapping[int, str], host: Sequence[Op] | None = None
    ) -> None:
        self.want = [w for w in steps if w["op"] not in VM_OPS]
        self.units = units
        self.host = host
        self.got: list[Op] = []
        self.said = False

    def feed(self, op: Op) -> str | None:
        """One op row; a line to show at the first difference of names in order (the comparison goes on past it)."""
        if op[2] in VM_OPS:
            return None
        k = len(self.got)
        self.got.append(op)
        if self.said or k >= len(self.want) or op[2] == self.want[k]["op"]:
            return None
        self.said = True
        w = self.want[k]
        return f"diverged at op {k}: runtime {op[2]}, timeline {w['op']} at {_site(w)} (compared on past it)"

    def result(self) -> dict[str, Any]:
        return compare(self.got, self.want, self.units, self.host)


@dataclass
class _Times:
    """The ops whose start or end differ, by op name: how many, the largest difference, the first one's site."""

    ops: Counter[str] = field(default_factory=Counter)
    worst: dict[str, int] = field(default_factory=dict)
    first: dict[str, dict[str, Any]] = field(default_factory=dict)
    equal: int = 0

    def count(self, k: int, name: str, ds: int, de: int, w: Mapping[str, Any]) -> None:
        if not ds and not de:
            self.equal += 1
            return
        self.ops[name] += 1
        self.worst[name] = max(self.worst.get(name, 0), abs(ds), abs(de))
        self.first.setdefault(name, {"index": k, "site": _site(w), "start_us": ds, "end_us": de})

    def table(self) -> dict[str, Any]:
        return {n: {"ops": v, "worst_us": self.worst[n], "first": self.first[n]} for n, v in sorted(self.ops.items())}


def _words(want: Sequence[Mapping[str, Any]], host: Sequence[Op] | None) -> list[int] | None:
    """The timeline's steps' words: the host run's ops' (the VM's own stepped over) when they pair with the steps one
    to one by name (T-HOSTRUN's equal trace), else None."""
    ops = [o for o in host or () if o[2] not in VM_OPS]
    if not ops or [o[2] for o in ops] != [str(w["op"]) for w in want]:
        return None
    return [o[1] for o in ops]


def _keys(
    got: Sequence[Op], want: Sequence[Mapping[str, Any]], units: Mapping[int, str], host: Sequence[Op] | None
) -> tuple[list[tuple[str, int, str]], list[tuple[str, int, str]], bool]:
    """The two sequences `compare` aligns: (unit, word, name) where the host run gives the steps their words, else
    (unit, 0, name); whether by word."""
    words = _words(want, host)
    a = [(units.get(o[0], "?"), o[1] if words else 0, o[2]) for o in got]
    b = [(str(w["u"]), words[j] if words else 0, str(w["op"])) for j, w in enumerate(want)]
    return a, b, words is not None


def matching(
    got: Sequence[Op], want: Sequence[Mapping[str, Any]], units: Mapping[int, str], host: Sequence[Op] | None = None
) -> list[tuple[int, int]]:
    """The pairs `compare` compares (the VM's own ops already stepped over on both sides): (run index, step index)."""
    a, b, _ = _keys(got, want, units, host)
    out: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out += zip(range(i1, i2), range(j1, j2), strict=True)
    return out


def compare(
    got: Sequence[Op],
    want: Sequence[Mapping[str, Any]],
    units: Mapping[int, str],
    host: Sequence[Op] | None = None,
    players: frozenset[str] = PLAYER_OPS,
) -> dict[str, Any]:
    """The runtime's ops (the VM's own stepped over) against the timeline's steps (see the module text): aligned by
    unit, word and name where the host run (`host`, `_words`) gives the steps their words, else by unit and name (two
    ops of one name side by side are then told apart by order alone), with difflib's matching blocks (no junk
    heuristic); each run of ops one side alone has a divergence (its
    timeline index, the runtime's, both sides' names, the timeline's site there), each pair compared by its start and
    end, absolutely and re-anchored (at the end of each op the player ends, `players`, and at the first pair after a
    divergence), each change of
    the run's start offset from the timeline's a shift (its timeline index, site, op, the new offset, the change, and
    after what: "player", "divergence" or "" for the PSP's own)."""
    a, b, words = _keys(got, want, units, host)
    absolute, again = _Times(), _Times()
    divs: list[dict[str, Any]] = []
    shifts: list[dict[str, Any]] = []
    own = player_ops = 0
    offset = anchor = 0  # the run's start less the timeline's at the last pair; the re-anchored offset
    after = ""  # what the next pair follows: a player's op, a divergence
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            at = want[j1] if j1 < len(want) else want[-1] if want else {"u": "-", "src": None}
            divs.append(
                {
                    "index": j1,
                    "runtime_index": i1,
                    "timeline": [x[2] for x in b[j1:j2][:NAMES_MAX]],
                    "runtime": [x[2] for x in a[i1:i2][:NAMES_MAX]],
                    "site": _site(at),
                }
            )
            after = "divergence"
            continue
        for i, j in zip(range(i1, i2), range(j1, j2), strict=True):
            op, w = got[i], want[j]
            ds, de = op[3] - int(w["us"]), op[4] - int(w["end"])
            absolute.count(j, op[2], ds, de, w)
            if after == "divergence":
                anchor = ds
            if ds != offset:
                shifts.append(
                    {"index": j, "site": _site(w), "op": op[2], "offset_us": ds, "by_us": ds - offset, "after": after}
                )
                own += 0 if after else 1
                offset = ds
            player = op[2] in players  # its end is the player's press: not the PSP's to match
            again.count(j, op[2], ds - anchor, 0 if player else de - anchor, w)
            after = ""
            if player:
                anchor, after, player_ops = de, "player", player_ops + 1
    paired = absolute.equal + sum(absolute.ops.values())
    same = not divs and len(got) == len(want)
    return {
        "runtime_ops": len(got),
        "timeline_ops": len(want),
        "aligned_by": "word" if words else "name",
        "compared": paired,
        "equal": same and not absolute.ops,
        "equal_ops": absolute.equal,
        "equal_share": round(absolute.equal / len(want), 4) if want else 0.0,
        "divergences": len(divs),
        "first_divergence": divs[0] if divs else None,
        "divergence_list": divs[:LIST_MAX],
        "shifts": len(shifts),
        "own_shifts": own,
        "shift_list": shifts[:LIST_MAX],
        "time_differences": absolute.table(),
        "player_ops": player_ops,
        "reanchored_differences": again.table(),
        "reanchored_equal": same and not again.ops,
        "reanchored_equal_ops": again.equal,
        "reanchored_share": round(again.equal / len(want), 4) if want else 0.0,
    }


def _p99(values: Sequence[int]) -> int:
    s = sorted(values)
    return s[min(len(s) - 1, (len(s) * 99) // 100)] if s else 0


def ge_longer(f: Frame) -> bool:
    """Whether the frame's GE was its longer side. A utsusemi-hwlink/2 row says where the CPU reached the fence: the GE
    was longer when the fence returned more than a line after that (one line moves during the fence's own calls: the
    flag below is a coin when the CPU is the longer side, lane HITCHGE). A /1 row has only that flag (FENCE: the fence's
    line moved)."""
    if f.end is None or f.end_vbl is None:
        return bool(f.flags & FLAGS["FENCE"])
    return (f.vbl - f.end_vbl) * LINES + f.done - f.end > 1


def cpu_lines(f: Frame) -> int | None:
    """The lines from the hand-over to the CPU at the fence (a /2 row), None where the row does not say."""
    return None if f.end is None or f.end_vbl is None else f.end_vbl * LINES + f.end - f.kick


def _within(still: Still, a: int, b: int) -> bool:
    """Whether every frame drawn from scene time `a` to `b` lies in one of the host model's runs of one picture."""
    return any(lo <= a and b <= hi for lo, hi in still)


def still_miss(by_n: Mapping[int, Frame], f: Frame, still: Still) -> bool:
    """Whether the missed frame row `f` is one the screen does not show (ruling LR-296): a row's scene time is the next
    frame's, so the frames from row n-3's scene time to row n's (the frame shown again, the late one, the skipped
    vblank's, the next) lie in one run of the host model's (`still`); a row whose third row before is missing is not."""
    before = by_n.get(f.n - 3)
    return before is not None and _within(still, before.scene_us, f.scene_us)


def frames(t: Telemetry, still: Still | None = None) -> dict[str, Any]:
    """The frames summed up (the session's alone where a reading frame matters). A frame's fence returns once the list
    handed over at its start is drawn and the CPU has built the next: at line `done`, `vbl` vblanks after the hand-over.
    A utsusemi-hwlink/2 row also gives where the CPU reached the fence (`ge_longer`, `cpu_lines`): the CPU's lines are
    measured, the GE's are the fence's where it waited past them, a miss is the GE's or the CPU's by them, and a CPU
    frame over the period is put to the phase that took longest (app.h us_app_phase_t), with each phase's and thread's
    largest time. A /1 row (the r38 run's) has only the fence flag: a frame is the GE's when it is set, and the lines
    inside the period are the GE's or the CPU's by it (`lines_from` says which)."""
    every = [f for f in t.frames if f.flags & FLAGS["SESSION"]]
    held = dump_held(t)
    ses = [f for f in every if f.n not in held]  # a frame dump's hold is no frame of the session's (dump_held)
    measured = bool(ses) and all(f.end is not None for f in ses)
    if measured:
        ge = [f.vbl * LINES + f.done - f.kick for f in ses if ge_longer(f)]
        cpu = [n for f in ses if not ge_longer(f) and (n := cpu_lines(f)) is not None]
    else:
        within = [f for f in ses if f.vbl == 0 and f.done >= f.kick]  # the fence returned inside the period
        ge = [f.done - f.kick for f in within if ge_longer(f)]
        cpu = [f.done - f.kick for f in within if not ge_longer(f)]
    cpu_over = [f for f in ses if f.vbl > 0 and not ge_longer(f)]
    by_phase = Counter(PHASES[max(range(len(PHASES)), key=lambda k: f.phase_us[k])] for f in cpu_over if f.phase_us)
    io_frames = {fr for fr, _, _ in t.ios}
    last = t.frames[-1] if t.frames else None
    return {
        "frames": len(t.frames),
        "session_frames": len(every),
        "dump_held": len(every) - len(ses),
        "lines_from": "measured" if measured else "fence flag",
        "missed": sum(1 for f in ses if f.elapsed > 1),
        "dropped_vblanks": sum(f.elapsed - 1 for f in ses if f.elapsed > 1),
        "worst_elapsed": max((f.elapsed for f in ses), default=0),
        "held": sum(1 for f in every if f.flags & FLAGS["HELD"]),
        "fence_waits": sum(1 for f in ses if f.flags & FLAGS["FENCE"]),
        "past_vblank": sum(1 for f in ses if f.vbl > 0),
        "ge_over": sum(1 for f in ses if f.vbl > 0 and ge_longer(f)),
        "cpu_over": len(cpu_over),
        "ge_lines_max": max(ge, default=0),
        "ge_lines_p99": _p99(ge),
        "cpu_lines_max": max(cpu, default=0),
        "cpu_lines_p99": _p99(cpu),
        "cpu_over_by_phase": dict(sorted(by_phase.items())),
        "phase_us_max": {p: max((f.phase_us[k] for f in ses if f.phase_us), default=0) for k, p in enumerate(PHASES)},
        "run_us_max": {n: max((f.run_us[k] for f in ses if f.run_us), default=0) for k, n in enumerate(THREADS)},
        "stale": sum(1 for f in every if f.flags & FLAGS["STALE"]),
        "stalls": last.stalls if last else 0,
        "clip_misses": last.clip_misses if last else 0,
        "underruns": last.underruns if last else 0,
        "presses": len(t.presses),
        "dumps": t.dumps,
        "io_writes": len(t.ios),
        "io_bytes": sum(b for _, b, _ in t.ios),
        "io_us_max": max((us for _, _, us in t.ios), default=0),
        "missed_after_io": sum(1 for f in ses if f.elapsed > 1 and f.n - 1 in io_frames),
        "stops": t.stops,
        "end": t.end,
        "quiet": quiet(t),
        "link": link(t),
        "bad_rows": t.bad,
        "saves": saves(t, still),
    } | ({} if still is None else _still_class(t, ses, still))


def accepted_sites(cost: Mapping[str, Any]) -> set[str]:
    """The sites a package's cost.json accepts over the budget: the owner's (`accepted_by_owner`, his decisions 2.1 and
    3.1) and those awaiting his open decision (`owner_pending`)."""
    rows = [*cost.get("accepted_by_owner", []), *cost.get("owner_pending", [])]
    return {f"{r['file_hash']}:{int(r['src'], 16):#x}" for r in rows}


def judged_frames(
    t: Telemetry, host: HostRun | None, closure: tuple[Set[str], Mapping[int, str]] | None = None
) -> dict[str, Any]:
    """The run's frames as the judges sum them (`frames`; tools/slice.py's and tools/window.py's one path, record 505):
    with the host run's model where it printed its check (`still` runs, ruling LR-296), a missed frame whose screen did
    not move classed apart, and play's still word against that model (`stillcheck`). With `closure` (the sites the
    package accepts, `accepted_sites`, and each missed row's site, `slicekit.windowcheck.miss_sites`) Stage 3's
    criterion under the owner's decisions 2.1 and 3.1, read, not computed by hand (ruling LR-318): the misses that are
    still first, then those at an accepted site (`missed_accepted`), those at another site (`missed_unaccepted`, each
    as [row, site]) and those no site took (`missed_unattributed`, each its row: a frame no offset puts at a site, a
    held or skip run's with no sourced run of its code, ruling LR-319; before the first drawn op, past the last, in a
    write's span), the four summing to `missed`."""
    still = host.still if host is not None and host.stillcheck is not None else None
    doc: dict[str, Any] = {"frames": frames(t, still)}
    if host is not None and host.stillcheck is not None:
        called, changed, runs = host.stillcheck
        doc["stillcheck"] = {"called_still": called, "changed_within_horizon": changed, "still_runs": runs}
    if closure is not None:
        doc["frames"] |= _closure(t, still, *closure)
    return doc


def _closure(t: Telemetry, still: Still | None, accepted: Set[str], sites: Mapping[int, str]) -> dict[str, Any]:
    """`judged_frames`' closure over the session's misses as `frames` counts them."""
    held = dump_held(t)
    by_n = {f.n: f for f in t.frames}
    missed = [f for f in t.frames if f.flags & FLAGS["SESSION"] and f.n not in held and f.elapsed > 1]
    calm = {f.n for f in missed if still is not None and still_miss(by_n, f, still)}
    rest = [f for f in missed if f.n not in calm]
    unattributed = [f.n for f in rest if f.n not in sites]
    unaccepted = [[f.n, sites[f.n]] for f in rest if f.n in sites and sites[f.n] not in accepted]
    return {"missed_accepted": len(rest) - len(unaccepted) - len(unattributed), "missed_unaccepted": len(unaccepted),
            "unaccepted": unaccepted[:LIST_MAX], "missed_unattributed": len(unattributed),
            "unattributed": unattributed[:LIST_MAX]} | ({} if still is not None else {"missed_still": 0})  # fmt: skip


def _still_class(t: Telemetry, ses: Sequence[Frame], still: Still) -> dict[str, int]:
    """The session's misses by the host model (ruling LR-296): `missed_still`, whose screen did not move (their own
    class, not a visible drop: `still_miss`), and the visible ones."""
    by_n = {f.n: f for f in t.frames}
    missed = [f for f in ses if f.elapsed > 1]
    calm = sum(1 for f in missed if still_miss(by_n, f, still))
    return {"missed_still": calm, "missed_visible": len(missed) - calm}


def dump_held(t: Telemetry) -> frozenset[int]:
    """The frames a frame dump holds (lane PERFIO, ruling LR-299): main waits in the dump's frame while the channel's
    writer makes the picture from the frame on screen (a build before it wrote the picture there itself), so the next
    frame's row carries the hold's vblanks and its CPU time, and the dump's frame's GE is measured by that row. Both are
    left out of the frames' counts and times (`frames`) and of every site's (`slicekit.windowcheck.sites`): a dump is
    the owner's ask, not the session's work."""
    return frozenset(n + k for n in t.dumps for k in (0, 1))


def quiet(t: Telemetry) -> dict[str, Any] | None:
    """How the run left (the `quiet` row, INV-SYS-10; ruling LR-256): the exit path's microseconds after the QUIT, the
    files open at the QUIT, whether the loader parked, the files and the mixer at the exit, and whether nothing of the
    program was left inside a firmware call; None without the row (a build before it, or no QUIT)."""
    if t.quiet is None:
        return None
    us, files_at_quit, parked, files, mixer = t.quiet
    return {"us": us, "files_at_quit": files_at_quit, "parked": parked == 1, "files": files, "mixer": mixer == 1,
            "quiet": parked == 1 and files == 0 and mixer == 0}  # fmt: skip


LINK_WAYS = {1: "unloaded", 2: "parked"}  # linkend.h le_way_t's link-run ways


def link(t: Telemetry) -> dict[str, Any] | None:
    """How a link run ended (the `link` row; ruling LR-257): its way ("unloaded", "parked"), whether everything was
    given back without error, the files open, the module's threads left, whether the user partition is as before boot,
    and whether all of it is clean; None without the row (no link run, or a build before it)."""
    if t.link is None:
        return None
    way, given, files, left, mem_back = t.link
    clean = way == 1 and given == 1 and files == 0 and left == 0 and mem_back == 1
    return {"way": LINK_WAYS.get(way, str(way)), "given": given == 1, "files": files, "threads_left": left,
            "mem_back": mem_back == 1, "clean": clean}  # fmt: skip


def saves(t: Telemetry, still: Still | None = None) -> dict[str, Any]:
    """The save requests by the `save` rows: how many of each kind started; and each background save (the safe point's
    save of the system record, which plays on: lane SAVEPRIO's probe) from the frame it started in (its record built
    and the utility started in that frame's ui phase) to the frame whose overlay saw it end: its frames, its vblanks
    after its start frame, whether its start frame missed its vblank (main's own work there: the record and the start),
    the misses in the SAVE_NEAR - 1 frames after it (the utility's threads at work), the time other threads took from
    main's phases in those frames (each frame's phase walls less main's run time), and the residency stalls diag
    counted while it ran; summed up, an unfinished one (no end row) counted apart."""
    by_n = {f.n: f for f in t.frames}
    started = Counter(SAVE_KINDS[k] for _, k, on in t.saves if on)
    open_at: int | None = None
    spans: list[tuple[int, int | None]] = []
    for n, k, on in t.saves:
        if SAVE_KINDS[k] != "background":
            continue
        if on:
            open_at = n
        elif open_at is not None:
            spans.append((open_at, n))
            open_at = None
    if open_at is not None:
        spans.append((open_at, None))

    def missed(n: int) -> int:
        f = by_n.get(n)
        return 1 if f is not None and f.elapsed > 1 else 0

    def taken(n: int) -> int:
        f = by_n.get(n)
        return max(0, sum(f.phase_us) - f.run_us[0]) if f is not None and f.phase_us and f.run_us else 0

    def host_still(n: int) -> bool:  # the frames a start in frame n covers lie in one run (its drawn time: row n-1's)
        before = by_n.get(n - 1)
        if still is None or before is None:
            return False
        return _within(still, before.scene_us, before.scene_us + STILL_HORIZON_US)

    each = []
    for s, e in spans:
        after = range(s + 1, s + SAVE_NEAR)
        row: dict[str, Any] = {
            "start": s,
            "end": e,
            "missed_at_start": missed(s),
            "missed_after": sum(missed(n) for n in after),
            "taken_after_us": sum(taken(n) for n in after),
            "ustarts": [(n, USTART_KINDS[k]) for n, k in t.ustarts if s < n and (e is None or n <= e)],
        }
        if still is not None:
            row["missed_after_still"] = sum(missed(n) for n in after if n in by_n and still_miss(by_n, by_n[n], still))
            row["starts_host_still"] = sum(1 for n, _ in row["ustarts"] if host_still(n))
        if e is not None:
            row["frames"] = e - s
            row["vblanks"] = sum(by_n[n].elapsed for n in range(s + 1, e + 1) if n in by_n)
            if s in by_n and e in by_n:
                row["stalls"] = by_n[e].stalls - by_n[s].stalls
        each.append(row)
    done = [r for r in each if r["end"] is not None]
    vbl = sorted(r["vblanks"] for r in done)
    return {
        "started": {k: started.get(k, 0) for k in SAVE_KINDS},
        "background": len(each),
        "unfinished": len(each) - len(done),
        "missed_at_start": sum(r["missed_at_start"] for r in each),
        "missed_after": sum(r["missed_after"] for r in each),
        "missed_near": sum(r["missed_at_start"] + r["missed_after"] for r in each),
        "taken_after_us": sum(r["taken_after_us"] for r in each),
        "vblanks_p50": vbl[len(vbl) // 2] if vbl else 0,
        "vblanks_max": vbl[-1] if vbl else 0,
        "stalls": sum(r.get("stalls", 0) for r in done),
        "ustarts": {k: sum(1 for _, w in t.ustarts if USTART_KINDS[w] == k) for k in USTART_KINDS},
        "each": each[:LIST_MAX],
    } | (
        {}
        if still is None
        else {
            "missed_after_still": sum(r["missed_after_still"] for r in each),
            "starts_host_still": sum(r["starts_host_still"] for r in each),
        }
    )


def opening_script(stop_ops: int, limit_frames: int, title_frames: int = 60) -> str:
    """The pad script of the opening: a first boot (the card's system record unread: the timeline's start, lane
    HWRUN3), New game from the title `title_frames` frames after it shows, auto mode at the
    session's first input (the oracle's), each wait for the player confirmed at once (a standing rule: a choice's top
    option, where ui's cursor starts, the owner's rule of ruling LR-153 and the oracle's first; a menu's first offered
    button), QUIT once the run's op count reaches the timeline's (`stop_ops`, the VM's own ops included), and at
    `limit_frames` frames whatever happens. engine/tests/test_app_end.c drives a choice on the product's path with the
    same rules (us_test_hwlink.h HL_OPENING_RULES)."""
    return (
        "utsusemi-pad/1\n"
        "# the opening (tools/slice.py hw): a first boot, New game, auto mode, each choice's top option, the end\n"
        "boot first\n"
        f"title {title_frames} CONFIRM\n"
        "session 0 L\n"
        "wait 0 CONFIRM\n"
        f"op {stop_ops} QUIT\n"
        f"frame {limit_frames} QUIT\n"
    )


def tail(path: Path, seconds: float, quiet: float = 15.0) -> Iterator[str]:
    """The lines of a file another program is writing, as they are completed, until it ends with an `end` or a `stop`
    row, `seconds` pass (0: no limit) or, once it has begun, nothing new comes for `quiet` seconds (the channel writes
    at least once a second while its program runs: a silence is a program that faulted, hung or was reset)."""
    deadline = time.monotonic() + seconds if seconds > 0 else float("inf")
    pos, rest, last = 0, "", float("inf")
    while time.monotonic() < deadline and (last == float("inf") or time.monotonic() - last < quiet):
        if path.is_file():
            with path.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(pos)
                data = f.read()
                pos = f.tell()
            if data:
                last = time.monotonic()
            lines = (rest + data).split("\n")
            rest = lines.pop()
            for line in lines:
                yield line
                if line.startswith(("end ", "stop ")):
                    return
        time.sleep(0.2)


def perf_record(folder: Path) -> dict[str, str]:
    """perf.txt's fields in a channel folder (the build's counters and the newest end record: why the run ended, its
    error, its last op's unit, file hash and word; numbers and hashes only), {} when it has none."""
    path = folder / "perf.txt"
    if not path.is_file():
        return {}
    return dict(x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x)


def mechanics(folder: Path, presses: int, dumps: int, direct: int | None = None, linked: bool = False) -> list[str]:
    """The channel's own working in a finished channel folder (the gate's PPSSPP run of the frame-counter build; any
    run's folder): one line per problem, none when the telemetry begins with its format, has no malformed or stop row,
    a frame row for every frame up to its `end` row and before it the `quiet` row of a run that left through the exit
    path (INV-SYS-10: the loader parked, no file open, the mixer's thread returned) and, with `linked`, the `link` row
    of a link run that gave everything back and unloaded itself (ruling LR-257), at least `presses` scripted
    presses, a session the presses started (with `direct`, the pad script's `session <root>`: its `start` row naming
    that root, the title's presses none) and its ops, the system row of a first boot, `dumps` frame dumps each a whole
    BMP of the screen, the dump request consumed, perf.txt's channel counters clean (no bad pad line, no row
    dropped, no file or link call main made while a session played: the build's watch, lane PERFIO), and the cache's
    pool the planned one (`pool_blocks`: the converter plans for exactly the budget's pool, ruling LR-301)."""
    path = folder / TELEMETRY
    if not path.is_file():
        return [f"{path}: missing"]
    lines = path.read_text(encoding="utf-8").splitlines()
    t = parse(lines)
    out = _rows(lines, t, presses)
    ended = link(t)
    if linked and (ended is None or not ended["clean"]):
        out.append(f"telemetry: the link run did not give everything back and unload itself (LR-257): link {ended}")
    if direct is not None and (t.started is None or t.started[1] != direct):
        out.append(f"telemetry: no start row of unit {direct} (the pad script's session did not start directly)")
    if len(t.dumps) != dumps:
        out.append(f"telemetry: {len(t.dumps)} dumps, want {dumps}")
    want = HL_BMP_HEAD + SCREEN_W * 3 * SCREEN_H
    for n in t.dumps:
        pic = folder / "hwlink" / f"dump_{n}.bmp"
        if not pic.is_file() or pic.stat().st_size != want or pic.read_bytes()[:2] != b"BM":
            out.append(f"{pic.name}: not a {want}-byte BMP")
    if (folder / "dump.req").exists():
        out.append("dump.req: not consumed")
    perf = perf_record(folder)
    for key in ("hwlink_bad_lines", "hwlink_dropped"):
        if perf.get(key) != "0":
            out.append(f"perf.txt: {key}={perf.get(key)}")
    if perf.get("pool_blocks") != str(gp.BUDGET_POOL_BLOCKS):
        out.append(f"perf.txt: pool_blocks={perf.get('pool_blocks')}, not the planned {gp.BUDGET_POOL_BLOCKS} (LR-301)")
    if perf.get("hwlink_main_io") != "0":
        out.append(
            f"perf.txt: hwlink_main_io={perf.get('hwlink_main_io')}: main's file or link calls while a session played,"
            f" the first after frame {perf.get('hwlink_main_io_frame')} ({perf.get('hwlink_main_io_sites')})"
        )
    return out


def _rows(lines: Sequence[str], t: Telemetry, presses: int) -> list[str]:
    """`mechanics`' problems of the telemetry's rows themselves."""
    out = []
    if not lines or lines[0] not in FORMATS:
        out.append(f"telemetry: first line is not {FORMAT}")
    if t.bad:
        out.append(f"telemetry: {t.bad} malformed rows")
    out += [f"telemetry: stopped: {s}" for s in t.stops]
    if t.end is None:
        out.append("telemetry: no end row (the script's QUIT did not complete)")
    elif [f.n for f in t.frames] != list(range(t.end + 1)):
        out.append(f"telemetry: the frame rows are not frames 0 to {t.end} in order")
    left = quiet(t)
    if t.end is not None and (left is None or not left["quiet"]):
        out.append(f"telemetry: the run did not leave through the exit path (INV-SYS-10): quiet {left}")
    if len(t.presses) < presses:
        out.append(f"telemetry: {len(t.presses)} scripted presses, want at least {presses}")
    if not any(f.flags & FLAGS["SESSION"] for f in t.frames):
        out.append("telemetry: no session frame (the presses did not start a session)")
    if not t.ops:
        out.append("telemetry: no op rows")
    if t.system is None:
        out.append("telemetry: no system row")
    elif t.system:
        out.append("telemetry: the session started from the card's system record (the pad script's boot first)")
    return out
