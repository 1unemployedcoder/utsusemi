# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: the game profile's judgements (the bust-shot slot rule SLOT_FORM, from the game's own procedures
# decompiled by the census) and analysis note A-1 (projected sprites), observed, no code.
"""The lowering's replay of the objects (rulings W3-R1 condition d, W3-R2, W3-R3): which committed state each
bust-shot command meets, and which state each sprite command starts from, over every path of the whole game.

The rule (judgement SLOT_FORM): a bust-shot command stages a change of its slot; the staged change of a slot is
replaced by a later one; a commit (the command's own commit flag, `0x2dc`) applies every staged change: a set-up
sets the slot's state, a reposition, a move, a picture change or a zoom change it only on a shown slot, a take-off
frees it. A full-screen transition first frees every shown slot and sprite whose priority is below
`CLEAR_PRIORITY` (all of them with a scrolling background, which no command of the game uses) and clears their
records (ruling W3-R20); one with a new background (`NEWBG`) then creates the staged set-ups at once at their end
placement and target level and drops every other staged change; one without (`BLACK`) commits nothing and keeps
the staged changes, which then meet an empty slot and apply nothing, so the replay drops them there (a set-up
pending there is marked: the lowering fails on it).
A slot keeps its state across scenario files; only a transition or a new session (a unit entered from the
title, every slot never set) empties it otherwise. A slot a take-off freed keeps the properties no op sets again
(ruling W3-R3: draw style, priority and the origin, with the picture they were measured on); a slot never set or
cleared by a transition has none. Each command is classified against the slot's committed state copied when it
is staged; how each set-up's staged change is applied on each path (`Applied`: by a commit, or created by a
transition) is recorded at its site as well, as is a non-set-up change a transition drops. A staged change also
takes its target level, the slot's 0x2f8 value read once, else the slot's own level (0 when empty), which its
commit keeps (judgement 0x2f8, ruling W3-R6). Sprites change at once (their commands are not staged).

The static replay (`replay`) walks the specialised code of every unit from the units no unit calls, each from the
empty world, following both sides of every branch the run decides and entering every called unit; it records, per
command site (unit, item), the set of states it met. The flags a branch reads are not modelled, so the set covers
every path the code allows. The timeline's whole-game replay (`utsusemi.ir.replay`), which follows the variables,
the choices and the sessions, is authoritative (ruling W3-R2): `Observer` carries the same world along its paths
and records the states each site meets there."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass, replace

from ..common import ConverterError
from ..gen import ops as g
from ..ir import model as ir
from .specialize import Item, SCall

CALL, QUIT, LEVEL = 0x0F0, 0x0F4, 0x2F8
# the full-screen transitions (20248512667d12f9:211 sub_0dc7): it deletes the engine sprites of every object whose
# priority record is below CLEAR_PRIORITY (:49-61 sub_027d, at :299) and clears their records (:63-78 sub_0342, at
# :480); with a new background (first argument 1: :528-555) it then creates the staged set-ups (:113-139 sub_06d6,
# at :303: at the record's end position and level, at once) and runs the commit handler of the set-ups only, clearing
# every staged record (:198-209 sub_0cff, at :489); without one (:559-575) it commits nothing and the staged records
# stay (only :206 and :677 clear them)
NEWBG, BLACK = (0x280, 0x281, 0x284), (0x288, 0x289)
COMMITS = (*NEWBG, *BLACK, 0x2DC)  # the commands that apply or clear staged bust-shot changes
# a bust-shot command's commit-now argument (1-based), from the judgements' parameter lists
COMMIT_ARG = {0x2C0: 16, 0x2C2: 8, 0x2C4: 8, 0x2C6: 4, 0x2C8: 8, 0x2CA: 4}
BUST = tuple(COMMIT_ARG)
SPRITE = (0x300, 0x302, 0x306, 0x308, 0x30C, 0x30E, 0x31F, 0x238, 0x23C)
ZOOM_ONE = 10000  # 0x2ca's ratio per ten thousand (A-1 section 3.3): no zoom
# the priority record (the command's, a sprite's after the game's remap) below which a transition frees an object
# (20248512667d12f9:52, :67; a sprite command's priority below it keeps its value in the remap, 76c05c2cc51479f7:24-31)
CLEAR_PRIORITY = 32
WORLDS_MAX = 200_000  # (unit, world) pairs the replay visits before it gives up


class SlotError(ConverterError):
    """A replay that cannot be bounded, or a command whose operands the replay cannot read."""


@dataclass(frozen=True)
class Bust:
    """A shown slot's committed state: picture name, position (x, y, z), angle, draw style, priority, the
    origin offsets (0x2c0 args 10, 11), the zoom ratio and the level (a transparency, 0 opaque to 256)."""

    pic: str
    x: int
    y: int
    z: int
    angle: int
    style: int
    prio: int
    ox: int
    oy: int
    zoom: int = ZOOM_ONE
    level: int = 0


@dataclass(frozen=True)
class Freed:
    """An empty slot and what it keeps (W3-R3): the last draw style, priority, origin offsets and the picture
    its origin was measured on; all None when the slot was never set."""

    style: int | None = None
    prio: int | None = None
    ox: int | None = None
    oy: int | None = None
    pic: str | None = None


SlotState = Bust | Freed


@dataclass(frozen=True)
class Applied:
    """A mark at a site (W3-R20): at a bust-shot command, how its staged change met its end on a path ("commit": an
    ordinary commit applied it; "transition": a full-screen transition with a new background created it at once,
    a set-up; "dropped": a transition dropped it, any other kind; "replaced": a later change of the slot replaced
    it before any commit); at a transition without a new background, "setup-pending": a staged set-up was pending
    there."""

    how: str


@dataclass(frozen=True)
class Sprite:
    """A shown sprite: picture, position, angle, transparency (the game's level: 0 opaque, 256 transparent),
    priority, draw style, origin, position scaling, and the picture's animation patterns (0x302; 1 for a still
    picture)."""

    pic: str
    x: int
    y: int
    z: int
    angle: int
    level: int
    prio: int
    style: int
    ox: int
    oy: int
    scaled: bool
    frames: int = 1


SpriteState = Sprite | None


@dataclass(frozen=True)
class Change:
    """A staged bust-shot change: its kind and the state or fields it brings."""

    kind: str  # set, reposition, move, picture, off, zoom
    state: Bust | None = None
    pic: str | None = None
    pos: tuple[int, int, int, int] | None = None  # x, y, z, angle
    zoom: int | None = None
    level: int = 0  # the change's target level (0x2f8's value, else the slot's level, 0 on an empty slot)
    site: tuple[str, int] | None = None  # the (unit, item) of the command that staged it


@dataclass(frozen=True)
class World:
    slots: tuple[SlotState, ...]
    staged: tuple[tuple[int, Change], ...]
    sprites: tuple[SpriteState, ...]
    oneshot: tuple[tuple[int, int], ...] = ()  # 0x2f8's value per slot until a staged change reads it


EMPTY = World(
    tuple(Freed() for _ in range(g.LIMITS["bust_shot_slots"])), (), tuple(None for _ in range(g.LIMITS["sprites"]))
)

Met = SlotState | SpriteState | Applied


def _i(c: SCall, n: int) -> int:
    v = c.args[n - 1] if n <= len(c.args) else None
    if not isinstance(v, int):
        raise SlotError(f"command {c.token:#x} at {c.offset:#x}: argument {n} is not a constant")
    return v


def _pic(c: SCall, n: int) -> str | None:
    v = c.args[n - 1]
    if isinstance(v, str):
        return v.lower()
    if v == 0:
        return None
    raise SlotError(f"command {c.token:#x} at {c.offset:#x}: argument {n} is not a picture")


def _mark(met: dict[tuple[str, int], set[Met]] | None, ch: Change, how: str) -> None:
    if met is not None and ch.site is not None:
        met.setdefault(ch.site, set()).add(Applied(how))


def commit(w: World, met: dict[tuple[str, int], set[Met]] | None = None) -> World:
    """Apply every staged change (an ordinary commit), marking each change's site in `met`."""
    slots = list(w.slots)
    for s, ch in w.staged:
        _mark(met, ch, "commit")
        cur = slots[s]
        if ch.kind == "set":
            assert ch.state is not None
            slots[s] = replace(ch.state, level=ch.level)
        elif isinstance(cur, Bust):
            if ch.kind in ("reposition", "move"):
                assert ch.pos is not None
                x, y, z, a = ch.pos
                slots[s] = replace(cur, x=x, y=y, z=z, angle=a, pic=ch.pic or cur.pic, level=ch.level)
            elif ch.kind == "picture":
                slots[s] = replace(cur, pic=ch.pic or cur.pic, level=ch.level)
            elif ch.kind == "zoom":
                assert ch.zoom is not None
                slots[s] = replace(cur, zoom=ch.zoom, level=ch.level)
            elif ch.kind == "off":
                slots[s] = Freed(cur.style, cur.prio, cur.ox, cur.oy, cur.pic)
    return World(tuple(slots), (), w.sprites, w.oneshot)


def transition(met: dict[tuple[str, int], set[Met]], unit: str, pc: int, token: int, w: World) -> World:
    """A full-screen transition (see `NEWBG`): free the slots and sprites below `CLEAR_PRIORITY`; with a new
    background create the staged set-ups and drop the other staged changes, else keep them (a set-up pending is
    marked at the transition's site)."""
    freed = [isinstance(s, Bust) and s.prio < CLEAR_PRIORITY for s in w.slots]
    slots = tuple(Freed() if f else s for s, f in zip(w.slots, freed, strict=True))
    sprites = tuple(None if s is not None and s.prio < CLEAR_PRIORITY else s for s in w.sprites)
    if token in NEWBG:
        for _, ch in w.staged:
            _mark(met, ch, "transition" if ch.kind == "set" else "dropped")
        kept = tuple((s, ch) for s, ch in w.staged if ch.kind == "set")
        return commit(World(slots, tuple((s, replace(ch, site=None)) for s, ch in kept), sprites, w.oneshot))
    staged: list[tuple[int, Change]] = []
    for s, ch in w.staged:
        if ch.kind == "set":
            met.setdefault((unit, pc), set()).add(Applied("setup-pending"))
        elif freed[s]:  # it stays staged, but meets an empty slot whenever it applies: nothing (dropped here)
            _mark(met, ch, "dropped")
            continue
        staged.append((s, ch))
    return World(slots, tuple(staged), sprites, w.oneshot)


def _stage(w: World, slot: int, ch: Change, met: dict[tuple[str, int], set[Met]] | None = None) -> World:
    """Stage a change: it reads and clears the slot's 0x2f8 value, its target level (judgement 0x2f8), and replaces
    the slot's staged change, which never applies then (20248512667d12f9:1643 sub_5cef writes the slot's one record;
    marked "replaced" at its site)."""
    oneshot = dict(w.oneshot)
    cur = w.slots[slot]
    level = oneshot.pop(slot, cur.level if isinstance(cur, Bust) else 0)
    staged = dict(w.staged)
    if slot in staged:
        _mark(met, staged[slot], "replaced")
    staged[slot] = replace(ch, level=level)
    return World(w.slots, tuple(sorted(staged.items())), w.sprites, tuple(sorted(oneshot.items())))


def target_level(state: SlotState, oneshot: int | None) -> int:
    """The level a staged change brings the slot to: 0x2f8's value, else the slot's own (0 when empty)."""
    if oneshot is not None:
        return oneshot
    return state.level if isinstance(state, Bust) else 0


def bust_change(c: SCall) -> tuple[int, Change]:
    """The slot and the change a bust-shot command stages (parameter lists of the judgements)."""
    t = c.token
    slot = _i(c, 1)
    if t == 0x2C0:
        st = Bust(_pic(c, 2) or "", _i(c, 3), _i(c, 4), _i(c, 5), _i(c, 12), _i(c, 13), _i(c, 14), _i(c, 10), _i(c, 11))
        return slot, Change("set", state=st)
    if t in (0x2C2, 0x2C4):
        return slot, Change(
            "move" if t == 0x2C2 else "reposition", pic=_pic(c, 2), pos=(_i(c, 3), _i(c, 4), _i(c, 5), _i(c, 6))
        )
    if t == 0x2C6:
        return slot, Change("picture", pic=_pic(c, 2))
    if t == 0x2C8:
        return slot, Change("off")
    return slot, Change("zoom", zoom=_i(c, 2))


def sprite_step(c: SCall, w: World) -> tuple[int, World]:
    s = _i(c, 1)
    if c.token == 0x30E and s >= g.LIMITS["sprites"]:
        return -1, w  # a bust-shot driven by the motion control (objects 32..62): no sprite state
    sp = list(w.sprites)
    t = c.token
    if t == 0x300:
        sp[s] = Sprite(
            _pic(c, 2) or "",
            _i(c, 4),
            _i(c, 5),
            _i(c, 6),
            _i(c, 9),
            _i(c, 13),
            _i(c, 14),
            _i(c, 12),
            _i(c, 7),
            _i(c, 8),
            _i(c, 10) != 0,
        )
    elif t == 0x302:  # 76c05c2cc51479f7:178 sub_0e04: the argument layout (see lower_objects._flipbook)
        sp[s] = Sprite(
            _pic(c, 2) or "",
            _i(c, 7),
            _i(c, 8),
            _i(c, 9),
            _i(c, 12),
            _i(c, 16),
            _i(c, 17),
            _i(c, 15),
            _i(c, 10),
            _i(c, 11),
            _i(c, 13) != 0,
            _i(c, 3),
        )
    elif t == 0x306:
        sp[s] = None
    elif t == 0x308:
        cur = sp[s]
        if cur is not None:
            sp[s] = replace(cur, x=_i(c, 2), y=_i(c, 3), z=_i(c, 4), angle=_i(c, 5), level=_i(c, 6))
    return s, World(w.slots, w.staged, tuple(sp), w.oneshot)


class _Replay:
    def __init__(self, units: Mapping[str, list[Item]]) -> None:
        self.units = units
        self.labels = {
            u: {it.name: i for i, it in enumerate(items) if isinstance(it, ir.Label)} for u, items in units.items()
        }
        self.memo: dict[tuple[str, World], frozenset[World]] = {}
        self.met: dict[tuple[str, int], set[Met]] = {}
        self.visits = 0

    def run(self, unit: str, w0: World) -> frozenset[World]:
        key = (unit, w0)
        if key in self.memo:
            return self.memo[key]
        self.memo[key] = frozenset()  # a call cycle returns nothing (the game has none)
        items, labels = self.units[unit], self.labels[unit]
        exits: set[World] = set()
        seen: set[tuple[int, World]] = set()
        todo = [(0, w0)]
        while todo:
            pc, w = todo.pop()
            while pc < len(items):
                it = items[pc]
                if isinstance(it, ir.Label):
                    if (pc, w) in seen:
                        break
                    seen.add((pc, w))
                    self.visits += 1
                    if self.visits > WORLDS_MAX:
                        raise SlotError(f"the object replay visits more than {WORLDS_MAX} states")
                elif isinstance(it, ir.Op):
                    if it.name == "JUMP":
                        pc = labels[it["target"].name]  # type: ignore[union-attr]
                        continue
                    if it.name == "JUMP_IF":
                        todo.append((labels[it["target"].name], w))  # type: ignore[union-attr]
                    elif it.name in ("RET", "END"):
                        exits.add(w)
                        break
                elif isinstance(it, SCall):
                    w = self.step(unit, pc, it, w)
                    if it.token == QUIT:
                        break
                    if it.token == CALL:
                        target = it.args[0]
                        assert isinstance(target, str)
                        for w2 in sorted(self.run(target.lower(), w), key=repr):
                            todo.append((pc + 1, w2))
                        break
                pc += 1
            else:
                exits.add(w)
        out = frozenset(exits)
        self.memo[key] = out
        return out

    def step(self, unit: str, pc: int, c: SCall, w: World) -> World:
        return step(self.met, unit, pc, c, w)


def step(met: dict[tuple[str, int], set[Met]], unit: str, pc: int, c: SCall, w: World) -> World:
    """One command on the world, recording into `met` the state an object command meets at (unit, item)."""
    if c.token in NEWBG or c.token in BLACK:
        return transition(met, unit, pc, c.token, w)
    if c.token in COMMITS:
        return commit(w, met)
    if c.token == LEVEL:
        oneshot = dict(w.oneshot)
        oneshot[_i(c, 1)] = _i(c, 2)
        return World(w.slots, w.staged, w.sprites, tuple(sorted(oneshot.items())))
    if c.token in BUST:
        slot, ch = bust_change(c)
        met.setdefault((unit, pc), set()).add(w.slots[slot])
        w = _stage(w, slot, replace(ch, site=(unit, pc)), met)
        if _i(c, COMMIT_ARG[c.token]):
            w = commit(w, met)
        return w
    if c.token in SPRITE:
        s = _i(c, 1)
        if c.token == 0x30E and s >= g.LIMITS["sprites"]:
            met.setdefault((unit, pc), set()).add(w.slots[s - g.LIMITS["sprites"]])
            return w
        met.setdefault((unit, pc), set()).add(w.sprites[s])
        return sprite_step(c, w)[1]
    return w


MARKED = frozenset((*COMMITS, LEVEL, *BUST, *SPRITE))  # the commands the world follows (the observer's marks)


class Observer:
    """The object world along the timeline's paths (`utsusemi.ir.replay.Observer`): `marks[unit][k]` are the item
    indices of the specialised commands (of `MARKED`) that run when control falls past body item k of the unit's
    lowered body (-1: at its entry); `met` collects, per (unit, item), the states each command meets on the
    replay's paths."""

    def __init__(self, units: Mapping[str, list[Item]], marks: Mapping[str, Mapping[int, tuple[int, ...]]]) -> None:
        self.units = units
        self.marks = marks
        self.met: dict[tuple[str, int], set[Met]] = {}

    def start(self) -> Hashable:
        return EMPTY

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        ks = self.marks.get(unit, {}).get(index)
        if not ks:
            return state
        assert isinstance(state, World)
        w = state
        for k in ks:
            c = self.units[unit][k]
            assert isinstance(c, SCall)
            w = step(self.met, unit, k, c, w)
        return w


def replay(units: Mapping[str, list[Item]], roots: list[str]) -> Mapping[tuple[str, int], frozenset[Met]]:
    """Per (unit, item index) of every object command, the set of states it meets on some path (see the module
    text); `units` keyed by lower-case unit name, `roots` the units entered from the title."""
    r = _Replay(units)
    for u in roots:
        r.run(u, EMPTY)
    return {k: frozenset(v) for k, v in r.met.items()}


def calls(items: list[Item]) -> list[str]:
    """The units a unit's code calls (lower-case names)."""
    return [
        it.args[0].lower() for it in items if isinstance(it, SCall) and it.token == CALL and isinstance(it.args[0], str)
    ]
