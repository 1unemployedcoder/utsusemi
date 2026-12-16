# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A session window's run checked (tools/window.py `hw`, `ppsspp`, `same`; ruling LR-199): the frame-counter build's pad
script that starts the session directly (us_test_hwlink.h: `session <root>`, the entry state's `var` lines, auto mode,
each wait confirmed, QUIT at the run's last op and at a frame limit); the run's frames put to the sites the model
prices and measured against its prediction; and two runs' channel folders compared (a session started directly
against the same session reached from New game: the op rows, and the frame dumps taken at the same session frames).

A frame row of utsusemi-hwlink/2 measures the CPU's frame (the lines to the fence) and the GE's draw of the frame
before it (the list handed over at its start, complete when the fence returned: `slicekit.hw.ge_longer`); so a row's
GE time is its predecessor's frame, and a frame whose CPU was the longer side bounds its GE from above only. A frame is
the site's whose op last started at or before the scene time it shows, among the sites the model draws frames at in
that session (an op that changes nothing on screen draws what was drawn: `ir.cost`'s items), the op rows paired with the
timeline's steps as `slicekit.hw.compare` pairs them, on the run's own clock (each paired op's start as the run ran
it). A row over its vblank is a miss of the frame whose work overran: the GE's (the GE the longer side) the frame's
whose list it drew, the CPU's its own. This is the one frame-to-site attribution (`sites`): the run judge's and
tools/sitetimes.py's, which writes the measured times the cost pass reads (lane COSTLOOP, record 470: a second one put
a sixth of a run's misses on other sites). Per site: its frames, the GE's most and p99 where measured, the CPU's most,
its misses and the GE's among them; the verdict against the model's price there: within LR-193's band (±15 %), the
model under- or over-pricing, or unmeasured (every frame CPU-bound above the price); and what the run decides against
the budget as the cost pass does (`utsusemi.ir.pricing.measured_over`: its GE p99 or its GE's misses over the budget)
and an asker's band (lane COSTFIT's sites the model cannot decide). A build whose channel wrote beside the GE (perf.txt
without `hwlink_forced`: before lane CPUFRAME's writer appends only in the GE's idle tail) inflated the GE's times of
the frames around each write (ruling LR-276): its frames within a write's span (`write_frames`) are no site's, nor
are a frame dump's two (`slicekit.hw.dump_held`: main holds the frame while the picture is made). Nothing here holds
game data."""

from __future__ import annotations

import difflib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from utsusemi.gen import cost as gc
from utsusemi.ir.pricing import measured_over

from . import guide as gd
from . import hw
from . import package as pkg
from .expect import VM_OPS, read_steps
from .hostrun import _site

VBLANK_US = 16683  # the vblank period (59.94 Hz)
LINE_US = VBLANK_US / hw.LINES  # a display line (the vblank period over the frame's lines)
BAND = 0.15  # the model's fit target per class (ruling LR-193: no class mispriced by more than 15 % at p95)
SLACK_MS = 0.3  # a difference under this is no finding (the load term's spread, lane COSTFIT)


def session_script(root: int, var_words: Sequence[tuple[int, int]], quit_frames: int, limit_frames: int) -> str:
    """The pad script of a direct session (us_test_hwlink.h): a first boot (the card's system record unread: the
    timeline's start), the session at unit index `root` with its entry state (`var <word> <value>`, the host run's
    plan), auto mode at its first frame, each wait for the player confirmed at once (a choice's top option: the
    oracle's chooser, ruling LR-153), QUIT at the session's `quit_frames`-th frame (the run's end: an op may wait past
    it) and at `limit_frames` frames whatever happens."""
    lines = ["utsusemi-pad/1", "# a session window (tools/window.py): a first boot, the session directly, auto mode,"]
    lines += ["# each wait confirmed, QUIT at the run's end", "boot first", f"session {root}"]
    lines += [f"var {w} {v}" for w, v in var_words]
    lines += ["session 0 L", "wait 0 CONFIRM", f"session {quit_frames} QUIT", f"frame {limit_frames} QUIT"]
    return "\n".join(lines) + "\n"


def title_script(quit_frames: int, limit_frames: int) -> str:
    """The same session reached from New game (`slicekit.hw.opening_script`'s rules), QUIT at the same session frame."""
    lines = ["utsusemi-pad/1", "boot first", "title 60 CONFIRM", "session 0 L", "wait 0 CONFIRM"]
    lines += [f"session {quit_frames} QUIT", f"frame {limit_frames} QUIT"]
    return "\n".join(lines) + "\n"


def skip_script(mode: str, quit_frames: int, limit_frames: int) -> str:
    """The pad script of the skip run (the crash of 2026-12-12 on the PSP: ruling LR-248): a first boot, New game from
    the title as the owner starts it, auto mode at the session's first frame, the whole game's skip check's key `mode`
    (us_test_skip.h: held, first, onoff; R by the session's own state, skip unread on), each wait confirmed, QUIT at
    the session's `quit_frames`-th frame and at `limit_frames` frames whatever happens."""
    lines = ["utsusemi-pad/1", f"# the skip check's key {mode} from New game (tools/window.py skip)", "boot first"]
    lines += ["title 60 CONFIRM", "session 0 L", f"skip {mode}", "wait 0 CONFIRM"]
    lines += [f"session {quit_frames} QUIT", f"frame {limit_frames} QUIT"]
    return "\n".join(lines) + "\n"


def summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The runs judged (hw.json's results): how many, how many ok, the windows' verdicts counted, the runs not ok, the
    runs that did not hand the PSP back (their module not unloaded within the wait: reported, no run's failure)."""
    verdicts: dict[str, int] = {}
    for r in rows:
        for w in r.get("model", {}).get("windows", []):
            verdicts[w["verdict"]] = verdicts.get(w["verdict"], 0) + 1
    return {"runs": len(rows), "ok": sum(1 for r in rows if r.get("ok")), "window_verdicts": verdicts,
            "failed": [r["run"] for r in rows if not r.get("ok")],
            "handovers": [r["run"] for r in rows if r.get("handover")]}  # fmt: skip


def merged(path: Path, rows: list[dict[str, Any]], order: Any) -> list[dict[str, Any]]:
    """The results of an earlier hw.json at `path` with `rows` in place of the same runs', in run order (`order`, a
    run folder's sort key)."""
    old = json.loads(path.read_text(encoding="utf-8")).get("results", []) if path.is_file() else []
    by = {str(r.get("run")): r for r in old} | {str(r.get("run")): r for r in rows}
    return [by[k] for k in sorted(by, key=lambda n: (order(Path(n)), n))]


# ---- two runs compared -------------------------------------------------------------------------------------------


def session_dumps(t: hw.Telemetry) -> list[int]:
    """The frames of the dumps a session's frame took (a session frame row of the same frame), in order."""
    ses = {f.n for f in t.frames if f.flags & hw.FLAGS["SESSION"]}
    return [n for n in t.dumps if n in ses]


def same(a: Path, b: Path) -> dict[str, Any]:
    """Two finished channel folders compared: their op rows (unit, word, op, virtual start and end) and the frame dumps
    their sessions took, the k-th of each byte for byte; equal when every op row and every dump agree and both runs
    hold some."""
    ta = hw.parse((a / hw.TELEMETRY).read_text(encoding="utf-8").splitlines())
    tb = hw.parse((b / hw.TELEMETRY).read_text(encoding="utf-8").splitlines())
    n = min(len(ta.ops), len(tb.ops))
    first = next((k for k in range(n) if ta.ops[k] != tb.ops[k]), None)
    da, db = session_dumps(ta), session_dumps(tb)
    differing = []
    for k, (x, y) in enumerate(zip(da, db, strict=False)):
        pa, pb = a / "hwlink" / f"dump_{x}.bmp", b / "hwlink" / f"dump_{y}.bmp"
        if not pa.is_file() or not pb.is_file() or pa.read_bytes() != pb.read_bytes():
            differing.append(k)
    doc: dict[str, Any] = {
        "ops": [len(ta.ops), len(tb.ops)],
        "ops_equal": first is None and len(ta.ops) == len(tb.ops),
        "first_difference": None if first is None else {"index": first, "a": ta.ops[first], "b": tb.ops[first]},
        "dumps": [len(da), len(db)],
        "dumps_differing": differing,
        "starts": [ta.started, tb.started],
    }
    doc["equal"] = bool(doc["ops_equal"] and n > 0 and da and len(da) == len(db) and not differing)
    return doc


# ---- the frames by site against the model ------------------------------------------------------------------------


@dataclass
class Measured:
    """A site's frames on the PSP: how many, the GE's measured times (ms; the frames whose GE was the longer side), the
    GE's bound per frame (ms: its measured time, else the next frame's CPU time, during which the GE drew it), the
    CPU's own times (ms), the misses its frames' work caused (see the module text), and the GE's times of the misses
    the GE caused (ms)."""

    frames: int = 0
    ge: list[float] = field(default_factory=list)
    bound: list[float] = field(default_factory=list)
    cpu: list[float] = field(default_factory=list)
    missed: int = 0
    ge_missed: list[float] = field(default_factory=list)
    miss_rows: list[int] = field(default_factory=list)  # the rows over their vblank its frames' work caused

    def ge_over(self, budget_ms: float) -> int:
        """The misses the GE caused with its time over the budget (one whose GE stayed within it missed because its
        list was handed over late: another thread's time, which no GE remedy recovers)."""
        return sum(1 for ms in self.ge_missed if ms > budget_ms)

    def ge_over_ms(self, budget_ms: float) -> float | None:
        """The median of those misses' GE times (ms; None without one): the site's costliest frames' measured time where
        its p99 hides them, which the cost pass scales its remedy's target by (`utsusemi.ir.pricing`; the median, as one
        frame the loader or a save slowed further is another thread's time, not the site's GE work)."""
        over = sorted(ms for ms in self.ge_missed if ms > budget_ms)
        return over[len(over) // 2] if over else None


@dataclass(frozen=True)
class Paired:
    """A run's op rows and the timeline's steps as the judge compares them (the VM's own ops stepped over): the
    runtime's ops up to the steps' count, the steps (cut at the run's last op where the run reached its QUIT before the
    steps' last ops, `tail` of them), the host run's ops that give the steps their words (None: aligned by name)."""

    got: list[hw.Op]
    want: list[dict[str, Any]]
    host: list[hw.Op] | None
    tail: int = 0


def paired(t: hw.Telemetry, steps: Sequence[Mapping[str, Any]], host: Sequence[hw.Op] | None) -> Paired:
    """The run's ops and the steps compared (see `Paired`); `host` the host run's ops (RUN/hostrun.txt), or None."""
    want = [dict(w) for w in steps if w["op"] not in VM_OPS]
    host_ops = [o for o in host if o[2] not in VM_OPS][: len(want)] if host is not None else None
    got = [o for o in t.ops if o[2] not in VM_OPS][: len(want)]
    tail = 0  # a run that reached its QUIT before the steps' last ops (its held frames put its clock behind its frames)
    if t.end is not None and not t.stops and len(got) < len(want):
        tail, want = len(want) - len(got), want[: len(got)]
        host_ops = host_ops[: len(want)] if host_ops is not None else None
    return Paired(got, want, host_ops, tail)


def p99(v: Sequence[float]) -> float:
    s = sorted(v)
    return s[min(len(s) - 1, (len(s) * 99) // 100)] if s else 0.0


UNKNOWN_SRC = -1  # a step's offset no sourced run gave (`filled`)
UNKNOWN = ":?"  # its site: the frames after it are no site's until a known drawn op starts


def filled(
    steps: Sequence[Mapping[str, Any]],
    host: Sequence[hw.Op],
    offsets: Mapping[tuple[int, int], int | None],
) -> tuple[list[dict[str, Any]], int]:
    """A run's steps that carry no source offsets (built from its host run's ops one for one: window.py's held and
    skip runs) with each op's offset by its unit and word from a sourced run of a package whose unit code is the same
    (`offsets`: an op no source command made, None); an op no sourced run met keeps `UNKNOWN_SRC`, past which no frame
    is put to a site. The steps and how many ops kept it."""
    out: list[dict[str, Any]] = []
    unknown = 0
    for w, (u, word, name, _, _) in zip(steps, host, strict=False):
        row = dict(w)
        if name == w["op"] and (u, word) in offsets:
            row["src"] = offsets[(u, word)]
        elif w["op"] not in VM_OPS:
            row["src"], unknown = UNKNOWN_SRC, unknown + 1
        out.append(row)
    return out + [dict(w) for w in steps[len(out) :]], unknown


# per sourced run its package's code by unit index and each op's offset by its unit and word (None: no source command)
Sources = Sequence[tuple[dict[int, tuple[int, ...]], dict[tuple[int, int], int | None]]]


def offset_sources(sources: Sequence[tuple[Path, Path]]) -> Sources:
    """The sourced runs a held or skip run takes its offsets from (sitetimes.py's and the judges' `--offsets`: a
    steps.jsonl with offsets, its hostrun.txt beside it, the package it ran)."""
    out = []
    for steps, package in sources:
        units = {i: f"{h:016x}" for h, i in pkg.directory(package).units.items()}
        run = gd.parse((steps.parent / "hostrun.txt").read_text(encoding="utf-8").splitlines())
        at = gd.sites(run, read_steps(steps), units)
        out.append((gd.codes(package), {k: None if ":w" in s else int(s.split(":")[1], 16) for k, s in at.items()}))
    return out


def with_offsets(
    steps: list[dict[str, Any]], host: Sequence[hw.Op] | None, package: Path, sources: Sources
) -> tuple[list[dict[str, Any]], list[int] | None]:
    """A run's steps given their offsets from the sourced runs where they carry none (`filled`, by unit and word where
    the sourced run's package's code of the unit is this package's), and how many of its ops took one and how many
    none (None: its steps had their own, or no source or host run)."""
    if host is None or not sources or any(w["src"] is not None for w in steps if w["op"] not in VM_OPS):
        return steps, None
    own = gd.codes(package)
    at = {k: src for code, m in sources for k, src in m.items() if code.get(k[0]) == own.get(k[0])}
    out, unknown = filled(steps, host, at)
    return out, [sum(1 for w in steps if w["op"] not in VM_OPS) - unknown, unknown]


@dataclass(frozen=True)
class Context:
    """What a judge reads beside a run (rulings LR-318, LR-319): its package, the sites the package's model draws at
    (ir/site_prices.json) and accepts (ir/cost.json: `slicekit.hw.accepted_sites`; None without one), and the sourced
    runs a held or skip run takes its offsets from."""

    package: Path | None = None
    drawn: frozenset[str] = frozenset()
    accepted: frozenset[str] | None = None
    sources: Sources = ()


NO_CONTEXT = Context()  # a judge with no package beside the run: no closure, no offsets


def context(package: Path | None, offsets: Sequence[tuple[Path, Path]] = ()) -> Context:
    """A judge's `Context` from the package's folder and the `--offsets` sourced runs."""
    if package is None:
        return Context(sources=offset_sources(offsets))
    prices, cost = package / "ir" / "site_prices.json", package / "ir" / "cost.json"
    rows = json.loads(prices.read_text(encoding="utf-8"))["sites"] if prices.is_file() else []
    drawn = frozenset(f"{s['file_hash']}:{int(s['src'], 16):#x}" for s in rows)
    accepted = frozenset(hw.accepted_sites(json.loads(cost.read_text(encoding="utf-8")))) if cost.is_file() else None
    return Context(package, drawn, accepted, offset_sources(offsets))


def write_frames(t: hw.Telemetry, perf: Mapping[str, str]) -> frozenset[int]:
    """The frames a build's channel writes overlapped the GE in (ruling LR-276: lane CPUFRAME measured them inflating a
    site's GE p99): per `io` row the frames from the row's frame less the vblanks its write took and one more to the
    frame after it; none where the build writes in the GE's idle tail (its perf.txt's `hwlink_forced`)."""
    if "hwlink_forced" in perf:
        return frozenset()
    out: set[int] = set()
    for frame, _, us in t.ios:
        out.update(range(frame - -(-us // VBLANK_US) - 1, frame + 2))
    return frozenset(out)


def by_site(
    t: hw.Telemetry,
    starts: Sequence[tuple[int, str]],
    drawn: set[str],
    until_us: int | None = None,
    skip: frozenset[int] = frozenset(),
) -> dict[str, Measured]:
    """The session's frames put to the sites the model draws at (`drawn`; see the module text), up to the scene time
    `until_us` (the compared ops' end: past it the next op is not known), each with its misses; the frames in `skip`
    (`write_frames`) none's."""
    # in order: the drawn sites' starts and the ops whose offset is unknown (`filled`), past which no frame is known
    starts = [
        (x[0], x[2])
        for x in sorted((us, i, s) for i, (us, s) in enumerate(starts) if s in drawn or s.endswith(UNKNOWN))
    ]
    out: dict[str, Measured] = {}
    rows = {f.n: f for f in t.frames}
    k = 0
    for f in t.frames:
        if not (f.flags & hw.FLAGS["SESSION"] and f.flags & hw.FLAGS["DRAWN"]):
            continue
        if (until_us is not None and f.scene_us > until_us) or f.n in skip:
            continue
        while k < len(starts) and starts[k][0] <= f.scene_us:
            k += 1
        if k == 0 or starts[k - 1][1].endswith(UNKNOWN):
            continue
        m = out.setdefault(starts[k - 1][1], Measured())
        m.frames += 1
        cpu = hw.cpu_lines(f)
        if cpu is not None:
            m.cpu.append(cpu * LINE_US / 1000.0)
        if f.elapsed > 1 and not hw.ge_longer(f):
            m.missed += 1  # its own CPU frame overran
            m.miss_rows.append(f.n)
        nxt = rows.get(f.n + 1)  # the row after measures this frame's GE (see the module text)
        if nxt is None:
            continue
        if hw.ge_longer(nxt):
            ge = (nxt.vbl * hw.LINES + nxt.done - nxt.kick) * LINE_US / 1000.0
            m.ge.append(ge)
            m.bound.append(ge)
            if nxt.elapsed > 1:  # the GE's draw of this frame's list held the next frame's fence past its vblank
                m.missed += 1
                m.ge_missed.append(ge)
                m.miss_rows.append(nxt.n)
        elif (lines := hw.cpu_lines(nxt)) is not None:
            m.bound.append(lines * LINE_US / 1000.0)
    return out


def sites(
    t: hw.Telemetry, p: Paired, units: Mapping[int, str], drawn: set[str], perf: Mapping[str, str]
) -> tuple[list[tuple[int, str]], dict[str, Measured]]:
    """The run's frames by site (see the module text): each paired op as (its start on the run's clock, its step's
    site), and the frames put to the sites the model draws at (`drawn`), up to the last paired op's end, but those its
    build's channel writes overlapped (`write_frames`, by its perf.txt's fields `perf`) and a frame dump held
    (`slicekit.hw.dump_held`)."""
    pairs = hw.matching(p.got, p.want, units, p.host)
    starts = [(p.got[i][3], f"{p.want[j]['u']}{UNKNOWN}" if p.want[j]["src"] == UNKNOWN_SRC else _site(p.want[j]))
              for i, j in pairs]  # fmt: skip
    until = max((p.got[i][4] for i, _ in pairs), default=None)
    return starts, by_site(t, starts, drawn, until, write_frames(t, perf) | hw.dump_held(t))


def miss_sites(measured: Mapping[str, Measured]) -> dict[int, str]:
    """Each missed row's site by the attribution (`by_site`: the site of the frame whose work overran), what the judge's
    closure reads (`slicekit.hw.judged_frames`)."""
    return {n: site for site, m in measured.items() for n in m.miss_rows}


def verdict(predicted: float, m: Measured | None, paired: bool = False) -> str:
    """A site's model price against its frames (see the module text); `paired`: the run ran its op (one with no frame
    of its own: an op at the same virtual time drew over it)."""
    if m is None or not m.frames:
        return "no frame of its own" if paired else "not reached"
    if m.ge:
        got = max(m.ge)
        if got > predicted * (1 + BAND) + SLACK_MS:
            return "model under-prices"
        if got < predicted * (1 - BAND) - SLACK_MS and len(m.ge) * 2 >= m.frames:
            return "model over-prices"
        return "agrees"
    bound = max(m.bound, default=0.0)
    if bound and bound < predicted * (1 - BAND) - SLACK_MS:
        return "model over-prices (bound)"
    return "unmeasured (CPU-bound)"


def decided(m: Measured | None, budget_ms: float, band: Sequence[float] | None = None) -> str:
    """What the run decides of a site the model could not (lane COSTFIT's to-measure list), as the cost pass reads it:
    over the budget (the GE's measured p99 above it, or more of its misses the GE caused over it than the tolerance:
    `utsusemi.ir.pricing.measured_over`), within it (the GE's bound at p99 under it), or still undecided (a bound above
    it, the GE unmeasured there); with the asker's band, where the run lies against it."""
    if m is None or not m.bound:
        return "not reached"
    hi, ge = p99(m.bound), p99(m.ge) if m.ge else 0.0
    over = measured_over(ge, m.ge_over(budget_ms), budget_ms, gc.MEASURED_GE_MISSES_MAX)
    out = "over budget" if over else "within budget" if hi <= budget_ms else "undecided"
    if band is not None:
        out += ", " + ("below its band" if hi < band[0] else "above its band" if ge > band[1] else "inside its band")
    return out


def check(
    predicted: Mapping[str, Mapping[str, Any]],
    measured: Mapping[str, Measured],
    budget_ms: float,
    paired: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """The run's sites against the model (`predicted`: per site its row of RUN/windows.json: `ge_ms`, `classes`, `why`
    for the windows; `paired`: the sites whose ops the run ran): per site the verdict and the numbers, the counts by
    verdict, the windows' verdicts apart, the sites whose measured GE went over the budget."""
    rows = []
    for site, p in sorted(predicted.items()):
        m = measured.get(site)
        v = verdict(float(p["ge_ms"]), m, site in paired)
        rows.append(
            {
                "site": site,
                "why": p.get("why", ""),
                "classes": p.get("classes", []),
                "ge_ms_model": p["ge_ms"],
                "frames": m.frames if m else 0,
                "ge_ms_max": round(max(m.ge), 3) if m and m.ge else None,
                "ge_ms_p99": round(p99(m.ge), 3) if m and m.ge else None,
                "bound_ms_p99": round(p99(m.bound), 3) if m and m.bound else None,
                "cpu_ms_max": round(max(m.cpu), 3) if m and m.cpu else None,
                "missed": m.missed if m else 0,
                "ge_missed": m.ge_over(budget_ms) if m else 0,
                "verdict": v,
                "decided": decided(m, budget_ms, p.get("band")),
            }
        )
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    windows = [r for r in rows if r["why"]]
    return {
        "sites": len(rows),
        "verdicts": dict(sorted(counts.items())),
        "windows": windows,
        "over_budget": [r["site"] for r in rows if r["ge_ms_max"] is not None and r["ge_ms_max"] > budget_ms],
        "findings": [r for r in rows if r["verdict"].startswith("model")][:100],
    }


# ---- a run carried onto another package of the same game (`window.py rebase`) -------------------------------------

# The ops that take no time and draw nothing, which two packages of one game may place differently (a converter's
# unit-block reads ahead: lane CALLSTALL's PRELOAD_FOR, op 0x91, is in one and not the other)
UNTIMED = frozenset({"PRELOAD", "PRELOAD_FOR"})


def rebase_steps(
    host: Sequence[hw.Op], source: Sequence[Mapping[str, Any]], units: Mapping[int, str]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """A run's steps on another package: the host run of its session on that package (`host`, its ops; `units` its
    unit index -> name hash) aligned with the steps made for the first (`source`, steps.jsonl rows; the VM's own ops
    stepped over on both sides) by unit, op and virtual start and end. Every paired op takes its step's source offset;
    an op only one side has is allowed where it is untimed (`UNTIMED`, start equal to end), any other is a difference;
    the host run past the source's last step is its tail. The new steps: the host's ops (the VM's own too) to the one
    paired with the source's last, each paired op with its step's offset, any other with the last offset its unit had;
    and the alignment's facts (paired, the untimed ops each side alone has, the differences)."""
    hi = [i for i, o in enumerate(host) if o[2] not in VM_OPS]
    sj = [j for j, w in enumerate(source) if w["op"] not in VM_OPS]
    a = [(units.get(host[i][0], "?"), host[i][2], host[i][3], host[i][4]) for i in hi]
    b = [(str(source[j]["u"]), str(source[j]["op"]), int(source[j]["us"]), int(source[j]["end"])) for j in sj]
    offset: dict[int, int | None] = {}
    only_host: dict[str, int] = {}
    only_source: dict[str, int] = {}
    diffs: list[dict[str, Any]] = []
    cut = -1
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2), strict=True):
                offset[hi[i]] = source[sj[j]]["src"]
                cut = hi[i]
            continue
        if j1 == len(b):
            continue  # the host run's tail past the source's cut
        extra, gone = a[i1:i2], b[j1:j2]
        if all(x[1] in UNTIMED and x[2] == x[3] for x in extra + gone):
            for x in extra:
                only_host[x[1]] = only_host.get(x[1], 0) + 1
            for x in gone:
                only_source[x[1]] = only_source.get(x[1], 0) + 1
        else:
            diffs.append(
                {
                    "index": j1,
                    "site": _site(source[sj[j1]]),
                    "host": [x[1:] for x in extra][:6],
                    "source": [x[1:] for x in gone][:6],
                }
            )
    rows: list[dict[str, Any]] = []
    last: dict[str, int | None] = {}
    for i, (u, _, name, start, end) in enumerate(host[: cut + 1]):
        uh = units.get(u, "?")
        if i in offset:
            last[uh] = offset[i]
        rows.append({"u": uh, "src": offset[i] if i in offset else last.get(uh), "op": name, "us": start, "end": end})
    facts = {"paired": len(offset), "source_ops": len(b), "host_only_untimed": dict(sorted(only_host.items())),
             "source_only_untimed": dict(sorted(only_source.items())), "differences": len(diffs),
             "difference_list": diffs[:20]}  # fmt: skip
    return rows, facts
