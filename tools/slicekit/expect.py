# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The converter's side of the slice: the opening's session by `ir.timeline` (T-HOSTRUN's statement on the real
package) and the pixel oracle's dump times (testing.md section 4).

The session starts at the game's Main as a new game does (the front end's new-game root, `Game.entry`; the package names
its unit in its header's entry, which `entry_unit` checks, ruling LR-134) and runs in auto mode with the planning pacing
(the player's default auto wait and typing speed: what the runtime's oracle run uses), the first option of every choice
and the first offered button of every menu (the runtime's oracle input, `us_app_env_t.oracle`), through the opening's
units Main calls in turn, and ends once Main's first MENU has ended (the cut: the units the reference's playthrough run
entered after Main, record 291). Its units are the package's: `convert`'s middle (passes 1-10, `cli.convert.middle`),
the one the conversion kept (`kept`: `convert --middle`) or run again over the copies (`middle`), then the unit-block
PRELOADs the packer placed for the package's block sizes (the plan's
`preloads` at the sizes the package's directory holds, `psp.pack._blocks`' fixed point), with each unit's seen reads
moved with them.

A point of points.txt ("HASH 0xOFF DT LABEL", tools/tpix_ref.py) is dumped at its site's first op's virtual start + DT
ms, for every visit (a run of consecutive steps at the site): the frame shown at that instant, on our run's clock
(ruling LR-60: the steps at the starts the host run gave them, `own_steps`; the host and the EBOOT run one trace,
INV-SCR-4, which the smoke run checks)."""

from __future__ import annotations

import bisect
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from utsusemi import common
from utsusemi.gen import ops as g
from utsusemi.gen import tests as gt
from utsusemi.ir.clock import VBLANK_US
from utsusemi.ir.presents import ENDLESS

from .package import Directory

if TYPE_CHECKING:
    from utsusemi.bgi.lower import Game
    from utsusemi.bgi.resolve import Resolver
    from utsusemi.ir.clock import Step
    from utsusemi.ir.layout import UnitLayout
    from utsusemi.ir.plan import Plan

STEPS_MAX = 2_000_000  # a session past this many steps does not end at its menu
VM_OPS = frozenset({"JUMP", "JUMP_IF", "SET", "CALC", "CALL", "RET", "END", "RAND", "CLOCK"})


@dataclass(frozen=True)
class Copies:
    """The copies and the inputs `convert` reads, in data-check's layout under `data`."""

    game: Path
    en_game: Path
    data: Path
    fonts: Path

    @property
    def steam(self) -> bool:
        """The Steam mode's inputs (data-check.sh with GAME_EN alone: the EN copy's census and inventory, no JP copy's;
        ruling LR-336): `game` is the EN copy, in both places."""
        return not (self.data / "jp" / "census").is_dir() and (self.data / "en" / "census").is_dir()

    @property
    def census(self) -> Path:
        return self.data / ("en" if self.steam else "jp") / "census"

    @property
    def entries(self) -> Path:
        return self.data / ("en" if self.steam else "jp") / "inventory" / "entries.csv"

    @property
    def en_entries(self) -> Path:
        return self.data / "en" / "inventory" / "entries.csv"


class EntryError(Exception):
    """The package's header names another unit than the front end's new-game root."""


def entry_unit(d: Directory, root: str) -> int:
    """The package's new-game unit, its header's entry, which must be the unit of `root`, the front end's new-game root
    (ruling LR-134): a package that would start a new game elsewhere fails (EntryError)."""
    want = d.units.get(common.fnv1a64(root.encode("utf-8")))
    if want != d.header.entry:
        raise EntryError(f"the package's entry is unit {d.header.entry}, its new-game root's is {want}")
    return d.header.entry


def hashed(name: str) -> str:
    return f"{common.fnv1a64(name.encode('utf-8')):016x}"


def middle(c: Copies, ir_out: Path) -> tuple[Game, dict[str, UnitLayout], Resolver, Plan]:
    """`convert`'s passes 1-10 and its plan (`cli.convert.middle`), with the game, the layouts and the resolver the
    planning pacing reads; the passes' files go to `ir_out`."""
    from utsusemi.bgi import resolve
    from utsusemi.bgi.profiles.subahibi import interface as pi
    from utsusemi.bgi.profiles.subahibi import pacing, steam
    from utsusemi.cli import plan, textlayout, timeline
    from utsusemi.cli.ir import _pictures, lowered
    from utsusemi.psp import target

    game, resolver = lowered(c.game, c.census, c.entries)
    texts, _, _ = textlayout.run_text(game, None if c.steam else c.data / "align")
    layouts, _, _ = textlayout.run_layout(game, texts, c.fonts)
    en = resolver if c.steam else resolve.read_inventory(c.en_entries, pi.SPEAKERS)
    pictures = _pictures((c.game, c.en_game), (c.entries, c.en_entries), c.steam)
    inputs = (c.data / "channels" / "channels.json", pictures)
    layouts, _, _, (stored, routes, lists, blocks) = timeline.passes_5_10(
        game, layouts, (resolver, en), ir_out, target.psp_target(c.fonts), inputs
    )
    # the package's pacing (utsusemi convert: the profile's; the Steam mode the JP reference's)
    frames = steam.SKIP_FRAMES_PER_PAGE if c.steam else pacing.SKIP_FRAMES_PER_PAGE
    planned, _ = plan.build(game, layouts, resolver, (stored, routes or {}, lists, blocks), frames)
    return game, layouts, resolver, planned


def kept(path: Path) -> tuple[Game, dict[str, UnitLayout], Resolver, Plan]:
    """The middle a conversion kept (`utsusemi convert --middle`, `cli.convert`): the lowered game, its layouts, the
    resolver and the plan the package was made from, as `middle` returns them."""
    import pickle
    import sys

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))  # the IR's nesting, pickled
    with path.open("rb") as f:
        game, layouts, resolver, planned = pickle.load(f)  # our own file, the conversion's
    return game, layouts, resolver, planned


def write_expect(
    out: Path, c: Copies, d: Directory, middled: tuple[Game, dict[str, UnitLayout], Resolver, Plan]
) -> dict[str, Any]:
    """`slice.py expect`'s files from the middle's run (`middle`) and the package's directory: the session's steps
    (RUN/steps.jsonl), the pictures the plan names with their keys' hashes (RUN/pictures.txt: asset id, key hash,
    English, has alpha) and RUN/expect.json, the document returned."""
    game, layouts, resolver, planned = middled
    root = entry_unit(d, game.entry)  # the package's entry is the front end's new-game root (ruling LR-134)
    steps = write_steps(out / "steps.jsonl", session(game, layouts, resolver, planned, d))
    doc: dict[str, Any] = {
        "root_unit": root,
        "steps": len(steps),
        "ops": sum(1 for s in steps if s["op"] not in VM_OPS),
        "units_entered": len({s["u"] for s in steps}),
        "virtual_end_us": steps[-1]["end"] if steps else 0,
        "last_op": steps[-1]["op"] if steps else "",
    }
    pics = pictures(planned, c)
    with (out / "pictures.txt").open("w", encoding="utf-8") as f:
        f.writelines(f"{aid} {k:016x} {int(en)} {int(alpha)}\n" for aid, k, en, alpha in pics)
    doc["pictures"] = len(pics)
    doc["pictures_en"] = sum(1 for p in pics if p[2])
    doc["pictures_without_alpha"] = sum(1 for p in pics if not p[3])
    (out / "expect.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def packaged(planned: Plan, d: Directory) -> tuple[dict[str, Any], dict[str, dict[int, tuple[int, ...]]]]:
    """The units as the package holds them (the unit-block PRELOADs placed for its blocks' arena bytes) and their seen
    reads (per unit and body index, the sites read before that item)."""
    from utsusemi.psp import package

    script = package.script(planned)
    names = [u.unit.name for u in script.units]
    sizes = {n: d.arena_bytes(d.units[common.fnv1a64(n.encode("utf-8"))]) for n in names}
    units = list(script.preloads(sizes)) if script.preloads is not None else list(script.units)
    seen: dict[str, dict[int, tuple[int, ...]]] = {}
    for u in units:
        rows: dict[int, list[int]] = {}
        for src, at in u.seen.reads:
            rows.setdefault(at, []).append(src)
        seen[u.unit.name] = {at: tuple(s) for at, s in rows.items()}
    return {u.unit.name: u.unit for u in units}, seen


def session(
    game: Game, layouts: Mapping[str, UnitLayout], resolver: Resolver, planned: Plan, d: Directory
) -> Iterator[Step]:
    """The opening's session (see the module text): its steps up to and with Main's first MENU."""
    from utsusemi.cli import timeline
    from utsusemi.ir import timeline as tl
    from utsusemi.ir.clock import first_offered

    units, seen = packaged(planned, d)
    pacing = timeline.planning_pacing(game, resolver, layouts)
    clock = tl.Timeline(units, pacing, game.menus, seen=seen)
    for k, st in enumerate(clock.run(game.entry, first_offered)):
        if k >= STEPS_MAX:
            raise RuntimeError(f"the session runs past {STEPS_MAX} steps without its menu")
        yield st
        if st.op == "MENU":
            return


PICTURE_CLASSES = ("ui", "bg", "cg", "obj", "fx")


def _inventory(path: Path) -> dict[tuple[str, str], int]:
    """An inventory's entries.csv: (archive, entry name), lower case -> bits per pixel."""
    import csv

    with path.open(encoding="utf-8", newline="") as f:
        return {(r["archive"].lower(), r["name"].lower()): int(r["bpp"] or 0) for r in csv.DictReader(f)}


def pictures(planned: Plan, c: Copies) -> list[tuple[int, int, bool, bool]]:
    """The package's pictures (`sources`) with the copies' inventories and the game profile's hints table (`hints.json`,
    per source key's hash the copy the port shows: pictures.json's decision, ADR-0088; `cli.preload`'s frames read it
    alike)."""
    from utsusemi.bgi import profile
    from utsusemi.cli.review import _sources

    assets = [(a.cls, a.identity) for a in planned.assets]
    return sources(assets, _inventory(c.entries), _inventory(c.en_entries), _sources(profile.PROFILE_DIR))


def sources(
    assets: Iterable[tuple[str, str]],
    jp: Mapping[tuple[str, str], int],
    en: Mapping[tuple[str, str], int],
    shows: Mapping[str, str],
) -> list[tuple[int, int, bool, bool]]:
    """The pictures among `assets` (class, identity): (pack id, key, from the EN copy, with alpha). Ids are dense per
    class in key order (spec/formats.toml [pack]); a picture comes from the EN copy when `shows` (key hash -> copy)
    names the EN copy for a source key its identity names (`bgi.hints.source_keys`: itself, or a derived picture's
    sources); its alpha from that copy's inventory row (`_inventory`) of its first source key (32 bits per pixel; the
    two copies' archives and entries share their names, case aside)."""
    from utsusemi.bgi import hints
    from utsusemi.gen import formats as gf
    from utsusemi.psp.pack import key

    out = []
    for cls in PICTURE_CLASSES:
        ids = sorted((ident for c, ident in assets if c == cls), key=key)
        for index, ident in enumerate(ids):
            keys = hints.source_keys(ident)
            from_en = any(shows.get(hints.key_hash(k)) == "en" for k in keys)
            src = keys[0].removeprefix("src:").rsplit(":", 1)[0] if keys else ""
            archive, _, entry = src.lower().partition("/")
            bpp = (en if from_en else jp).get((archive, entry), 32)
            aid = gf.CLASSES[cls] << gf.KEY_ASSET_INDEX_BITS | index
            out.append((aid, key(ident), from_en, bpp == 32))
    return out


def step_doc(st: Step) -> dict[str, Any]:
    """A step as steps.jsonl holds it: its unit's file hash, source offset, op, virtual start and end (us), and the
    timed changes it started (`Step.levels`, shakes aside), each as its start and natural end from the step's start
    (us; the end ENDLESS for one an op ends)."""
    doc: dict[str, Any] = {"u": hashed(st.unit), "src": st.src, "op": st.op, "us": st.us, "end": st.us_end}
    if st.levels:
        doc["chg"] = [[r.start - st.us, ENDLESS if r.natural == ENDLESS else r.natural - st.us] for r in st.levels]
    return doc


TIMING_FRAMES = gt.CHECK_T_PIX_TIMING_TOLERANCE_FRAMES  # a mid-transition frame's timing tolerance
# The ops that change what T-PIX compares (the bytecode's `draws`; the text inside the window aside: T-PIX masks the
# window while it shows, so its showing and its style count)
WINDOW_OPS = frozenset({"PAGE", "MSG", "WINDOW_BAR"})
SCENE_OPS = frozenset(c.SPEC.name for c in g.OPS.values() if c.SPEC.draws != "never") - WINDOW_OPS
WINDOW_SHOWING = frozenset({"WINDOW_SHOW", "WINDOW_HIDE", "WINDOW_STYLE"})  # their fades end where their waits do


@dataclass(frozen=True)
class Point:
    """A line of points.txt: the site (file hash, source offset), DT ms and its label, and its line number."""

    line: int
    file: str
    off: int
    dt: int
    label: str


def read_points(path: Path) -> list[Point]:
    """points.txt's points ("HASH 0xOFF DT LABEL"; `#` lines are comments), numbered by line from 1."""
    out = []
    for n, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not text.strip() or text.startswith("#"):
            continue
        h, off, dt, label = text.split()
        out.append(Point(n, h, int(off, 16), int(dt), label))
    return out


Site = tuple[str, int]  # (file hash, source offset)


@dataclass(frozen=True)
class Reference:
    """The reference run's clock (tools/tpix_ref.py's run folder): per points line the start of its site's command
    and the time its frame was taken at (ms, its manifest's `t0` and `t`: the first visit, the one the reference
    took), and per site the starts (ms) of its commands in the run's order (its trace's `cmd` lines)."""

    shots: Mapping[int, tuple[int, int]]
    starts: Mapping[Site, tuple[int, ...]]


def read_reference(folder: Path) -> Reference:
    """The reference run's clock from its folder (frames/manifest.jsonl, trace.jsonl; sites by the FNV-1a 64 of the
    lower-case file name, as points.txt names them)."""
    shots: dict[int, tuple[int, int]] = {}
    for text in (folder / "frames" / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(text)
        if e.get("ev") == "shot" and e.get("visit", 1) == 1:
            shots[int(e["line"])] = (int(e["t0"]), int(e["t"]))
    starts: dict[Site, list[int]] = {}
    with (folder / "trace.jsonl").open(encoding="utf-8") as f:
        for text in f:
            e = json.loads(text)
            if e.get("ev") == "cmd" and e.get("off") is not None:  # a command without a site (a helper's) aside
                off = e["off"] if isinstance(e["off"], int) else int(str(e["off"]), 16)
                starts.setdefault((hashed(str(e["file"]).lower()), off), []).append(int(e["t0"]))
    return Reference(shots, {k: tuple(v) for k, v in starts.items()})


def visits(steps: Iterable[Mapping[str, Any]]) -> dict[Site, list[int]]:
    """Per site (file hash, source offset), the virtual start (us) of the first op of each of its visits: each run of
    consecutive steps at the site."""
    return _walk(steps)[0]


@dataclass(frozen=True)
class Change:
    """A timed change a step started (steps.jsonl's `chg`): the site and visit (from 0) of that step, its start and
    natural end on the steps' clock (us; None for one an op ends)."""

    site: Site
    visit: int
    start: int
    end: int | None


def _walk(steps: Iterable[Mapping[str, Any]]) -> tuple[dict[Site, list[int]], list[Change]]:
    """The sites' visits (`visits`) and the timed changes the steps started, each with its step's site visit."""
    out: dict[Site, list[int]] = {}
    changes: list[Change] = []
    last: Site | None = None
    for st in steps:
        site = (str(st["u"]), int(st["src"])) if st["src"] is not None else None
        if site is not None and site != last:
            out.setdefault(site, []).append(int(st["us"]))
        last = site
        if site is not None:
            for start, end in st.get("chg", ()):
                us = int(st["us"])
                changes.append(Change(site, len(out[site]) - 1, us + start, None if end == ENDLESS else us + end))
    return out, changes


def own_steps(
    steps: Sequence[Mapping[str, Any]], run: Sequence[tuple[int, int, str, int, int]]
) -> list[dict[str, Any]]:
    """The timeline's steps at the virtual starts the runtime's run gave them (T-PIX dumps at our run's site start + DT,
    ruling LR-60; `run`: the run's ops, `hostrun.Run.ops`): its ops and the timeline's steps paired in order with the
    VM's own ops stepped over on both sides (they take no time, and the runtime runs some the timeline folds), while
    their names agree, each step taking its op's start; a VM step the start of the next paired step (none of its own);
    the steps past the pairing dropped."""
    ops = [o for o in run if o[2] not in VM_OPS]
    out: list[dict[str, Any]] = []
    held: list[Mapping[str, Any]] = []  # VM steps waiting for the next paired step's start
    k = 0
    for st in steps:
        if st["op"] in VM_OPS:
            held.append(st)
            continue
        if k >= len(ops) or ops[k][2] != st["op"]:
            break
        out += [{**h, "us": ops[k][3]} for h in held] + [{**st, "us": ops[k][3], "end": ops[k][4]}]
        held = []
        k += 1
    return out


def _events(steps: Sequence[Mapping[str, Any]], changes: Sequence[Change]) -> list[int]:
    """The instants (us, sorted) at which what T-PIX compares changes but by a running change's own course: each op
    that changes the scene band or the window's showing starts (and the window's ends), each timed change with a
    natural end starts and ends."""
    out = [int(st["us"]) for st in steps if st["op"] in SCENE_OPS]
    out += [int(st["end"]) for st in steps if st["op"] in WINDOW_SHOWING]
    out += [t for c in changes if c.end is not None for t in (c.start, c.end)]
    return sorted(out)


def _anchored(
    p: Point, own: int, at: Mapping[Site, list[int]], changes: Sequence[Change], ref: Reference, events: Sequence[int]
) -> tuple[int, bool]:
    """A first visit's dump time by its anchor (`schedule`) and whether no time shows the frame at its reference's
    phase: the running changes' anchors part by more than a vblank, or something else that changes what T-PIX compares
    happens between the anchor's time and the point's own (`events`: sorted, `_events`; the frame there is not the
    point's, and the point's own time is kept)."""
    t0, t = ref.shots[p.line]
    mine = own + 1000 * p.dt
    found: list[tuple[int, int, int]] = []  # (the change's start, the dump time its anchor gives, its end)
    for c in changes:
        anchor = at[c.site][c.visit]
        if anchor > mine:
            break
        if c.end is None:  # a change an op ends (a sway, a looping track): the steps do not say when
            continue
        if anchor >= own:  # a change from the point's own site on (a later visit of it too): LR-60's time
            if c.start < mine < c.end:
                found.append((c.start, mine, c.end))
            continue
        starts = ref.starts.get(c.site, ())
        k = bisect.bisect_right(starts, t0)  # the reference's visit of the change's site: its latest before the point
        if k:
            when = at[c.site][c.visit] + 1000 * (t - starts[k - 1])
            if c.start < when < c.end:
                found.append((c.start, when, c.end))
    if not found:
        return mine, False
    times = [w for _, w, _ in found]
    start, when, end = max(found)
    lo, hi = min(when, mine), max(when, mine)
    between = events[bisect.bisect_right(events, lo) : bisect.bisect_right(events, hi)]
    if any(e not in (start, end) for e in between):  # the frame changes between the two but by the anchor's change
        return mine, True
    return when, max(times) - min(times) > VBLANK_US


def schedule(
    steps: Sequence[Mapping[str, Any]], points: Iterable[Point], ref: Reference | None = None
) -> tuple[list[tuple[int, int, int]], int, dict[str, int]]:
    """The dumps: (virtual time us, the point's line, visit from 1) sorted by time, the points no visit reaches, and
    the anchors' counts. A visit's point is dumped at its site's start + DT on our clock (ruling LR-60). With the
    reference's clock (`ref`), a first visit (the one the reference took) is dumped at its anchor's start on our clock
    plus the reference's time from that anchor's start to its frame: the anchor is the site that started the
    latest-started timed change with a natural end still running then, the point's own site when none runs (a change
    an op ends, a sway or a looping track, is not followed: the steps do not say when it ends). A running change shows
    the time elapsed since its own start, and between that start and the point the two clocks part: the port's auto
    mode paces each message by its English text, the reference by the Japanese (converter.md section 3, pass 4: EN
    pacing for planning), and the reference's clock carries its own overheads (testing.md T-TRACE). Counted: the points
    an anchor moved by more than a vblank (`anchored`) and those no time shows at their reference's phase (`split`: the
    running changes' anchors part by more than a vblank, or an op that changes the scene band or the window's showing,
    or another change's start or end, lies between the anchor's time and the point's own, which is then kept). Each
    visit's point is dumped with the frames a vblank before and after it, its neighbours: T-PIX judges a
    mid-transition frame within one frame of timing (testing.md section 4), so a point's three dumps come in that
    order, the point's own in the middle."""
    at, changes = _walk(steps)
    changes.sort(key=lambda c: at[c.site][c.visit])
    events = _events(steps, changes)
    out = []
    missed = 0
    counts = {"anchored": 0, "split": 0}
    for p in points:
        starts = at.get((p.file, p.off), [])
        missed += 0 if starts else 1
        for v, own in enumerate(starts, start=1):
            t = own + 1000 * p.dt
            if ref is not None and v == 1 and p.line in ref.shots:
                t, split = _anchored(p, own, at, changes, ref, events)
                counts["anchored"] += abs(t - own - 1000 * p.dt) > VBLANK_US
                counts["split"] += split
            out += [(t + k * VBLANK_US, p.line, v) for k in range(-TIMING_FRAMES, TIMING_FRAMES + 1)]
    return sorted(out), missed, counts


def write_steps(path: Path, steps: Iterable[Step]) -> list[dict[str, Any]]:
    docs = [step_doc(st) for st in steps]
    with path.open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, separators=(",", ":")) + "\n")
    return docs


def read_steps(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
