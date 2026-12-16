# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (the reference player runs as an external program only).
"""The reference side of the pixel oracle T-PIX (docs/design/testing.md section 4): its points and the reference's
frames at them.

    tpix_ref.py points --ir DATA_OUT/ir --run PLAYTHROUGH_RUN --out FILE [--covered FILE ...] [--json]
    tpix_ref.py ref --game JP_COPY --run PLAYTHROUGH_RUN --points FILE --inventory ENTRIES_CSV --out RUN_DIR
                    [--traces DATA_OUT/jp] [--json]

`points` writes the points of a cut, one line per point, "HASH 0xOFF DT LABEL" (the reference player's
BGI_TRACE_POINTS, tools/patches/openbgi/0005): the FNV-1a 64 of the unit's scenario file name, the site's source
offset (the trace's "off", the IR's `src`), and DT, the ms after the site's start at which a frame is compared. The
cut is the units a playthrough run entered after the game's Main, in the order it entered them (`--run`: a
`utsusemi playthrough` run folder: its route; its first run is chapter 1's opening), and of each unit the sites the
run's trace ran a command at (its path: the other branches never come up with its choices); a unit an earlier cut's
points file has points in (`--covered`: it has its frames) gets none. Per unit, from the IR units
(DATA_OUT/ir/units, `utsusemi lower`): each visual site (an op of the scene, transition and effect groups of
spec/bytecode.toml but WAIT_FX, CAMERA and OBJ_MASK) gets a point in the middle of its change and one a frame after
its end, which on a frame grid is a frame after the vblank that presents its end state (`END_FRAMES`; a change with no
time: that one only; an effect that does not end: one point RUN_MS in); each page (a waiting MSG) one point PAGE_MS
after it starts; at most points_per_unit_max per unit (spec/tests.toml T-PIX), the visual sites first (VISUAL_SHARE
of the budget while the unit has pages), spread over the unit and over its kinds of site, the pages spread over what
is left. A site's changes are placed by the ops' own operands (`place`): the waits before them in the site (WAIT,
PAUSE, a window fade where the window changes, MODE's hold yields, a waiting commit, WAIT_FX), a transition's commit
frame and lead, and their own times; a staged change runs at the commit that applies its batch; a site's ops after a
wait the operands do not give (a message, a sound, a choice) get no point. This is a sampling of the change, not the
converter's timeline: both sides dump at the same (site, DT), so a point a frame off still compares like with like;
the converter's own schedule (`ir.timeline` on the oracle's grid) is the exact source once it is written out.

`ref` runs the JP copy in the reference player over the playthrough run's route in auto mode: from the title's START
(the run's own click) with the lasting state the run began with (its state-in.txt) and AUTO's config word, written
when Main starts (`auto_state`), and its choice policy; the run stops at the game's quit once the cut's first unit
ran, as the playthrough's runs do, within the auto-mode bound of the route's files (`route_budget_ms`); a pass that
stalls on a click wait (WAIT_CLICK: auto mode does not end it) runs again with the player's click there
(`tpix_route.click_line`), a pass per click wait (the host is deterministic). The player writes each point's frame
(patch 0005), the trace with its clock lines (patch 0006) and the state each file was entered with into RUN_DIR,
and the tool the route's choices by hash (choices.json) and its facts (run.json). The run must stop at the quit,
enter the playthrough run's files in its order and answer its choices with its buttons, and every picture but those
due after the quit must be taken, else exit 1: the frames are of the playthrough's route.
With `--traces`, every standard auto trace of a file the route enters is compared with the run from the scene's
first command (`compare_scene`): facts for the comparison, not a verdict (a standard trace enters its scene through
a stub with a playthrough's state, the run through the game's own Main).

Everything written lies outside the repository; nothing printed names game data (units by hash, counts only; a
choice policy's files by hash, `hashed_policy`).
Exit 0 ok, 1 failed, 2 usage, 3 a missing input.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi import common
from utsusemi.bgi import census, player, scenario
from utsusemi.gen import tests as gt

from tpix_route import (
    SKIPS_MAIN,
    UsageError,
    auto_state,
    click_line,
    click_tokens,
    click_wait,
    compare_standard,
    cut_files,
    fnv1a64,
    hashed_policy,
    read_route,
    route_problems,
)

ROOT = Path(__file__).resolve().parents[1]
BYTECODE = ROOT / "spec" / "bytecode.toml"
FRAME_MS = math.ceil(Fraction(1000, gt.CHECK_T_TRACE_REFERENCE_FPS))  # one frame of the reference's grid, rounded up
BUDGET = gt.CHECK_T_PIX_POINTS_PER_UNIT_MAX
VISUAL_SHARE = Fraction(3, 4)  # of a unit's budget, for its visual sites while it has pages
PAGE_MS = 600  # a page's frame: after the changes that start with a line, while nearly every page is still up
RUN_MS = 500  # an effect that does not end: a frame this far in
# "one frame after its end" on a frame grid: a change ends on screen at the first vblank at or after its end, which
# presents its end state (script.md section 5); the point is a frame after that one
END_FRAMES = 2
NOT_VISUAL = frozenset({"WAIT_FX", "CAMERA", "OBJ_MASK"})  # in the visual groups, but they change no picture
VISUAL_CODES = range(0x30, 0x70)  # the scene, transition and effect groups (bytecode.toml's op codes)
QUIT_STOP = "any:0x0f4"  # the game's quit once the scene ran (the playthrough's stop, utsusemi.bgi.player)
ENDED = "the run ended first"  # the manifest's reason for a picture due after the run's end (patch 0005)


# ---- the ops ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Spec:
    """What the points need of bytecode.toml: the visual ops and those whose `staged` is `always` or a flag."""

    visual: frozenset[str]
    staged_always: frozenset[str]
    staged_flag: frozenset[str]


def read_spec(path: Path = BYTECODE) -> Spec:
    ops = tomllib.loads(path.read_text(encoding="utf-8"))["op"]
    return Spec(
        frozenset(o["name"] for o in ops if o["code"] in VISUAL_CODES and o["name"] not in NOT_VISUAL),
        frozenset(o["name"] for o in ops if o.get("staged") == "always"),
        frozenset(o["name"] for o in ops if o.get("staged") == "flag"),
    )


def ms(v: Any) -> int | None:
    """An operand as ms: a number, an immediate value; None for a value the IR does not hold (a variable)."""
    if isinstance(v, int):
        return v
    if isinstance(v, dict) and v.get("val") == "imm" and isinstance(v.get("n"), int):
        return int(v["n"])
    return None


def arg(o: Mapping[str, Any], name: str) -> int:
    v = ms(o["args"].get(name, 0))
    return v or 0


@dataclass
class Change:
    """A visual change of a site: from its start, ms into the site, for `length` ms (None: it does not end)."""

    start: int
    length: int | None


def own_delay(o: Mapping[str, Any]) -> int:
    """How far into a visual op its change starts (ms): a transition's commit frame (the frame that runs the op
    draws the old state and takes the snapshot, the next applies the batch and starts the fade: COMMIT_FADE's doc)
    and its lead; an effect layer's off and a frame sequence's lead."""
    n = o["op"]
    if n.startswith("COMMIT_") and n != "COMMIT_NOW":
        return FRAME_MS + arg(o, "lead")
    if n == "BG_SEQ" or (n.endswith("_OFF") and n != "PARTICLES_OFF"):
        return arg(o, "lead")
    return 0


ENDLESS = frozenset({"OBJ_SCROLL", "SWAY"})  # they run until another op stops them
PRODUCTS = {"SHAKE": ("count", "segment", "tick"), "QUAKE": ("cycles", "frames", "step")}  # segments of ticks, cycles
SUMS = {"OBJ_SET": ("fade",), "OBJ_REMOVE": ("fade",), "SHAKE_STOP": ("settle",), "COMMIT_MOVE": ("time", "hold")}


def own_length(o: Mapping[str, Any], tracks: Mapping[str, Any]) -> int | None:
    """How long a visual op's change runs (ms) from its start (`own_delay`), from its operands; None when it does
    not end by itself (`ENDLESS`, a looping track). The others take their `time` (BG_SET none: an instant)."""
    n = o["op"]
    if n in ENDLESS:
        return None
    if n == "OBJ_TRACK":
        track = tracks.get(str(o["args"].get("track", {}).get("asset", "")))
        if not track or track.get("loop", -1) >= 0 or not track.get("keyframes"):
            return None
        return int(track["keyframes"][-1][0])
    if n in PRODUCTS:
        return math.prod(arg(o, k) for k in PRODUCTS[n])
    return sum(arg(o, k) for k in SUMS.get(n, ("time",)))


UNKNOWN_WAITS = frozenset(
    {"MSG", "CHOICE", "MENU", "WAIT_CLICK", "WAIT_UNTIL", "VOICE_WAIT", "SE_WAIT", "MOVIE", "MUS_STOP", "CALL"}
)


@dataclass
class Site:
    """One source site, placed from its start (ms): its visual changes, its pages (a waiting MSG's start), the
    visual ops it runs (`kind`), and whether a wait the operands do not give cut it short (`cut`)."""

    src: int
    changes: list[Change] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    kind: list[str] = field(default_factory=list)
    cut: bool = False


def _window(o: Mapping[str, Any], shown: bool) -> tuple[int, bool]:
    """A window op's wait (ms) where it changes the window's state, and the state after it."""
    n = o["op"]
    changes = (n == "WINDOW_HIDE" and shown) or (n == "WINDOW_SHOW" and not shown)
    if not changes:
        return 0, shown
    return (arg(o, "lead") + arg(o, "tail")) * FRAME_MS + arg(o, "fade"), n == "WINDOW_SHOW"


def _flags(o: Mapping[str, Any]) -> int:
    f = o["args"].get("flags", 0)
    return f if isinstance(f, int) else 0


def place(ops: Iterable[Mapping[str, Any]], spec: Spec, tracks: Mapping[str, Any], state: dict[str, Any]) -> list[Site]:
    """The sites of one unit's ops (body order), each op placed from its site's start; `state` carries the message
    window's state ("shown") and the staged changes not yet committed ("batch": their lengths) from unit to unit in the
    cut's order (a session starts with the window hidden and no batch)."""
    sites: dict[int, Site] = {}
    order: list[Site] = []
    t = 0
    for o in ops:
        src = o.get("src")
        if src is None:
            continue
        if src not in sites:
            sites[src] = Site(src)
            order.append(sites[src])
            t = 0
        s, n = sites[src], o["op"]
        if s.cut:
            continue
        if n in ("WINDOW_HIDE", "WINDOW_SHOW"):
            wait, state["shown"] = _window(o, state["shown"])
            t += wait
        elif n == "WAIT":
            t += arg(o, "time")
        elif n == "PAUSE":
            t += arg(o, "yields") * FRAME_MS + arg(o, "time")
        elif n == "MODE":
            t += arg(o, "hold") * FRAME_MS
        elif n == "WAIT_FX":
            ends = [c.start + c.length for c in s.changes if c.length is not None]
            t = max([t, *ends]) + (FRAME_MS if _flags(o) & 0x2 else 0)
        elif n == "MSG":  # its typing (and with its wait flag, the reader's time): a page
            if _flags(o) & 0x1:
                s.pages.append(t)
            s.cut = True
        elif n == "MUS_STOP" and not _flags(o) & 0x1:  # no wait for its fade: its hold's yields only
            t += arg(o, "hold") * FRAME_MS
        elif n in UNKNOWN_WAITS:
            s.cut = True
        elif n in spec.visual:
            t = _visual(o, s, t, spec, tracks, state)
    return order


def _visual(o: Mapping[str, Any], s: Site, t: int, spec: Spec, tracks: Mapping[str, Any], state: dict[str, Any]) -> int:
    """A visual op of site `s` at `t` ms into it: its change (a staged one into the batch, which its commit runs:
    COMMIT_NOW for the batch's longest change, a transition for its own), named after the change (`Site.kind`: the
    batch's ops before COMMIT_NOW, the transition before its batch's); where the script waits on it, the site's
    time after it."""
    n = o["op"]
    length = own_length(o, tracks)
    if n in spec.staged_always or (n in spec.staged_flag and _flags(o) & 0x1):
        state["batch"].append((n, length))
        return t
    batch = state["batch"] if n.startswith("COMMIT_") else []
    if n.startswith("COMMIT_"):
        state["batch"] = []
    if n == "COMMIT_NOW":
        if not batch:
            return t  # an empty batch applies nothing
        lengths = [x for _, x in batch]
        length = None if None in lengths else max(x for x in lengths if x is not None)
        s.changes.append(Change(t, length))
        s.kind += [*(m for m, _ in batch), n]
        if _flags(o) & 0x1 and length is not None:
            t += length + arg(o, "tail") * FRAME_MS
        return t
    delay = own_delay(o)
    s.changes.append(Change(t + delay, length))
    s.kind += [n, *(m for m, _ in batch)]
    return t + delay + length if n.startswith("COMMIT_") and length is not None else t


def unit_ops(doc: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """A unit's ops in body order (a batch's camera and commit in that order)."""
    for e in doc["unit"]["body"]:
        if "op" in e:
            yield e
        elif "batch" in e:
            for key in ("camera", "commit"):
                if isinstance(e["batch"].get(key), dict):
                    yield e["batch"][key]


# ---- the points ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Point:
    src: int
    dt: int
    label: str


def site_points(s: Site) -> list[Point]:
    """A visual site's points: the middle of its change and a frame after its end (`END_FRAMES`), or RUN_MS in when
    it does not end."""
    if not s.changes:
        return []
    a = min(c.start for c in s.changes)
    label = s.kind[0]
    if any(c.length is None for c in s.changes):
        return [Point(s.src, a + RUN_MS, f"run:{label}")]
    b = max(c.start + (c.length or 0) for c in s.changes)
    out = [Point(s.src, (a + b) // 2, f"mid:{label}")] if b - a >= 2 * FRAME_MS else []
    return [*out, Point(s.src, b + END_FRAMES * FRAME_MS, f"end:{label}")]


def spread(n: int) -> list[int]:
    """0 .. n-1 in an order whose every prefix is spread over the range (bisection: 0, 1/2, 1/4, 3/4, ...)."""
    out: list[int] = []
    seen: set[int] = set()
    k = 0
    while len(out) < n:
        frac, bit, x = Fraction(0), Fraction(1, 2), k
        while x:
            frac += bit if x & 1 else 0
            bit /= 2
            x >>= 1
        i = int(frac * n)
        if i not in seen:
            seen.add(i)
            out.append(i)
        k += 1
    return out


def choose_sites(sites: list[Site], budget: int) -> list[Site]:
    """The visual sites whose points fit `budget`: every one when all fit; else round robin over the kinds of site
    (the set of visual ops, in the order the unit first has each), each kind's sites spread over the unit."""
    pts = {id(s): len(site_points(s)) for s in sites}
    if sum(pts.values()) <= budget:
        return sites
    kinds: dict[tuple[str, ...], list[Site]] = {}
    for s in sites:
        kinds.setdefault(tuple(sorted(set(s.kind))), []).append(s)
    queues = [[members[i] for i in spread(len(members))] for members in kinds.values()]
    chosen: list[Site] = []
    left = budget
    while any(queues):
        for q in queues:
            if q and pts[id(q[0])] <= left:
                left -= pts[id(q[0])]
                chosen.append(q.pop(0))
            elif q:
                q.clear()  # the kind's next site no longer fits
    return sorted(chosen, key=lambda s: s.src)


def unit_points(sites: list[Site], budget: int = BUDGET) -> tuple[list[Point], dict[str, int]]:
    """One unit's points within its budget, and its counts."""
    visual = [s for s in sites if s.changes]
    pages = [(s.src, t) for s in sites for t in s.pages]
    share = int(budget * VISUAL_SHARE) if pages else budget
    chosen = choose_sites(visual, share)
    points = [p for s in chosen for p in site_points(s)]
    left = budget - len(points)
    take = (
        pages
        if left >= len(pages)
        else [pages[int((i + Fraction(1, 2)) * len(pages) / left)] for i in range(max(0, left))]
    )
    points += [Point(src, t + PAGE_MS, "page:MSG") for src, t in take]
    points.sort(key=lambda p: (p.src, p.dt))
    facts = {
        "sites": len(sites),
        "visual_sites": len(visual),
        "visual_sites_chosen": len(chosen),
        "pages": len(pages),
        "pages_chosen": len(take),
        "sites_cut_short": sum(s.cut for s in sites),
        "points": len(points),
    }
    return points, facts


def cut_units(run: Path) -> list[str]:
    """The cut's file hashes (`cut_files`) of a playthrough run's folder."""
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    return [fnv1a64(n) for n in cut_files([str(e["file"]) for e in summary["entered"]])]


def covered_units(paths: Iterable[Path]) -> set[str]:
    """The units earlier points files have points in (the first field of their point lines)."""
    out: set[str] = set()
    for p in paths:
        for line in p.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#"):
                out.add(line.split()[0])
    return out


def ran_sites(run: Path) -> set[tuple[str, int]]:
    """The sites (file hash, offset) the playthrough run's trace ran a command at: the cut's path (a unit's other
    branches never come up with the run's choices, so a point there is never taken)."""
    out: set[tuple[str, int]] = set()
    with (run / "trace.jsonl").open(encoding="utf-8") as f:
        for line in f:
            if line.startswith('{"ev":"cmd"'):
                e = json.loads(line)
                if e.get("file"):
                    out.add((fnv1a64(str(e["file"])), int(str(e["off"]), 16)))
    return out


def read_units(ir: Path) -> dict[str, Path]:
    """The IR units by file hash."""
    out: dict[str, Path] = {}
    for p in sorted((ir / "units").glob("*.json")):
        with p.open(encoding="utf-8") as f:
            out[json.load(f)["unit"]["file_hash"]] = p
    return out


def points_file(points: Mapping[str, list[Point]]) -> str:
    lines = ["# T-PIX points (tools/tpix_ref.py): HASH 0xOFF DT LABEL; the reference player's BGI_TRACE_POINTS"]
    for h, ps in points.items():
        lines += [f"{h} {p.src:#x} {p.dt} {p.label}" for p in ps]
    return "\n".join(lines) + "\n"


def make_points(ir: Path, run: Path, spec: Spec, covered: set[str] | None = None) -> tuple[str, dict[str, Any]]:
    """The points file of the cut `run` names, and its facts; a unit in `covered` (an earlier cut's: it has its
    frames) gets no points, but is placed all the same (the window and the batch carry over)."""
    units = read_units(ir)
    cut = cut_units(run)
    missing = [h for h in cut if h not in units]
    if missing:
        raise UsageError(f"the IR has no unit for {len(missing)} of the cut's files (first {missing[0]})")
    ran = ran_sites(run)
    state: dict[str, Any] = {"shown": False, "batch": []}
    per: dict[str, list[Point]] = {}
    facts: dict[str, Any] = {"cut": [], "frame_ms": FRAME_MS, "budget_per_unit": BUDGET}
    for h in cut:
        doc = json.loads(units[h].read_text(encoding="utf-8"))
        placed = place(unit_ops(doc), spec, doc.get("tracks", {}), state)
        if h in (covered or set()):
            facts["cut"].append({"unit": h, "covered": True})
            continue
        sites = [s for s in placed if (h, s.src) in ran]
        per[h], f = unit_points(sites)
        facts["cut"].append({"unit": h, **f, "sites_not_on_the_path": len(placed) - len(sites)})
    facts["points"] = sum(len(v) for v in per.values())
    facts["labels"] = dict(sorted(Counter(p.label.split(":")[0] for v in per.values() for p in v).items()))
    return points_file(per), facts


# ---- the reference run --------------------------------------------------------------------------------------------


def route_budget_ms(game: Path, inventory: Path, entered: Iterable[str]) -> int:
    """The run's limit on the game clock: the auto-mode bound of each file the route enters
    (`player.scene_budget_ms`, ruling N-14: no fixed hour), summed; the run fails when it ends before the quit."""
    names = set(entered)
    voices = player.voice_lengths(inventory)
    return sum(
        player.scene_budget_ms(scenario.parse(payload), voices)
        for _, name, payload in census.scenario_entries(game)
        if name.lower() in names
    )


def reference(game: Path, run: Path, points: Path, out: Path, inventory: Path, traces: Path | None) -> dict[str, Any]:
    """Run the reference over the playthrough run's route with the points (see the module text); the facts."""
    route = read_route(run)
    if out.exists():
        shutil.rmtree(out)
    for d in ("frames", "states"):
        (out / d).mkdir(parents=True)
    shutil.copyfile(points, out / "points.txt")
    if points.with_suffix(".json").is_file():  # the points' facts (`points`)
        shutil.copyfile(points.with_suffix(".json"), out / "points.json")
    budget = route_budget_ms(game, inventory, route.entered)
    timeout = max(player.WALL_TIMEOUT_MIN_S, budget // 1000)
    host, eng = player.find_player(True), player.engine_args(game, None)
    (out / "state-in.txt").write_text(player.format_state(auto_state(route)), encoding="utf-8")
    extra = {
        "BGI_TRACE_JSONL_SCENE": route.cut[0],
        "BGI_TRACE_CHOOSE": route.choose,
        "BGI_TRACE_STATE_IN": out / "state-in.txt",
        "BGI_TRACE_STATE_AT": SKIPS_MAIN[1],
        "BGI_TRACE_JSONL": out / "trace.jsonl",
        "BGI_TRACE_JSONL_STOP": QUIT_STOP,
        "BGI_TRACE_JSONL_STALL": player.STALL_MS,
        "BGI_TRACE_POINTS": out / "points.txt",
        "BGI_TRACE_POINTS_DIR": out / "frames",
        "BGI_TRACE_STATE_REGIONS": ",".join(f"{o}:{n}" for o, n in (player.GLOBAL_REGION, player.LOCAL_REGION)),
        "BGI_TRACE_STATE_DIR": out / "states",
    }
    # a pass per click wait: one that stalls on a click wait is run again with the player's click there (the host
    # is deterministic: the new pass is the old one up to the click)
    clicks: list[str] = []
    tokens = click_tokens()
    wall = time.monotonic()
    while True:
        for d in ("frames", "states"):
            shutil.rmtree(out / d)
            (out / d).mkdir()
        (out / "input.txt").write_text("\n".join([route.start, *clicks]) + "\n", encoding="utf-8")
        env = player.engine_env(out, game, extra)
        host_args = [f"--run={budget}", "--every=0", f"--input={out / 'input.txt'}"]
        player.run_host(host, host_args, eng, env, out / "run.log", timeout)
        events: Sequence[Mapping[str, Any]] = player.read_trace(out / "trace.jsonl")
        t0 = click_wait(events, tokens)
        if t0 is None or click_line(t0) in clicks:
            break
        clicks.append(click_line(t0))
    wall = time.monotonic() - wall
    shutil.rmtree(out / "data", ignore_errors=True)

    lines = (out / "frames" / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    manifest: list[dict[str, Any]] = [json.loads(x) for x in lines]
    shots = [m for m in manifest if m["ev"] == "shot"]
    end: dict[str, Any] = next((m for m in manifest if m["ev"] == "end"), {})
    stop_ev = next((e for e in events if e.get("ev") == "stop"), {})
    played = {p.name for p in (run / "states").glob("*.state")} if (run / "states").is_dir() else set()
    states = [p for p in sorted((out / "states").glob("*.state")) if p.name in played]
    facts: dict[str, Any] = {
        "route_problems": route_problems(route, events),
        "choose": hashed_policy(route.choose),
        "lasting_state_in": route.state_in is not None,
        "cut_units": len(route.cut),
        "choices": len(route.choices),
        "choices_not_first": sum(1 for c in route.choices if c[5] and c[4] != c[5][0]),
        "budget_ms": budget,
        "click_waits_answered": len(clicks),
        "game_ms": stop_ev.get("t"),
        "wall_s": round(wall),
        "commands": sum(1 for e in events if e.get("ev") == "cmd"),
        "clock_lines": sum(1 for e in events if e.get("ev") == "clock"),
        "unit_states_equal": [
            sum((run / "states" / p.name).read_bytes() == p.read_bytes() for p in states),
            len(played),
        ],
        "points": end.get("points"),
        "points_reached": end.get("reached"),
        "pictures_asked": end.get("shots"),
        "pictures_taken": end.get("taken"),
        "not_taken": dict(Counter(str(m["why"]) for m in shots if m.get("png") is None)),
        "sizes": dict(Counter(f"{m['w']}x{m['h']}" for m in shots if m.get("png"))),
        "visits_over_one": sum(1 for m in shots if m["visit"] > 1),
        "frame_bytes": sum((out / "frames" / m["png"]).stat().st_size for m in shots if m.get("png")),
        "standard_traces": compare_standard(traces, route.entered, events) if traces else {},
    }
    (out / "choices.json").write_text(  # the route's choices by hash: what our side must answer to run it
        json.dumps([[fnv1a64(c[0]), c[1], c[2], c[3], c[4], list(c[5])] for c in route.choices]) + "\n",
        encoding="utf-8",
    )
    (out / "run.json").write_text(json.dumps(facts, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return facts


# ---- the command line ---------------------------------------------------------------------------------------------


def _text(doc: Mapping[str, Any]) -> str:
    return "\n".join(f"tpix_ref: {k}: {json.dumps(v, sort_keys=True)}" for k, v in doc.items())


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tpix_ref.py", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("points", help="the points of a cut, from the IR units")
    p.add_argument("--ir", required=True, type=Path, help="DATA_OUT/ir (its units/)")
    p.add_argument("--run", required=True, type=Path, help="the playthrough run whose units are the cut")
    p.add_argument("--out", required=True, type=Path, help="the points file (outside the repository)")
    p.add_argument(
        "--covered", action="append", default=[], type=Path, help="an earlier cut's points file: its units get none"
    )
    p.add_argument("--json", action="store_true")
    r = sub.add_parser("ref", help="the reference's frames at the points")
    r.add_argument("--game", required=True, type=Path, help="the JP copy's folder")
    r.add_argument("--run", required=True, type=Path, help="the playthrough run whose route the run plays")
    r.add_argument("--points", required=True, type=Path, help="the points file (`points`)")
    r.add_argument("--inventory", required=True, type=Path, help="the JP copy's entries.csv (the voices of the budget)")
    r.add_argument("--traces", type=Path, help="DATA_OUT/jp: its standard auto traces of the route's files compared")
    r.add_argument("--out", required=True, type=Path, help="the run's folder, made afresh (outside the repository)")
    r.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        if a.cmd == "points":
            for path, what in ((a.ir / "units", "IR units"), (a.run, "playthrough run")):
                common.existing(path, what, folder=True)
            out = common.outside_repo(a.out)
            for c in a.covered:
                common.existing(c, "covered points file")
            text, doc = make_points(a.ir, a.run, read_spec(), covered_units(a.covered))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            (out.parent / f"{out.stem}.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
            ok = True
        else:
            for path, what in (
                (a.game, "JP copy"),
                (a.run, "playthrough run"),
                *(((a.traces, "traces"),) if a.traces else ()),
            ):
                common.existing(path, what, folder=True)
            common.existing(a.points, "points file")
            common.existing(a.inventory, "inventory")
            doc = reference(a.game, a.run, a.points, common.outside_repo(a.out), a.inventory, a.traces)
            # the playthrough run's route, to the game's quit; a picture due after the quit cannot be taken, any
            # other picture not taken fails
            ok = not doc["route_problems"] and set(doc["not_taken"]) <= {ENDED}
    except common.MissingInputError as exc:
        print(f"tpix_ref: {exc}", file=sys.stderr)
        return 3
    except (UsageError, common.ConverterError) as exc:
        print(f"tpix_ref: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, UsageError | common.DataRuleError) else 1
    print(json.dumps(doc, sort_keys=True, separators=(",", ":")) if a.json else _text(doc))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
