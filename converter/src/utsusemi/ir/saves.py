# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: system.md section 1 (a save captures at each resumable op's start; an op whose capture fails
# offers no save), spec/formats.toml `[save.game]` (the scene, the session's ledger and the audio by asset key),
# `[unit.asset_key]`, spec/bytecode.toml (the scene and sound ops' operands and flags), script.md sections 2-3;
# rulings LR-34, LR-35, LR-45, LR-74, LR-84.
"""The assets a save can name at each resumable site (system.md section 1; rulings LR-34, LR-35): a save taken while a
resumable op waits stores the state as of that op's start, every asset of it by its key, and the runtime maps an id to
its key (and back at a load) through the key tables of the unit blocks on the call stack (`[unit.asset_key]`). A state
started in a callee that has returned (a picture, a sound) is named by no block of the stack, so each unit's key table
keys every asset that may be live at any of its resumable sites, the ones its callers brought included (`Saves.keys`).

The live state is what the runtime's save writers name by key (scene_save.c, play_ledger.c, play_sound_ops.c): the
background's picture and the one its change fades from, its rule mask, a transition's rule mask, the rain's mask, the
lights' picture; per object its picture, the picture an outgoing layer or a cross-fade still draws, its mask, its
keyframe tracks; per voice, SE and music channel the sound the session's ledger holds (the audio section's line voice
too: it names the voice only while the ledger holds it on its channel). It is computed over every path as a
may-analysis (a superset of what the runtime holds), interprocedurally: first each unit's summary (`summaries`: per
slot of the state, the slots of the unit's entry its exit value comes from and the assets it adds, over every path that
returns), callees first; then each unit's states from the join of every state a call enters it with (a root's session
starts empty), callers first, a `CALL` applying its callee's summary. The call graph has cycles (the game's units call
each other back), so both run over its strongly connected components (`components`): the summaries callees first, the
units of a component iterated together until none changes (from "returns on no path", a least fixed point); the states
callers first, a unit run again whenever a call enters it with a state larger than the one it last ran from, until no
entry changes (ruling LR-84: one visit per unit in a fixed order left the units of a cycle the order put before their
caller unreached, and their saves named keys no block held). A unit the whole-game replay reaches that the analysis
does not fails the build (`lost`).

A slot is overwritten only where the runtime surely overwrites it, else the new value joins the old:
- a picture change of the background (`BG_FADE`, `BG_RULE`, `BG_SEQ`, `BG_SET`): the fading-from picture is the one
  shown before, the shown one the op's; `BG_RULE` sets the rule mask; `COMMIT_RULE` the transition's mask; `RAIN` the
  rain's; `PARTICLES` the lights' picture;
- `OBJ_SET`: its object's picture is the op's, the fading-from picture the one shown before (with `fade_out_shown` or
  `xfade_shown`, else none), its mask and tracks none (its effects end); `OBJ_XFADE`: the picture is the op's and the
  fading-from one the one shown before (with `only_shown` on an object that may show nothing, the op may do nothing: the
  old values join); `OBJ_MASK` sets the mask; `OBJ_TRACK` adds a track (tracks of disjoint properties run together);
  `OBJ_REMOVE` frees at its fade's end, which no path knows: nothing is dropped;
- `VOICE_PLAY` sets its channel to its voice or to none (skip mode and a muted character play none and clear the
  channel, an earlier line's voice not being this line's: rulings LR-45, LR-74), `VOICE_STOP` and `VOICE_WAIT` clear
  the channel;
  `SE_PLAY` of a sound sets its channel (one silent in skip mode adds it), `SE_STOP` clears it; `MUS_PLAY` sets its
  channel, `MUS_STOP` clears it;
- an op waiting for its batch (a staged one, `BG_SET`) changes nothing until its commit, so its new values join the old.

A value is a set of asset identities and `NONE` (the slot may hold nothing); a summary's value names entry slots too."""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..common import ConverterError, fnv1a64
from ..gen import ops as g
from . import model as ir
from .batch import staged

NONE = ""  # a slot that may hold nothing
OBJECTS = g.LIMITS["objects"]
BG_CUR, BG_PREV, BG_MASK = ("bg", "cur"), ("bg", "prev"), ("bg", "mask")
TR_MASK, RAIN_MASK, LIGHTS = ("transition", "mask"), ("rain", "mask"), ("particles", "picture")
FADES_FROM = int(g.ObjFlags.FADE_OUT_SHOWN) | int(g.ObjFlags.XFADE_SHOWN)
ONLY_SHOWN = int(g.ObjFlags.ONLY_SHOWN)
SILENT = int(g.SeFlags.SILENT_IN_SKIP)
BG_OPS = frozenset({"BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ"})

Slot = tuple[object, ...]
Value = tuple[frozenset[Slot], frozenset[str]]  # entry slots it comes from (a summary's), asset identities
State = dict[Slot, Value]
EMPTY: Value = (frozenset(), frozenset({NONE}))


class SavesError(ConverterError):
    """A unit the analysis cannot follow: a jump to a label the unit lacks."""


def _const(identity: str | None) -> Value:
    return (frozenset(), frozenset({identity or NONE}))


def _join(a: Value, b: Value) -> Value:
    return (a[0] | b[0], a[1] | b[1])


def _identity(v: ir.Value) -> str | None:
    return v.identity if isinstance(v, ir.AssetRef) else None


def _int(o: ir.Op, operand: str) -> int:
    v = o[operand]
    return v if isinstance(v, int) else -1


class _Frame:
    """A state being stepped: `base` the value of a slot it has not written (a summary's: the entry slot itself; a
    state's: nothing)."""

    def __init__(self, state: State, summary: bool) -> None:
        self.state = state
        self.summary = summary

    def get(self, s: Slot) -> Value:
        v = self.state.get(s)
        if v is not None:
            return v
        return (frozenset({s}), frozenset()) if self.summary else EMPTY

    def put(self, s: Slot, v: Value, weak: bool) -> None:
        self.state[s] = _join(self.get(s), v) if weak else v

    def may_none(self, v: Value) -> bool:
        return NONE in v[1] or bool(v[0])

    def objects(self, o: ir.Op) -> range:
        k = _int(o, "obj")
        return range(k, k + 1) if 0 <= k < OBJECTS else range(0)

    def step(self, o: ir.Op) -> None:
        """The state once op `o` has run (see the module text)."""
        n = o.name
        weak = staged(o)
        if n in BG_OPS:
            cur = self.get(BG_CUR)
            self.put(BG_PREV, cur, weak)
            self.put(BG_CUR, _const(_identity(o["asset"])), weak)
            if n == "BG_RULE":
                self.put(BG_MASK, _const(_identity(o["mask"])), weak)
        elif n == "COMMIT_RULE":
            self.put(TR_MASK, _const(_identity(o["mask"])), weak)
        elif n == "RAIN":
            self.put(RAIN_MASK, _const(_identity(o["mask"])), weak)
        elif n == "PARTICLES":  # the layer keeps its picture (ruling LR-40: the scene's effect parameters)
            self.put(LIGHTS, _const(_identity(o["picture"])), weak)
        elif n in ("OBJ_SET", "OBJ_XFADE", "OBJ_MASK", "OBJ_TRACK"):
            self._obj(o, weak)
        elif n in ("VOICE_PLAY", "SE_PLAY", "MUS_PLAY", "VOICE_STOP", "VOICE_WAIT", "SE_STOP", "MUS_STOP"):
            self._sound(o)

    def _obj(self, o: ir.Op, weak: bool) -> None:
        n = o.name
        ks = self.objects(o)
        if not ks and _int(o, "obj") < 0:  # not an immediate object: any of them, joining
            ks, weak = range(OBJECTS), True
        for k in ks:
            cur, prev = ("obj", k, "cur"), ("obj", k, "prev")
            if n == "OBJ_SET":
                old = self.get(cur)
                self.put(prev, old if _int(o, "flags") & FADES_FROM else EMPTY, weak)
                self.put(cur, _const(_identity(o["asset"])), weak)
                self.put(("obj", k, "mask"), EMPTY, weak)
                self.put(("obj", k, "track"), EMPTY, weak)
            elif n == "OBJ_XFADE":
                old = self.get(cur)
                new = _const(_identity(o["asset"]))
                if _int(o, "flags") & ONLY_SHOWN and self.may_none(old):  # it may change nothing
                    self.put(prev, old, True)
                    self.put(cur, _join(new, EMPTY), weak)
                else:
                    self.put(prev, old, weak)
                    self.put(cur, new, weak)
            elif n == "OBJ_MASK":
                self.put(("obj", k, "mask"), _const(_identity(o["mask"])), weak)
            else:
                self.put(("obj", k, "track"), _const(_identity(o["track"])), True)

    def _sound(self, o: ir.Op) -> None:
        n = o.name
        family = n.split("_", 1)[0].lower()
        s = (family, _int(o, "ch"))
        if n in ("VOICE_STOP", "VOICE_WAIT", "SE_STOP", "MUS_STOP"):
            self.put(s, EMPTY, False)
            return
        a = _identity(o["asset"])
        if n == "SE_PLAY" and a is None:
            return
        if n == "VOICE_PLAY":  # played, or skipped or muted (cleared): see the module text
            self.put(s, _join(_const(a), EMPTY), False)
            return
        self.put(s, _const(a), n == "SE_PLAY" and bool(_int(o, "flags") & SILENT))

    def call(self, summary: State) -> None:
        """The state once a call whose callee returns with `summary` has run (every slot at once)."""
        new: State = {}
        for s, (sources, gen) in summary.items():
            v: Value = (frozenset(), gen)
            for src in sources:
                v = _join(v, self.get(src))
            new[s] = v
        self.state.update(new)


def join_states(a: State, b: State, summary: bool) -> State:
    """The join of two states (a slot one of them has not written takes its base there)."""
    fa, fb = _Frame(a, summary), _Frame(b, summary)
    return {s: _join(fa.get(s), fb.get(s)) for s in a.keys() | b.keys()}


@dataclass(frozen=True)
class Flow:
    """A unit's control flow for the analysis: each body item's successors (a `CALL` falls through once its callee
    returns), and the items a block starts at (the body's start, a label, the item after a jump or an end)."""

    succ: tuple[tuple[int, ...], ...]
    leaders: frozenset[int]

    @staticmethod
    def of(u: ir.Unit) -> Flow:
        labels = {it.name: k for k, it in enumerate(u.body) if isinstance(it, ir.Label)}
        n = len(u.body)
        succ: list[tuple[int, ...]] = []
        leaders = {0} | set(labels.values())
        for k, it in enumerate(u.body):
            nxt = (k + 1,) if k + 1 < n else ()
            if isinstance(it, ir.Op) and it.name in ("RET", "END"):
                succ.append(())
                leaders.add(k + 1)
            elif isinstance(it, ir.Op) and it.name in ("JUMP", "JUMP_IF"):
                t = it["target"]
                if not isinstance(t, ir.LabelRef) or t.name not in labels:
                    raise SavesError(f"unit {u.file_hash:016x}: {it.name} at {it.src} to a label the unit lacks")
                succ.append((labels[t.name],) if it.name == "JUMP" else (*nxt, labels[t.name]))
                leaders.add(k + 1)
            else:
                succ.append(nxt)
        return Flow(tuple(succ), frozenset(x for x in leaders if x < n))


def _ops(it: ir.Item) -> Iterable[ir.Op]:
    if isinstance(it, ir.Batch):
        return it.ops()
    return (it,) if isinstance(it, ir.Op) else ()


def run(
    u: ir.Unit,
    entry: State,
    summaries: Mapping[str, State | None],
    summary: bool,
    visit: Callable[[int, ir.Op, _Frame], None] | None = None,
) -> State | None:
    """The analysis over one unit from `entry` (`summary`: a summary's states, entry slots as their own base): the join
    of its states where it returns (None: no path returns); `visit` sees each op with the state before it (a block run
    again sees a larger state: every state it meets is below the final one)."""
    flow = Flow.of(u)
    body = u.body
    if not body:
        return dict(entry)
    ins: dict[int, State] = {0: dict(entry)}
    todo = [0]
    queued = {0}
    exit_: State | None = None
    while todo:
        k = heapq.heappop(todo)
        queued.discard(k)
        f = _Frame(dict(ins[k]), summary)
        while True:
            it = body[k]
            ended = False
            for o in _ops(it):
                if visit is not None:
                    visit(k, o, f)
                if o.name == "CALL":
                    callee = o["unit"]
                    assert isinstance(callee, ir.UnitRef)
                    got = summaries.get(callee.name)
                    if got is None:  # it never returns (or, in code no path reaches, does not exist: the replay
                        ended = True  # fails a reached call of a unit that does not exist)
                        break
                    f.call(got)
                else:
                    f.step(o)
            if ended:
                break
            nxts = flow.succ[k]
            if (isinstance(it, ir.Op) and it.name == "RET") or (not nxts and not _ends(it)):
                exit_ = f.state if exit_ is None else join_states(exit_, f.state, summary)
            if len(nxts) == 1 and nxts[0] not in flow.leaders:
                k = nxts[0]
                continue
            for x in nxts:
                old = ins.get(x)
                new = f.state if old is None else join_states(old, f.state, summary)
                if old is None or new != old:
                    ins[x] = new
                    if x not in queued:
                        queued.add(x)
                        heapq.heappush(todo, x)
            break
    return exit_


def _ends(it: ir.Item) -> bool:
    return isinstance(it, ir.Op) and it.name in ("END", "JUMP", "JUMP_IF")


@dataclass(frozen=True)
class Saves:
    """What the analysis found (see the module text): per unit the assets that may be live at its resumable sites
    (`keys`), the resumable sites it met (unit, body index), the most assets live at one site (with its unit and
    source offset), the units no root reaches."""

    keys: Mapping[str, frozenset[str]]
    sites: frozenset[tuple[str, int]]
    most: int
    most_at: tuple[str, int]
    unreached: tuple[str, ...]


def components(units: Mapping[str, ir.Unit]) -> list[tuple[str, ...]]:
    """The call graph's strongly connected components (each unit's `CALL`s of units given), callees first: a component
    after every component its units call (Tarjan's order), each component's units and the components in name order
    where the graph leaves the order free."""
    calls = {
        n: sorted(
            {o["unit"].name for o in u.ops() if o.name == "CALL" and isinstance(o["unit"], ir.UnitRef)} & set(units)
        )
        for n, u in units.items()
    }
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[tuple[str, ...]] = []
    for root in sorted(units):
        if root in index:
            continue
        work = [(root, iter(calls[root]))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        while work:
            name, todo = work[-1]
            nxt = next(todo, None)
            if nxt is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[name])
                if low[name] == index[name]:
                    comp: list[str] = []
                    while True:
                        m = stack.pop()
                        on.discard(m)
                        comp.append(m)
                        if m == name:
                            break
                    out.append(tuple(sorted(comp)))
            elif nxt not in index:
                index[nxt] = low[nxt] = len(index)
                stack.append(nxt)
                on.add(nxt)
                work.append((nxt, iter(calls[nxt])))
            elif nxt in on:
                low[name] = min(low[name], index[nxt])
    return out


def summaries(units: Mapping[str, ir.Unit]) -> dict[str, State | None]:
    """Each unit's summary (see the module text): the components callees first, a component's units run again until
    no summary of it changes, each starting as returning on no path."""
    out: dict[str, State | None] = {}
    for comp in components(units):
        out.update(dict.fromkeys(comp))
        changed = True
        while changed:
            changed = False
            for name in comp:
                new = run(units[name], {}, out, True)
                if new != out[name]:
                    out[name], changed = new, True
    return out


def analyse(units: Mapping[str, ir.Unit], roots: Sequence[str]) -> Saves:
    """The assets live at every resumable site of the units reached from `roots` (see the module text)."""
    sums = summaries(units)
    entries: dict[str, State] = {r: {} for r in roots if r in units}
    ran: dict[str, State] = {}  # the entry each unit last ran from
    live: dict[str, set[str]] = {}
    sites: set[tuple[str, int]] = set()
    most: list[tuple[int, tuple[str, int]]] = [(0, ("", -1))]
    for comp in reversed(components(units)):  # callers first: every caller of a later component has run
        todo = [n for n in comp if n in entries]
        while todo:
            name = todo.pop(0)
            if ran.get(name) == entries[name]:
                continue
            ran[name] = entries[name]
            seen = live.setdefault(name, set())

            def visit(
                k: int,
                o: ir.Op,
                f: _Frame,
                name: str = name,
                seen: set[str] = seen,
                comp: tuple[str, ...] = comp,
                todo: list[str] = todo,
            ) -> None:
                if o.spec.resumable:
                    here = {a for v in f.state.values() for a in v[1]} - {NONE}
                    seen.update(here)
                    sites.add((name, k))
                    if len(here) > most[0][0]:
                        most[0] = (len(here), (name, -1 if o.src is None else o.src))
                elif o.name == "CALL":
                    callee = o["unit"]
                    assert isinstance(callee, ir.UnitRef)
                    if callee.name not in units:  # code no path reaches (the replay fails a reached one)
                        return
                    old = entries.get(callee.name)
                    new = dict(f.state) if old is None else join_states(old, f.state, False)
                    if new != old:
                        entries[callee.name] = new
                        if callee.name in comp and callee.name not in todo:
                            todo.append(callee.name)

            run(units[name], entries[name], sums, False, visit)
    keys = {n: frozenset(v) for n, v in live.items()}
    unreached = tuple(sorted(n for n in units if n not in live))
    return Saves(keys, frozenset(sites), most[0][0], most[0][1], unreached)


def lost(found: Saves, reached: Iterable[str]) -> list[str]:
    """A failure per unit the whole-game replay reaches (`reached`) that the analysis does not (ruling LR-84): its saves
    would name keys no block of the stack holds, and the runtime would refuse them."""
    return [
        f"saves: unit {fnv1a64(n.encode()):016x} is reached by the replay but not by the save analysis: its saves "
        "would name keys no block holds (ruling LR-84)"
        for n in sorted(set(reached) & set(found.unreached))
    ]


def referenced(u: ir.Unit) -> frozenset[str]:
    """The assets the unit itself names (its ops, its pair and variant tables): what its key table holds anyway."""
    out = {s.identity for o in u.ops() for s in o.symbols() if isinstance(s, ir.AssetRef)}
    out |= {r.identity for p in u.pairs for r in (p.old, p.new)}
    out |= {r.identity for v in u.variants for r in (v.asset, v.variant)}
    return frozenset(out)


def additions(units: Mapping[str, ir.Unit], found: Saves) -> dict[str, tuple[str, ...]]:
    """Per unit, the assets its saves can name that it does not reference (`found`: `analyse`'s over these units),
    sorted: what its key table adds (ruling LR-35; `ir.plan.UnitPlan.saves`)."""
    return {n: tuple(sorted(found.keys.get(n, frozenset()) - referenced(u))) for n, u in units.items()}
