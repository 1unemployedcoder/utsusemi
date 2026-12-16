# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (the control ops and their operands), script.md sections 1-4.
"""Pass 4, part one: the whole-game replay (`docs/design/subsystems/converter.md` section 3, ruling W3-R2: what
is reachable is what this replay reaches).

Every path the bytecode allows a player is walked, with the VM's control flow and variables as the bytecode spec
defines them: `JUMP_IF` compares signed words, `SET` stores (a flag a boolean), `CALC` wraps, `CALL` / `RET`
follow the call stack and `END` (or `RET` with an empty stack) ends the session. The policies (every choice of a
player, enumerated):

- `CHOICE`: every option (each option index into `dst`): a player may pick any.
- `MENU`: every button its definition enables (a button is enabled when its value reads non-zero) and the back
  button (-1): the menus the front end defines (`Menu`).
- The read-only system values (`sys`: skipping, auto) may be anything: a player may switch skip or auto mode on
  or off before any op, so both sides of a branch on one are taken.
- `RAND`, `CLOCK` and `WAIT_UNTIL`'s result are unknown values: a branch on an unknown value takes both sides.
- Sessions: a session starts at a root (a unit entered from the title: the game's main unit and the units the
  title's menus enter) with every session variable zero and the scene empty; the system-save variables (gflag,
  gwork) are those a previous session left. The replay runs every root from every system-save state a session
  can leave, until no new state appears (from the fresh one: all zero).

The state is the variables some op of the game reads (a variable no op reads cannot steer a path), the window
style (the message window starts in ADV), whether a window shake may be running (a `SHAKE` of the window not yet
stopped by a `SHAKE_STOP` of it; one that ran its course counts as running: the replay has no clock) and an
observer's state. A unit is walked once per distinct entry
state, keyed by the variables it and the units it calls read; it yields its exits as the values it wrote. The
observer (`Observer`) carries what a front end needs along the paths (an opaque, hashable state, advanced each
time control falls past a body item), so a front end's replay of its own engine's state sees exactly the paths
of the bytecode. The replay records which body items are reached, the window style at each `MSG` and before each
`WINDOW_STYLE` (with whether a window shake may run there, before the stop the command's own lowering puts in
front of it), and the style each unit is entered in."""

from __future__ import annotations

from collections.abc import Hashable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

from ..common import ConverterError
from ..gen import ops as g
from . import model as ir
from .calls import Graph

STATES_MAX = 3_000_000  # (unit, state) walks before the replay gives up
PERSISTENT = (g.ValKind.GFLAG, g.ValKind.GWORK)  # the system save: kept across sessions
VARIABLE = (g.ValKind.LFLAG, g.ValKind.GFLAG, g.ValKind.LWORK, g.ValKind.GWORK, g.ValKind.REG)
FLAGS = (g.ValKind.LFLAG, g.ValKind.GFLAG)

Var = tuple[int, int]  # (val kind, index)
Value = int | None  # None: unknown
Frozen = tuple[tuple[Var, Value], ...]  # variables, sorted


class ReplayError(ConverterError):
    """A replay that cannot be bounded, or a unit the replay cannot walk (an unknown callee, a missing label)."""


@dataclass(frozen=True)
class Menu:
    """A menu's buttons: button i returns i and is enabled when `buttons[i]` reads non-zero; `back` a back button
    (it returns -1)."""

    buttons: tuple[ir.Val, ...]
    back: bool = True


class Observer(Protocol):
    """A front end's state carried along the replay's paths."""

    def start(self) -> Hashable:
        """The state at a session's start."""
        ...

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        """The state once control falls past body item `index` of `unit` (-1: the unit's entry)."""
        ...


@dataclass(frozen=True)
class Reach:
    """What the replay reached: the body items per unit, the window styles (`Window` values) met by each `MSG`, the
    (style, window shake may run) pairs met before each `WINDOW_STYLE` (by unit and source offset), the styles each
    unit is entered in, the system-save states sessions leave, the number of unit walks and the states each unit is
    entered with (its variables the unit and its callees read, the ones not zero, sorted; None: unknown; T-TRACE checks
    a trace's state input against them, ruling W3-R62 M1)."""

    reached: Mapping[str, frozenset[int]]
    msg_styles: Mapping[tuple[str, int], frozenset[int]]
    style_before: Mapping[tuple[str, int], frozenset[tuple[int, bool]]]
    entry_styles: Mapping[str, frozenset[int]]
    saves: int
    walks: int
    entries: Mapping[str, frozenset[Frozen]] = field(default_factory=dict)
    calls: Graph | None = None  # who calls whom: a node per unit walk (`ir.calls`)

    def unreached(self, units: Mapping[str, ir.Unit]) -> Iterator[tuple[str, int, ir.Op]]:
        """Every op of a body item the replay did not reach: (unit, body index, op)."""
        for name, u in sorted(units.items()):
            got = self.reached.get(name, frozenset())
            for k, it in enumerate(u.body):
                if k in got or isinstance(it, ir.Label):
                    continue
                yield from ((name, k, o) for o in (it.ops() if isinstance(it, ir.Batch) else (it,)))


def _var(v: ir.Value) -> Var | None:
    if isinstance(v, ir.Val) and v.kind in VARIABLE:
        return (int(v.kind), v.payload)
    return None


def reads(o: ir.Op) -> set[Var]:
    """The variables an op reads (every `val` operand of a variable kind)."""
    out: set[Var] = set()
    for spec_o, v in zip(o.spec.fixed, o.args, strict=False):
        x = _var(v)
        if spec_o.kind == "val" and x is not None:
            out.add(x)
    return out


def _callees(u: ir.Unit) -> set[str]:
    return {o["unit"].name for o in u.ops() if o.name == "CALL" and isinstance(o["unit"], ir.UnitRef)}


def read_sets(units: Mapping[str, ir.Unit], menus: Mapping[str, Menu]) -> dict[str, frozenset[Var]]:
    """Per unit, the variables it and every unit it calls (transitively) read."""
    own: dict[str, set[Var]] = {}
    for name, u in units.items():
        r: set[Var] = set()
        for o in u.ops():
            r |= reads(o)
            if o.name == "MENU" and isinstance(o["menu"], ir.AssetRef):
                m = menus.get(o["menu"].identity)
                r |= {x for b in m.buttons if (x := _var(b)) is not None} if m else set()
        own[name] = r
    out = {n: set(r) for n, r in own.items()}
    changed = True
    while changed:
        changed = False
        for name, u in units.items():
            for c in _callees(u):
                if c not in out:
                    raise ReplayError(f"unit {u.file_hash:016x} calls a unit that does not exist")
                if not out[c] <= out[name]:
                    out[name] |= out[c]
                    changed = True
    return {n: frozenset(r) for n, r in out.items()}


def _wrap(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >= 1 << 31 else v


def _cmp(a: int, op: int, b: int) -> bool:
    c = g.Cmp(op)
    return {
        g.Cmp.EQ: a == b,
        g.Cmp.NE: a != b,
        g.Cmp.LT: a < b,
        g.Cmp.LE: a <= b,
        g.Cmp.GT: a > b,
        g.Cmp.GE: a >= b,
    }[c]


def _calc(op: int, a: int, b: int) -> int:
    c = g.Calc(op)
    return _wrap(a + b if c == g.Calc.ADD else a - b if c == g.Calc.SUB else a * b)


class _Path:
    """One path inside a unit walk (an accumulator, not a record): the next body item, the variables (the entry's
    projection updated by the writes), the writes, the window style, whether a window shake may run, the observer's
    state; and the source offset of a window `SHAKE_STOP` just run with the shake state before it (read by a
    `WINDOW_STYLE` of the same command)."""

    __slots__ = ("delta", "obs", "pc", "shake", "stopped", "style", "vars")

    def __init__(
        self, pc: int, vars_: dict[Var, Value], delta: dict[Var, Value], style: int, shake: bool, obs: Hashable
    ) -> None:
        self.pc = pc
        self.vars = vars_
        self.delta = delta
        self.style = style
        self.shake = shake
        self.obs = obs
        self.stopped: tuple[int, bool] | None = None

    def key(self) -> tuple[int, Frozen, int, bool, Hashable]:
        return (self.pc, tuple(sorted(self.delta.items())), self.style, self.shake, self.obs)

    def fork(self, pc: int) -> _Path:
        return _Path(pc, dict(self.vars), dict(self.delta), self.style, self.shake, self.obs)

    def exit(self, ended: bool) -> Exit:
        return (tuple(sorted(self.delta.items())), self.style, self.shake, self.obs, ended)


Exit = tuple[Frozen, int, bool, Hashable, bool]  # writes, style, window shake, observer state, session ended


class _Replay:
    def __init__(self, units: Mapping[str, ir.Unit], menus: Mapping[str, Menu], observer: Observer | None) -> None:
        self.units = units
        self.menus = menus
        self.observer = observer
        self.rs = read_sets(units, menus)
        self.read = frozenset().union(*self.rs.values()) if self.rs else frozenset()
        self.labels = {
            n: {it.name: k for k, it in enumerate(u.body) if isinstance(it, ir.Label)} for n, u in units.items()
        }
        self.memo: dict[tuple[str, Frozen, int, bool, Hashable], frozenset[Exit]] = {}
        self.reached: dict[str, set[int]] = {}
        self.msg_styles: dict[tuple[str, int], set[int]] = {}
        self.style_before: dict[tuple[str, int], set[tuple[int, bool]]] = {}
        self.entry_styles: dict[str, set[int]] = {}
        self.entries: dict[str, set[Frozen]] = {}
        self.walks = 0
        # the call graph (`ir.calls.Graph`): a node per unit walk, its calls, the walks running now, the roots' nodes
        self.nodes: dict[tuple[str, Frozen, int, bool, Hashable], int] = {}
        self.node_units: list[str] = []
        self.node_calls: list[set[tuple[int, int]]] = []
        self.running: list[int] = []
        self.calling = -1  # the source offset of the CALL whose callee `run` enters next
        self.root_nodes: set[int] = set()

    # ---- values -------------------------------------------------------------------------------------------------

    def value(self, p: _Path, v: ir.Value) -> Value:
        if isinstance(v, int):
            return v
        assert isinstance(v, ir.Val), v
        if v.kind == g.ValKind.IMM:
            return v.payload
        if v.kind == g.ValKind.SYS:
            return None
        return p.vars.get((int(v.kind), v.payload), 0)

    def store(self, p: _Path, dst: ir.Value, v: Value) -> None:
        x = _var(dst)
        assert x is not None, dst
        if x not in self.read:
            return  # no op reads it: it cannot steer a path
        if v is not None and x[0] in FLAGS:
            v = int(v != 0)
        p.vars[x] = v
        p.delta[x] = v

    def after(self, p: _Path, unit: str, k: int) -> None:
        if self.observer is not None:
            p.obs = self.observer.after(p.obs, unit, k)

    # ---- a unit ---------------------------------------------------------------------------------------------------

    def run(self, unit: str, entry: Mapping[Var, Value], style: int, shake: bool, obs: Hashable) -> frozenset[Exit]:
        rs = self.rs[unit]
        key_vars = tuple(sorted((x, v) for x, v in entry.items() if x in rs and v != 0))
        key = (unit, key_vars, style, shake, obs)
        self.entries.setdefault(unit, set()).add(key_vars)
        node = self.nodes.setdefault(key, len(self.nodes))
        if node == len(self.node_units):
            self.node_units.append(unit)
            self.node_calls.append(set())
        if self.running:
            self.node_calls[self.running[-1]].add((self.calling, node))
        else:
            self.root_nodes.add(node)
        got = self.memo.get(key)
        if got is not None:
            return got
        self.running.append(node)
        try:
            return self.walk(unit, key, key_vars, style, shake, obs)
        finally:
            self.running.pop()

    def walk(
        self,
        unit: str,
        key: tuple[str, Frozen, int, bool, Hashable],
        key_vars: Frozen,
        style: int,
        shake: bool,
        obs: Hashable,
    ) -> frozenset[Exit]:
        """One unit walk (`run`'s, not memoised yet): its paths and its exits."""
        self.memo[key] = frozenset()  # a call cycle returns nothing (none in a game the lowering accepts)
        self.entry_styles.setdefault(unit, set()).add(style)
        exits: set[Exit] = set()
        start = _Path(0, dict(key_vars), {}, style, shake, obs)
        self.after(start, unit, -1)
        todo = [start]
        seen: set[tuple[int, Frozen, int, bool, Hashable]] = set()
        body = self.units[unit].body
        reached = self.reached.setdefault(unit, set())
        while todo:
            p = todo.pop()
            while True:
                if p.pc >= len(body):
                    exits.add(p.exit(False))
                    break
                it = body[p.pc]
                if isinstance(it, ir.Label):
                    k = p.key()
                    if k in seen:
                        break
                    seen.add(k)
                    self.walks += 1
                    if self.walks > STATES_MAX:
                        raise ReplayError(f"the replay walks more than {STATES_MAX} states")
                reached.add(p.pc)
                nxt = self.step(unit, it, p, todo, exits)
                if nxt is None:
                    break
                p = nxt
        out = frozenset(exits)
        self.memo[key] = out
        return out

    def step(self, unit: str, it: ir.Item, p: _Path, todo: list[_Path], exits: set[Exit]) -> _Path | None:
        """Run one body item on a path: the path that falls through (or jumps), None when it ended here; forks
        go to `todo`."""
        if isinstance(it, ir.Op):
            n = it.name
            if n == "JUMP":
                p.pc = self.target(unit, it)
                return p
            if n == "JUMP_IF":
                a, b = self.value(p, it["a"]), self.value(p, it["b"])
                cmp = it["cmp"]
                assert isinstance(cmp, int)
                if a is None or b is None:
                    todo.append(p.fork(self.target(unit, it)))
                elif _cmp(a, cmp, b):
                    p.pc = self.target(unit, it)
                    return p
            elif n in ("RET", "END"):
                exits.add(p.exit(n == "END"))
                return None
            elif n == "CALL":
                return self.call(unit, it, p, todo, exits)
            elif n in ("CHOICE", "MENU"):
                results = self.results(p, it)
                for r in results[1:]:
                    q = p.fork(p.pc)
                    self.store(q, it["dst"], r)
                    self.after(q, unit, q.pc)
                    q.pc += 1
                    todo.append(q)
                self.store(p, it["dst"], results[0])
            else:
                self.effect(unit, it, p)
        self.after(p, unit, p.pc)
        p.pc += 1
        return p

    def effect(self, unit: str, o: ir.Op, p: _Path) -> None:
        n = o.name
        if n == "SET":
            self.store(p, o["dst"], self.value(p, o["src"]))
        elif n == "CALC":
            a, b = self.value(p, o["a"]), self.value(p, o["b"])
            op = o["op"]
            assert isinstance(op, int)
            self.store(p, o["dst"], None if a is None or b is None else _calc(op, a, b))
        elif n in ("RAND", "CLOCK", "WAIT_UNTIL"):
            self.store(p, o["dst"], None)
        elif n == "MSG" and o.src is not None:
            self.msg_styles.setdefault((unit, o.src), set()).add(p.style)
        elif n == "WINDOW_STYLE":
            shake = p.stopped[1] if p.stopped is not None and p.stopped[0] == o.src else p.shake
            if o.src is not None:
                self.style_before.setdefault((unit, o.src), set()).add((p.style, shake))
            s = o["style"]
            assert isinstance(s, int)
            p.style = s
        elif n in ("SHAKE", "SHAKE_STOP") and o["target"] == g.Target.WINDOW:
            if n == "SHAKE_STOP" and o.src is not None:
                p.stopped = (o.src, p.shake)
            p.shake = n == "SHAKE"
            return
        p.stopped = None

    def results(self, p: _Path, o: ir.Op) -> list[int]:
        """The results a player can give a CHOICE or a MENU (the policies of the module text)."""
        if o.name == "CHOICE":
            count = o["count"]
            assert isinstance(count, int)
            return list(range(count)) or [0]
        menu = o["menu"]
        m = self.menus.get(menu.identity) if isinstance(menu, ir.AssetRef) else None
        if m is None:
            raise ReplayError(f"a MENU whose definition the front end did not give (site {o.src})")
        out = [i for i, b in enumerate(m.buttons) if self.value(p, b) != 0]
        return [*out, -1] if m.back or not out else out

    def call(self, unit: str, o: ir.Op, p: _Path, todo: list[_Path], exits: set[Exit]) -> _Path | None:
        callee = o["unit"]
        assert isinstance(callee, ir.UnitRef)
        if callee.name not in self.units:
            raise ReplayError(f"unit {self.units[unit].file_hash:016x} calls a unit that does not exist")
        self.calling = o.src if o.src is not None else -1
        outs = sorted(self.run(callee.name, p.vars, p.style, p.shake, p.obs), key=repr)
        live: list[_Path] = []
        for delta, style, shake, obs, ended in outs:
            q = p.fork(p.pc)
            for x, v in delta:
                q.vars[x] = v
                q.delta[x] = v
            q.style, q.shake, q.obs = style, shake, obs
            if ended:
                exits.add(q.exit(True))
                continue
            self.after(q, unit, q.pc)
            q.pc += 1
            live.append(q)
        todo.extend(live[1:])
        return live[0] if live else None

    def target(self, unit: str, o: ir.Op) -> int:
        t = o["target"]
        assert isinstance(t, ir.LabelRef)
        k = self.labels[unit].get(t.name)
        if k is None:
            raise ReplayError(f"unit {self.units[unit].file_hash:016x}: label {t.name} is not in the body")
        return k


def explore(
    units: Mapping[str, ir.Unit],
    roots: Sequence[str],
    menus: Mapping[str, Menu],
    observer: Observer | None = None,
) -> Reach:
    """The whole-game replay (see the module text): `units` by name, `roots` the units a session starts at,
    `menus` the definition of every menu asset a `MENU` names."""
    r = _Replay(units, menus, observer)
    for root in roots:
        if root not in units:
            raise ReplayError("a root that is not a unit")
    start: Frozen = ()
    saves: set[Frozen] = {start}
    todo: list[Frozen] = [start]
    obs0 = observer.start() if observer is not None else None
    while todo:
        save = todo.pop()
        for root in roots:
            for delta, *_ in sorted(r.run(root, dict(save), int(g.Window.ADV), False, obs0), key=repr):
                merged = dict(save)
                merged.update((x, v) for x, v in delta if x[0] in PERSISTENT)
                nxt = tuple(sorted((x, v) for x, v in merged.items() if v != 0))
                if nxt not in saves:
                    saves.add(nxt)
                    todo.append(nxt)
    return Reach(
        {n: frozenset(v) for n, v in r.reached.items()},
        {k: frozenset(v) for k, v in r.msg_styles.items()},
        {k: frozenset(v) for k, v in r.style_before.items()},
        {k: frozenset(v) for k, v in r.entry_styles.items()},
        len(saves),
        r.walks,
        {n: frozenset(v) for n, v in r.entries.items()},
        Graph(tuple(r.node_units), tuple(tuple(sorted(c)) for c in r.node_calls), tuple(sorted(r.root_nodes))),
    )


def prune(units: Mapping[str, ir.Unit], reach: Reach) -> tuple[dict[str, ir.Unit], Reach, dict[str, list[int]]]:
    """The units without the converter-made ops (no source offset) the replay does not reach: the code after a
    `END` or after a `CALL` of a unit that always ends the session (ruling W3-R13: dead code is not emitted).
    Returns the units, the reach with its body indices moved accordingly, and per unit the new index of every
    old body item (-1: removed)."""
    out: dict[str, ir.Unit] = {}
    moved: dict[str, list[int]] = {}
    reached: dict[str, frozenset[int]] = {}
    for name, u in units.items():
        got = reach.reached.get(name, frozenset())
        index: list[int] = []
        body: list[ir.Item] = []
        for k, it in enumerate(u.body):
            if isinstance(it, ir.Op) and it.src is None and k not in got:
                index.append(-1)
                continue
            index.append(len(body))
            body.append(it)
        out[name] = ir.Unit(u.name, u.revision, tuple(body)) if len(body) != len(u.body) else u
        moved[name] = index
        reached[name] = frozenset(index[k] for k in got)
    for name in reach.reached.keys() - units.keys():
        reached[name] = reach.reached[name]
    pruned = replace(reach, reached=reached)
    return out, pruned, moved


def layout_styles(units: Mapping[str, ir.Unit], reach: Reach) -> dict[str, tuple[tuple[str, bool], dict[int, str]]]:
    """What the layout (`ir.layout`) starts each unit in and the style each message is met in: the style the replay
    entered the unit in (settled when there is one) and, per `MSG` source offset met in exactly one style, that
    style (ADV or NVL); a unit the replay never entered starts in ADV, unsettled."""
    out: dict[str, tuple[tuple[str, bool], dict[int, str]]] = {}
    for name, u in units.items():
        entered = reach.entry_styles.get(name, frozenset())
        style = next(iter(entered)) if len(entered) == 1 else int(g.Window.ADV)
        msgs = {
            o.src: _style_name(next(iter(got)))
            for o in u.ops()
            if o.name == "MSG"
            and o.src is not None
            and len(got := reach.msg_styles.get((name, o.src), frozenset())) == 1
        }
        out[name] = ((_style_name(style), len(entered) == 1), msgs)
    return out


def _style_name(style: int) -> str:
    return "nvl" if style == g.Window.NVL else "adv"
