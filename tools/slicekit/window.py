# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Session windows for the PSP (tools/window.py; ruling LR-199: the cost model ranks every frame of the whole game, the
PSP runs only the sessions that hold the riskiest windows, minutes each, and each run checks the model's prediction).

`CostRecorder` takes pass 10's observer and its final result as `cli.cost.run` makes them inside `convert`'s middle
(the last `ir.pricing.finish`: after the session clock's repricing, its pixels the clock's). `final_pricing` rebuilds
the pass's pricing under the final methods (the pairs the remedies moved to class X, the `BLUR` ops given a factor).

The sessions the PSP can run are those of pass 9 (`slicekit.whole.Recorder`) by their root and entry state, each with
the chooser the frame-counter build's pad script plays: every wait for the player confirmed at once, a choice's top
option, where ui's cursor starts (`ir.clock.first_offered`, us_test_hwlink.h HL_OPENING_RULES; ruling LR-153).
`price_session` runs one on the planning pacing (the host run's auto mode, T-HOSTRUN's) over the observer's units and
prices every frame it draws as `ir.clocked` walks a session (the observer's step per body item; a frame is the item's
from its virtual start): per site its first and last frame, the frames, the most GE and lights' and streaks' CPU
the model gives one of them, and the classes they belong to (`CLASSES`: over the budget, a moving masked sprite's
composite, the blur and its factor, the cross-fades by class, a transition's passes, `COMMIT_NOW`, a picture drawn
below its drawn level, a sway, the lights, the rain, the filter, the magnifier, the warp, a zoom-through's turn), the
first `MENU` (the pad's Confirm on a menu is not the oracle's answer: a window ends before it) and the first `RAND` or
`CLOCK` (the runtime's seed is the clock's, the timeline's value unknown).

`select` takes the K riskiest windows (the sites the model prices highest over every session that reaches them, then
the classes where the model's error is widest: rulings LR-193, LR-195), each in the session that reaches it soonest,
and fills a time budget of PSP minutes with whole runs (a session from its start to its last window's end).
Nothing here holds game data: units by the FNV-1a 64 of their names, sites as `<hash>:<offset>`, numbers."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from .expect import hashed

VBLANK_US = 16683  # spec/vram.toml's vblank period as the VM's clock counts it (ir.clock.VBLANK_US)

# The classes a frame belongs to (`flags`): bit i is CLASSES[i].
CLASSES = (
    "over",  # the model's GE price above the budget
    "masked",  # a moving masked sprite's coverage composite (render.md section 5)
    "blur",  # the blur's pass (render.md section 7)
    "blur_factor",  # its `BLUR` op given a factor by the remedies
    "fade_g",  # a cross-fade drawn as class G (render.md section 9)
    "fade_c",  # as class C (its difference box)
    "fade_x",  # as class X
    "transition",  # a transition's composite or a rule's alpha pass
    "commit_now",  # a `COMMIT_NOW` frame
    "minified",  # a picture drawn more than 5 % below the chain level it draws from
    "minified_2",  # more than 50 % below it
    "sway",  # a swaying picture (its rows' skew)
    "lights",  # the lights (particles)
    "rain",  # the rain's streaks
    "filter",  # the colour filter's pass
    "magnify",  # the magnifier
    "warp",  # diffusion's warp
    "zoom",  # a zoom-through's turn
)
BIT = {name: 1 << i for i, name in enumerate(CLASSES)}
MINIFIED, MINIFIED_2 = Fraction(105, 100), Fraction(3, 2)


def names(flags: int) -> list[str]:
    return [n for n in CLASSES if flags & BIT[n]]


# ---- pass 10 inside the middle -----------------------------------------------------------------------------------


class CostRecorder:
    """Pass 10's observer, the pixels, measured times and error shares its last pricing read and its final result
    (`module`: `utsusemi.ir.pricing` unless given; while active it wraps the module's `finish`, which `cli.cost.run`
    calls on the replay's prices and again on the session clock's)."""

    def __init__(self, module: Any = None) -> None:
        if module is None:
            from utsusemi.ir import pricing as module
        self.m = module
        self.observer: Any = None
        self.pixels: Any = None
        self.shares: Any = None
        self.result: Any = None

    def __enter__(self) -> CostRecorder:
        self._finish = self.m.finish
        self.m.finish = self.finish
        return self

    def __exit__(self, *exc: object) -> None:
        self.m.finish = self._finish

    def finish(self, cost: Any, pixels: Any = None, measured: Any = None, shares: Any = None) -> Any:
        res = self._finish(cost, pixels, measured, shares)
        self.observer, self.pixels, self.shares, self.result = cost, pixels, shares, res
        return res


def final_pricing(module: Any, observer: Any, pixels: Any, res: Any, shares: Any = None) -> Any:
    """`ir.pricing.Pricing` as the pass's last `finish` left it: the pairs' methods, those moved to class X, the
    factors."""
    methods = {(u, o, n): p.method for u, t in observer.pairs.items() for (o, n), p in t.items()}
    pricing = module.Pricing(observer.costs, methods, pixels or observer.culled, shares)
    for why, keys in res.moved.items():
        for k in keys:
            pricing.moved[k] = why
    pricing.factors = set(res.factors)
    return pricing


# ---- the sessions the PSP runs -----------------------------------------------------------------------------------

State = tuple[tuple[tuple[int, int], int], ...]  # ((val kind, index), value), sorted: a session's entry state


@dataclass(frozen=True)
class Candidate:
    """A session the frame-counter build runs: its root unit (by name, in memory only) and entry state."""

    root: str
    saved: State


def candidates(recorded: Iterable[Any]) -> list[Candidate]:
    """Pass 9's sessions (`slicekit.whole.Session`) as distinct (root, entry state), in a stable order (by root hash,
    then state)."""
    got = {Candidate(s.root, tuple(s.saved)) for s in recorded}
    return sorted(got, key=lambda c: (hashed(c.root), c.saved))


@dataclass
class SiteRow:
    """A site's frames in one session: the first and last frame's virtual time, the frames, the most GE and effects
    CPU of one (ms), the classes of its frames (`CLASSES` bits)."""

    first_us: int
    last_us: int
    frames: int = 0
    ge_ms: float = 0.0
    cpu_ms: float = 0.0
    flags: int = 0

    def add(self, us: int, n: int, ge: float, cpu: float, flags: int) -> None:
        self.first_us = min(self.first_us, us)
        self.last_us = max(self.last_us, us)
        self.frames += n
        self.ge_ms = max(self.ge_ms, ge)
        self.cpu_ms = max(self.cpu_ms, cpu)
        self.flags |= flags


@dataclass
class Priced:
    """One session priced (`price_session`): per site (unit hash, source offset) its frames, the session's end (where
    the walk stopped), its first MENU and first RAND or CLOCK (virtual us; None: none), its steps, why the walk stopped
    ("end", "menu", "rand", "horizon")."""

    sites: dict[tuple[str, int], SiteRow] = field(default_factory=dict)
    end_us: int = 0
    menu_us: int | None = None
    rand_us: int | None = None
    steps: int = 0
    cut: str = "end"


def minify_flags(layers: Iterable[Any], chain: Callable[[str], Sequence[Fraction]], level: Any) -> int:
    """The minified classes of a frame's pictures: each drawn from the smallest variant of its chain at least its draw
    scale (`ir.scale.level`), its texel step that variant's scale over the draw scale."""
    worst = Fraction(1)
    for x in layers:
        if x.px <= 0 or x.scale <= 0:
            continue
        c = chain(x.picture)
        worst = max(worst, Fraction(c[level(c, x.scale)]) / x.scale)
    return (BIT["minified"] if worst > MINIFIED else 0) | (BIT["minified_2"] if worst > MINIFIED_2 else 0)


def frame_flags(st: Any, zoomed: bool, pricing: Any, budget: float, ge: float, extra: int) -> int:
    """A priced frame's classes (`CLASSES`) from its stack and the final methods (`zoomed`: a zoom-through's turn);
    `extra` those the walk knows (`COMMIT_NOW`, a sway, the minified pictures)."""
    f = extra | (BIT["over"] if ge > budget else 0) | (BIT["masked"] if st.masked else 0)
    if st.blur_w:
        f |= BIT["blur"] | (BIT["blur_factor"] if st.blur_at is not None and st.blur_at in pricing.factors else 0)
    for fade in st.fades:
        f |= (BIT["fade_g"], BIT["fade_c"], BIT["fade_x"], BIT["fade_x"])[pricing.method(fade)]
    passes = {p.split()[0] for p, _ in st.passes}
    f |= BIT["transition"] if passes & {"composite", "rule"} else 0
    for name in ("filter", "magnify", "warp"):
        f |= BIT[name] if name in passes else 0
    f |= (BIT["lights"] if st.lights else 0) | (BIT["rain"] if st.streaks else 0)
    return f | (BIT["zoom"] if zoomed else 0)


def price_session(observer: Any, pricing: Any, steps: Iterable[Any], horizon_us: int | None = None) -> Priced:
    """One session's frames priced (see the module text): `steps` its timeline (`ir.timeline.Timeline.run` over the
    observer's units, `ir.clock.Step`s), `observer` pass 10's (`ir.cost.Cost`: its own step, as `ir.clocked` walks a
    session), `pricing` the final one (`final_pricing`). The walk stops at the session's first MENU or RAND or CLOCK
    (no window lies past them: the pad's Confirm is not the oracle's answer there, the seed is the clock's; a title's
    menu loop with the top option would run to the timeline's cap) and at `horizon_us` (no run that long)."""
    from utsusemi.gen import ops as g
    from utsusemi.ir import cost as ic
    from utsusemi.ir import model as irm
    from utsusemi.ir import scale

    out = Priced()
    budget = float(observer.costs.budget_ms)
    state = ic.Cost.start(observer)  # the cost's own state (`ir.clocked`: an observer that extends it wraps its own)
    sways: set[int] = set()
    last: tuple[str, int] | None = None
    for st in steps:
        if st.op == "MENU":
            out.menu_us, out.cut = st.us, "menu"
            break
        if st.op in ("RAND", "CLOCK"):
            out.rand_us, out.cut = st.us, "rand"
            break
        if horizon_us is not None and st.us > horizon_us:
            out.cut = "horizon"
            break
        out.steps += 1
        out.end_us = max(out.end_us, st.us_end)
        if (st.unit, st.index) == last:
            continue  # an item that runs several ops: stepped once
        last = (st.unit, st.index)
        it = observer.units[st.unit].body[st.index]
        new, frames = observer.step(state, st.unit, st.index)
        ops = list(it.ops()) if isinstance(it, irm.Batch) else [it] if isinstance(it, irm.Op) else []
        for o in ops:
            if o.name == "SWAY" and isinstance(k := ic._int(o, "obj"), int) and k < g.LIMITS["objects"]:
                sways.add(k)
        commit_now = any(o.name == "COMMIT_NOW" for o in ops)
        sways &= set(new[3].wobble)  # a sway ends where the culling stops following it (framelist.Listed's rule)
        for n, (site, key, _) in enumerate(frames):
            stack = observer.stack_of(key)
            p = pricing.price(stack, site)
            objs = {x.obj for x in stack.layers} | {fd.obj for fd in stack.fades}
            extra = (BIT["commit_now"] if commit_now else 0) | (BIT["sway"] if objs & sways else 0)
            extra |= minify_flags(stack.layers, observer.sizes.chain, scale.level)
            flags = frame_flags(stack, key[1].zoom != 1, pricing, budget, p.ge, extra)
            us = st.us + (VBLANK_US if n > 0 else 0)  # a commit's later frames: from the next vblank (`ir.clocked`)
            row = out.sites.setdefault((hashed(site[0]), int(site[1])), SiteRow(us, us))
            row.add(us, 1, p.ge, p.effects_cpu, flags)
        state = new
    return out


def priced_doc(k: int, c: Candidate, p: Priced, error: str = "") -> dict[str, Any]:
    """A priced session as RUN/sessions.jsonl holds it (numbers and hashes only)."""
    rows = [
        [f"{u}:{src:#x}", r.first_us, r.last_us, r.frames, round(r.ge_ms, 3), round(r.cpu_ms, 3), r.flags]
        for (u, src), r in sorted(p.sites.items(), key=lambda kv: kv[1].first_us)
    ]
    return {
        "k": k,
        "root": hashed(c.root),
        "vars": [[x[0], x[1], v] for x, v in c.saved],
        "end_us": p.end_us,
        "menu_us": p.menu_us,
        "rand_us": p.rand_us,
        "steps": p.steps,
        "cut": p.cut,
        "error": error,
        "sites": rows,
    }


# ---- the selection -----------------------------------------------------------------------------------------------

# The classes where the model's error is widest (rulings LR-193 and LR-195, the model against the two full PSP runs):
# minified pictures (under-priced 16-30 %), live cross-fades (13 % at the median, 31 % at p05), COMMIT_NOW's
# cross-fades, the masked composites (over the budget, ruled STOP), the blur and its factor, class C's boxes, the sways
# (the r38 run's 64 ms CPU frames, lane HITCHGE), the lights and the rain, a transition's passes.
RISK_CLASSES = (
    "masked",
    "minified_2",
    "commit_now",
    "fade_c",
    "blur_factor",
    "blur",
    "sway",
    "fade_g",
    "fade_x",
    "lights",
    "rain",
    "minified",
    "transition",
    "warp",
    "filter",
    "magnify",
    "zoom",
)
BOOT_S = 25.0  # a link run's own time: the EBOOT's load and boot, the session's end, the unload (seconds)
DWELL_US = 10_000_000  # a window runs this long past its site's last frame


@dataclass(frozen=True)
class Window:
    """A risky site in one session: why it was taken, its frames' first and last time there, the model's price."""

    session: int
    site: str
    why: str
    first_us: int
    last_us: int
    ge_ms: float
    cpu_ms: float
    flags: int


@dataclass
class Run:
    """One PSP run: a session from its start to its last window's end (`end_us`), its windows."""

    session: int
    end_us: int
    windows: list[Window] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return self.end_us / 1e6 + BOOT_S


def _usable(s: Mapping[str, Any], row: Sequence[Any]) -> bool:
    """A site's frames the PSP can reach in this session: before its first MENU and its first RAND or CLOCK."""
    stop = min(x for x in (s["menu_us"], s["rand_us"], math.inf) if x is not None)
    return bool(int(row[2]) + DWELL_US < stop) and not s["error"]


def windows_by_site(sessions: Sequence[Mapping[str, Any]]) -> dict[str, list[Window]]:
    """Every site's windows: per session that reaches it usably (`_usable`), soonest first."""
    out: dict[str, list[Window]] = {}
    for s in sessions:
        for row in s["sites"]:
            if _usable(s, row):
                site, first, last, _, ge, cpu, flags = row
                out.setdefault(site, []).append(Window(int(s["k"]), site, "", first, last, ge, cpu, flags))
    for ws in out.values():
        ws.sort(key=lambda w: (w.last_us, w.session))
    return out


def select(
    sessions: Sequence[Mapping[str, Any]], minutes: float, top: int, per_class: int
) -> tuple[list[Run], dict[str, Any]]:
    """The runs of one PSP batch (see the module text): the `top` sites the model prices highest (their costliest frame
    over every session that reaches it), then `per_class` sites of each risk class (`RISK_CLASSES`, the costliest
    first), each in the session whose run reaches it soonest (a run already chosen when that costs no longer than a
    new one), while the runs fit `minutes`; the facts of the choice."""
    by_site = windows_by_site(sessions)
    best = {site: max(ws, key=lambda w: (w.ge_ms, -w.last_us)) for site, ws in by_site.items()}
    ranked = sorted(best.values(), key=lambda w: (-w.ge_ms, w.site))
    wanted: list[tuple[str, str]] = [(w.site, f"top {i + 1}") for i, w in enumerate(ranked[:top])]
    for cls in RISK_CLASSES:
        inside = [w for w in ranked if w.flags & BIT[cls]]
        wanted += [(w.site, cls) for w in inside[:per_class]]
    runs: dict[int, Run] = {}
    taken: set[str] = set()
    skipped: list[dict[str, Any]] = []
    budget = minutes * 60.0
    missed: set[str] = set()
    for site, why in wanted:
        if site in taken or site in missed:
            continue
        chosen = _place(by_site[site], runs, budget)
        if chosen is None:
            skipped.append({"site": site, "why": why, "ge_ms": best[site].ge_ms})
            missed.add(site)
            continue
        w = chosen
        run = runs.setdefault(w.session, Run(w.session, 0))
        run.end_us = max(run.end_us, w.last_us + DWELL_US)
        run.windows.append(Window(w.session, site, why, w.first_us, w.last_us, w.ge_ms, w.cpu_ms, w.flags))
        taken.add(site)
    ordered = sorted(runs.values(), key=lambda r: r.end_us)
    facts = {
        "sessions": len(sessions),
        "sites_reachable": len(by_site),
        "wanted": len(wanted),
        "windows": sum(len(r.windows) for r in ordered),
        "runs": len(ordered),
        "minutes": round(sum(r.seconds for r in ordered) / 60.0, 1),
        "budget_minutes": minutes,
        "not_placed": skipped,
        "top_ge_ms": [round(w.ge_ms, 3) for w in ranked[:top]],
    }
    return ordered, facts


def _place(ws: Sequence[Window], runs: Mapping[int, Run], budget: float) -> Window | None:
    """The window of a site that costs the batch least: in a run already chosen (the time it adds), else a new run
    (its whole time); None when none fits the budget left."""
    used = sum(r.seconds for r in runs.values())
    best: tuple[float, Window] | None = None
    for w in ws:
        end = w.last_us + DWELL_US
        r = runs.get(w.session)
        add = max(0.0, (end - r.end_us) / 1e6) if r is not None else end / 1e6 + BOOT_S
        if used + add <= budget and (best is None or add < best[0]):
            best = (add, w)
    return best[1] if best is not None else None


# ---- a list of sites to measure (lane COSTFIT's to_measure.json: what the calibrated model cannot decide) ----------


@dataclass(frozen=True)
class Request:
    """A site asked to be measured: its site, the root of the session the asker priced it in (None: any), the asker's
    price (ms), band ((low, high) ms; None: none given) and class (lane COSTFIT's: xfade, masked, blur, transition,
    plain; "" none)."""

    site: str
    root: str | None = None
    ge_ms: float | None = None
    band: tuple[float, float] | None = None
    cls: str = ""


def _site_of(x: Mapping[str, Any]) -> str:
    """A site as `<hash>:<offset>` from `site` (that form) or `file_hash` with `src` (a number or "0x..." text)."""
    if "site" in x:
        u, _, src = str(x["site"]).partition(":")
        return f"{u}:{int(src, 0):#x}"
    src = x["src"]
    return f"{x['file_hash']}:{int(src, 0) if isinstance(src, str) else int(src):#x}"


def requests(doc: Any) -> list[Request]:
    """The sites of a to-measure document (lane COSTFIT's utsusemi-to-measure/1, or any list): a list, or an object
    whose `sites` is one; each entry a site (`_site_of`) with, where given, its session's root (`root`, `root_hash` or
    `session_root`: a unit's hash), the price (`ge_ms` or `model_ms`), the band (`band`: [low, high]; `low_ms` and
    `high_ms`; or `band_lo` and `band_hi`) and the class (`class`)."""
    rows = doc["sites"] if isinstance(doc, Mapping) else doc
    out: list[Request] = []
    for x in rows:
        root = x.get("root") or x.get("root_hash") or x.get("session_root")
        ge = x.get("ge_ms", x.get("model_ms"))
        band = x.get("band")
        for lo, hi in (("low_ms", "high_ms"), ("band_lo", "band_hi")):
            if band is None and lo in x and hi in x:
                band = [x[lo], x[hi]]
        out.append(
            Request(
                _site_of(x),
                str(root) if root else None,
                float(ge) if ge is not None else None,
                (float(band[0]), float(band[1])) if band is not None else None,
                str(x.get("class", "")),
            )
        )
    return out


# The tiers of a to-measure list's sites (ruling LR-216): the riskiest first (masked composites, the blur, any site
# whose frames sway), then the cross-fades the owner's 5 % rule keeps original, then the rest; each tier outweighs every
# site of the tiers after it in a batch's cover, and within a tier the higher band comes first
TIERS = (frozenset({"masked", "blur"}), frozenset({"xfade"}))
TIER_WEIGHT = (1_000_000.0, 1_000.0, 1.0)


def tier(r: Request, sway: set[str]) -> int:
    """A site's tier: 0 the riskiest (masked, blur, a sway), 1 the cross-fades, 2 the rest."""
    if r.cls in TIERS[0] or r.site in sway:
        return 0
    return 1 if r.cls in TIERS[1] else 2


def batches(
    sessions: Sequence[Mapping[str, Any]], asked: Sequence[Request], minutes: float, limit: int = 50
) -> list[tuple[list[Run], dict[str, Any]]]:
    """The asked sites in batches (see the module text): batches of `minutes` (each `cover`'s, weighted by tier:
    `TIERS`, the higher band first within one) while any site left fits one; then every site left, each needing a
    longer run, in long runs (one `cover` without a limit: a session's sites in one run), each run a batch of its own
    length (`long` in its facts: the main loop's to run or not). The batches holding the riskiest tier come first, then
    the others, each kind in the order it was made; at most `limit`; a site no session reaches usably is never
    placed."""
    sway = {row[0] for s in sessions for row in s["sites"] if int(row[6]) & BIT["sway"]}
    by_site = windows_by_site(sessions)
    tiers = {r.site: tier(r, sway) for r in asked}
    weight = {r.site: TIER_WEIGHT[tiers[r.site]] * (1.0 + (r.band[1] if r.band else 0.0) / 1000.0) for r in asked}
    left = [r for r in asked if by_site.get(r.site)]

    def facts_of(runs: Sequence[Run], base: dict[str, Any], long: bool) -> dict[str, Any]:
        placed = {w.site for r in runs for w in r.windows}
        return base | {"long": long, "tiers": [sum(1 for x in placed if tiers[x] == t) for t in range(3)]}

    short: list[tuple[list[Run], dict[str, Any]]] = []
    while left and len(short) < limit:
        runs, facts = cover(sessions, left, minutes, weight)
        placed = {w.site for r in runs for w in r.windows}
        if not placed:
            break
        short.append((runs, facts_of(runs, facts, False)))
        left = [r for r in left if r.site not in placed]
    long: list[tuple[list[Run], dict[str, Any]]] = []
    if left:
        runs, facts = cover(sessions, left, float("inf"), weight)
        long = [([r], facts_of([r], {"runs": 1, "minutes": round(r.seconds / 60.0, 1)}, True)) for r in runs]
    risky = [b for b in short + long if b[1]["tiers"][0]]
    return (risky + [b for b in short + long if not b[1]["tiers"][0]])[:limit]


def cover(
    sessions: Sequence[Mapping[str, Any]],
    asked: Sequence[Request],
    minutes: float,
    weight: Mapping[str, float] | None = None,
) -> tuple[list[Run], dict[str, Any]]:
    """The runs that measure the asked sites in the fewest PSP minutes (a greedy cover): each step takes the run, a new
    session from its start or one already chosen run further, that reaches the most sites still unmeasured per second it
    adds, each site in a session of its asker's root where one reaches it (else any session); until every site is
    taken or the budget is spent (`weight`: a site's worth, 1 by default); then a run whose sites the other runs reach
    within their ends is dropped (`_prune`).
    The facts: the sites asked, placed, not reachable, not placed for the budget, and those placed in a session of
    another root."""
    by_site = windows_by_site(sessions)
    roots = {int(s["k"]): str(s["root"]) for s in sessions}
    want = {r.site: r for r in asked}
    ok: dict[str, list[Window]] = {}
    other_root: set[str] = set()
    for site, r in want.items():
        ws = by_site.get(site, [])
        own = [w for w in ws if r.root is None or roots[w.session] == r.root]
        ok[site] = own or ws
        if ws and not own:
            other_root.add(site)
    left = {s for s, ws in ok.items() if ws}
    runs: dict[int, Run] = {}
    budget = minutes * 60.0
    while left:
        used = sum(r.seconds for r in runs.values())
        best: tuple[tuple[float, float], int, int, list[Window]] | None = None
        ends: dict[int, set[int]] = {}
        for site in left:
            for w in ok[site]:
                ends.setdefault(w.session, set()).add(w.last_us + DWELL_US)
        for k, cuts in sorted(ends.items()):
            had = runs[k].end_us if k in runs else None
            for end in sorted(cuts):
                got = [w for s in left for w in ok[s] if w.session == k and w.last_us + DWELL_US <= end]
                add = (max(0, end - had) / 1e6) if had is not None else end / 1e6 + BOOT_S
                if not got or used + add > budget:
                    continue
                worth = sum((weight or {}).get(x, 1.0) for x in {w.site for w in got})
                score = (worth / max(add, 1.0), -add)  # the most (weighted) sites a second, then the shortest
                if best is None or score > best[0]:
                    best = (score, k, end, got)
        if best is None:
            break
        _, k, end, got = best
        run = runs.setdefault(k, Run(k, 0))
        run.end_us = max(run.end_us, end)
        for w in sorted(got, key=lambda w: w.first_us):
            if w.site in left:
                run.windows.append(replace(w, why="to measure"))
                left.discard(w.site)
    _prune(runs, ok)
    placed = {w.site for r in runs.values() for w in r.windows}
    ordered = sorted(runs.values(), key=lambda r: r.end_us)
    facts = {
        "asked": len(want),
        "placed": len(placed),
        "unreachable": sorted(s for s, ws in ok.items() if not ws),
        "not_placed": sorted(s for s in want if s not in placed and ok[s]),
        "other_root": sorted(other_root & placed),
        "runs": len(ordered),
        "minutes": round(sum(r.seconds for r in ordered) / 60.0, 1),
        "budget_minutes": minutes,
    }
    return ordered, facts


def _prune(runs: dict[int, Run], ok: Mapping[str, Sequence[Window]]) -> None:
    """Drops each run whose every site another chosen run reaches before its end (the costliest such run first, its
    windows moved there), then ends each run at its last window's dwell."""
    changed = True
    while changed:
        changed = False
        for r in sorted(runs.values(), key=lambda r: (-r.seconds, r.session)):
            moves = []
            for w in r.windows:
                alt = next(
                    (x for x in ok[w.site] if x.session != r.session and x.session in runs
                     and x.last_us + DWELL_US <= runs[x.session].end_us),
                    None,
                )  # fmt: skip
                if alt is None:
                    break
                moves.append(replace(alt, why=w.why))
            else:
                for x in moves:
                    runs[x.session].windows.append(x)
                del runs[r.session]
                changed = True
                break
    for r in runs.values():
        r.windows.sort(key=lambda w: w.first_us)
        r.end_us = max(w.last_us + DWELL_US for w in r.windows)


def sites_budget(out: Path, source: Path | None = None) -> None:
    """RUN/sites.json when it is missing (tools/window.py `hw` and `ppsspp` judge a run's frames by its budget): the
    source RUN folder's (its prices with it, `rebase`), else the spec's budget with nothing priced (`skip`)."""
    from utsusemi.gen import cost as gc

    if (out / "sites.json").is_file():
        return
    if source is not None and (source / "sites.json").is_file():
        (out / "sites.json").write_text((source / "sites.json").read_text(encoding="utf-8"), encoding="utf-8")
        return
    doc = {"budget_ms": gc.BUDGET_GE_FRAME_P99_MS, "classes": [], "sites": []}
    (out / "sites.json").write_text(json.dumps(doc), encoding="utf-8")
